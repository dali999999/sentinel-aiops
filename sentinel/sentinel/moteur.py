"""Le moteur : Sentinel en direct, dans le cluster.

Toutes les 15 s :
  1. le détecteur juge chaque signal (Mimir) ;
  2. une première anomalie ouvre un incident ; les suivantes s'y rattachent si elles
     arrivent peu après, ou touchent un service relié (dépendances) ;
  3. 45 s après l'ouverture (le temps que les services voisins réagissent aussi),
     le corrélateur lit les logs (Loki) et les changements (Argo CD, Kubernetes, GitHub)
     et désigne la cause ; il recommence si de nouvelles anomalies arrivent ;
  4. le remédiateur décide (garde-fous) et, s'il en a le droit, répare ; il vérifie
     ensuite que les anomalies disparaissent, sinon il passe la main à un humain ;
  5. l'incident est clos après 2 min sans aucune anomalie : pendant le redémarrage d'un
     service, l'ancien pod sert encore quelques secondes, et l'erreur « rechute » ;
     ce doit rester le même incident, pas un nouveau.
     Si elles se terminent avant même l'analyse (moins de 45 s), ce n'était pas un
     incident mais une anomalie passagère (ex. le redémarrage des pods pendant un
     déploiement) : elle est journalisée, sans cause ni action proposée.

Le registre des incidents, ce sont les logs JSON de Sentinel (lus par Loki) et ses
métriques (lues par Mimir) : rien à stocker de plus, et tout survit à la destruction
du cluster, puisque Loki et Mimir gardent leurs données dans leurs buckets.
"""
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .changements import collecter
from .config import Config
from .correlateur import Incident, correler
from .detecteur import Anomalie, Detecteur, Donnees, periodes, recuperer_actuel, recuperer_reference
from .logs import hors_periodes, indices
from .remediateur import Decision, Remediateur

RATTACHEMENT_S = 300  # une anomalie qui arrive dans les 5 min rejoint l'incident ouvert
CALME_AVANT_CLOTURE_S = 120  # 2 min sans anomalie avant de clore : une rechute reste le même incident
ATTENTE_ANALYSE_S = 45  # on laisse les services voisins réagir avant d'analyser
REFERENCE_TOUTES_S = 300  # l'habitude change lentement : relue toutes les 5 min

# La mémoire de Sentinel, c'est sa propre métrique dans Mimir : au démarrage, il y relit
# quand chaque service était en anomalie, pour ne pas apprendre une panne comme « normale »
# (constaté le 01/01 : après un redémarrage, 30 min d'une panne non réparée étaient devenues l'habitude).
MEMOIRE = 'label_join(max by (signal, cible) (sentinel_anomalie_active), "cle", ":", "signal", "cible")'


@dataclass
class IncidentOuvert:
    numero: int
    ouvert: float
    anomalies: list[Anomalie] = field(default_factory=list)
    analyse: Incident | None = None
    analyse_a: float = 0.0  # instant de la dernière analyse
    a_reanalyser: bool = True
    calme_depuis: float | None = None  # instant où la dernière anomalie s'est terminée
    decision: Decision | None = None  # la dernière décision du remédiateur
    action_a: float | None = None  # instant de l'action exécutée (une seule par incident)
    reparation: str = ""  # « », « en vérification », « réussie », « inefficace », « échec »

    @property
    def services(self) -> set[str]:
        return {a.service for a in self.anomalies}

    @property
    def actives(self) -> list[Anomalie]:
        return [a for a in self.anomalies if a.fin is None]


def voisins(cfg: Config, service: str) -> set[str]:
    """Les services reliés à celui-ci, dans un sens ou dans l'autre."""
    return set(cfg.services.get(service, [])) | {s for s, deps in cfg.services.items() if service in deps}


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


class Moteur:
    def __init__(self, cfg: Config, mimir, loki=None, kube=None, github=None, sortie=sys.stdout,
                 horloge=time.time, github_app=None):
        self.cfg, self.mimir, self.loki, self.kube, self.github = cfg, mimir, loki, kube, github
        self.sortie, self.horloge = sortie, horloge
        self.detecteur = Detecteur(cfg)
        self.donnees, self.reference_a = Donnees(), 0.0
        self.ouverts: list[IncidentOuvert] = []
        self.passes: list[tuple[float, float]] = []  # (ouverture, clôture) des incidents clos
        self.compteur = 0
        self.memoire_relue = False
        self.stats = {"evaluations": 0, "erreurs": 0, "incidents": 0, "dernier_cycle": 0.0}
        self.remediateur = Remediateur(cfg, kube, github_app) if kube else None
        self.actions: dict[tuple[str, str], int] = {}  # (type, résultat) -> nombre

    # ------------------------------------------------------------ publication
    def publier(self, evenement: str, niveau: str = "INFO", **champs) -> None:
        ligne = {"ts": _iso(self.horloge()), "level": niveau, "service": "sentinel",
                 "evenement": evenement, **champs}
        print(json.dumps(ligne, ensure_ascii=False, default=str), file=self.sortie, flush=True)

    def _resume(self, inc: IncidentOuvert) -> dict:
        a = inc.analyse
        resume = {"numero": inc.numero, "ouvert": _iso(inc.ouvert), "services": sorted(inc.services),
                  "anomalies": [x.message for x in inc.anomalies]}
        if a:
            resume.update({
                "cause": a.cause.service, "confiance": a.confiance, "raisons": a.cause.raisons,
                "action": a.action, "contexte": a.contexte,
                "suspect": a.suspect.resume if a.suspect else None,
                "indices": [i.resume for i in a.indices[:5]],
            })
        if inc.decision:
            resume["remediation"] = {"type": inc.decision.type, "cible": inc.decision.cible,
                                     "executee": inc.action_a is not None, "raison": inc.decision.raison,
                                     "resultat": inc.reparation}
        return resume

    # ------------------------------------------------------------ cycle
    def relire_memoire(self, t: float) -> None:
        """Au démarrage : les périodes d'anomalie passées, relues dans Mimir."""
        series = self.mimir.plage(MEMOIRE, t - self.cfg.recul_max_s, t, self.cfg.pas_reference_s, "cle")
        total = 0
        for cle, points in series.items():
            signal, _, cible = cle.partition(":")
            anciennes = periodes(points, self.cfg.pas_reference_s)
            self.detecteur.periodes.setdefault((signal, cible), []).extend(anciennes)
            total += len(anciennes)
        self.publier("memoire_relue", periodes=total, series=sorted(series))

    def cycle(self) -> None:
        t = self.horloge()
        try:
            if not self.memoire_relue:
                self.relire_memoire(t)
                self.memoire_relue = True
            if t - self.reference_a >= REFERENCE_TOUTES_S:
                self.donnees.reference = recuperer_reference(self.cfg, self.mimir, t, t)
                self.reference_a = t
            self.donnees.actuel = recuperer_actuel(self.cfg, self.mimir, t, t)
            evenements = self.detecteur.evaluer(self.donnees, t)
            self.stats["evaluations"] += 1
        except Exception as e:  # Mimir injoignable un instant : on réessaie au cycle suivant
            self.stats["erreurs"] += 1
            self.publier("erreur", "ERROR", source="mimir", message=str(e))
            return
        for evenement, a in evenements:
            if evenement == "debut":
                self._rattacher(a, t)
            else:
                self.publier("anomalie_terminee", signal=a.signal, cible=a.service, message=a.message)
        for inc in list(self.ouverts):
            if inc.actives:
                inc.calme_depuis = None
                if inc.a_reanalyser and t - inc.ouvert >= ATTENTE_ANALYSE_S:
                    self._analyser(inc, t)
                cible_malade = any(x.service == inc.decision.cible for x in inc.actives) if inc.decision else False
                if (inc.reparation == "en vérification" and cible_malade and inc.decision.type != "revert"
                        and t - inc.action_a >= self.cfg.remediation_verification_s):
                    inc.reparation = "inefficace"
                    self._compter(inc.decision.type, "inefficace")
                    self.publier("action_inefficace", "ERROR", numero=inc.numero, type=inc.decision.type,
                                 cible=inc.decision.cible,
                                 message="toujours en anomalie après la réparation : un humain doit intervenir")
            elif inc.analyse is None:
                self._clore(inc, t)  # terminée avant l'analyse : anomalie passagère
            else:
                inc.calme_depuis = inc.calme_depuis or t
                if t - inc.calme_depuis >= CALME_AVANT_CLOTURE_S:
                    self._clore(inc, t)
        self.stats["dernier_cycle"] = t

    def _rattacher(self, a: Anomalie, t: float) -> None:
        self.publier("anomalie", "WARNING", signal=a.signal, cible=a.service, message=a.message)
        for inc in self.ouverts:
            if inc.calme_depuis is not None:
                # Incident au calme, en attente de clôture : seule une RECHUTE d'un de ses
                # services le rejoint. Une panne ailleurs est un nouvel incident (constaté le
                # 01/01 : S2 sur catalog, arrivée pendant le calme de S1, avait été fusionnée).
                if a.service in inc.services:
                    inc.anomalies.append(a)
                    inc.a_reanalyser = True
                    return
                continue
            proche = t - inc.ouvert <= RATTACHEMENT_S
            relie = any(a.service == s or a.service in voisins(self.cfg, s) for s in inc.services)
            if proche or relie:
                inc.anomalies.append(a)
                inc.a_reanalyser = True
                return
        self.compteur += 1
        self.ouverts.append(IncidentOuvert(self.compteur, a.debut, [a]))

    def _analyser(self, inc: IncidentOuvert, t: float) -> None:
        manquant = []
        trouves, changements = [], []
        if self.loki:
            try:
                fin_ref = inc.ouvert - self.cfg.exclusion_s
                reference = hors_periodes(
                    self.loki.lignes(self.cfg.logs_requete, fin_ref - self.cfg.reference_s, fin_ref), self.passes)
                recentes = self.loki.lignes(self.cfg.logs_requete, inc.ouvert - 60, t)
                trouves = indices(reference, recentes, self.cfg.reference_s, max(t - inc.ouvert + 60, 60),
                                  self.cfg.logs_ignorer, self.cfg.logs_min_occurrences, self.cfg.logs_facteur)
            except Exception as e:
                manquant.append(f"logs ({e})")
        if self.kube and self.github:
            try:
                changements = collecter(self.cfg, self.kube, self.github)
            except Exception as e:
                manquant.append(f"changements ({e})")
        precedente = inc.analyse
        en_attente = {service: suite[-1].message for (_, service), suite in self.detecteur.anormaux.items() if suite}
        inc.analyse = correler(self.cfg, inc.anomalies, trouves, changements, en_attente)
        inc.analyse_a, inc.a_reanalyser = t, False
        nouvelle = precedente is None
        if nouvelle:
            self.stats["incidents"] += 1
        if nouvelle or precedente.cause.service != inc.analyse.cause.service or precedente.action != inc.analyse.action:
            self.publier("incident_ouvert" if nouvelle else "incident_mis_a_jour", "WARNING",
                         incident=self._resume(inc), sources_manquantes=manquant)
        self._remedier(inc, t)

    def _compter(self, type_: str, resultat: str) -> None:
        self.actions[(type_, resultat)] = self.actions.get((type_, resultat), 0) + 1

    def _remedier(self, inc: IncidentOuvert, t: float) -> None:
        if not self.remediateur or inc.action_a is not None:
            return  # une seule action par incident
        decision = self.remediateur.decider(inc.analyse, t)
        if decision == inc.decision:
            return  # rien de nouveau à dire
        inc.decision = decision
        if not decision.executer:
            self.publier("action_proposee", numero=inc.numero, type=decision.type, cible=decision.cible,
                         raison=decision.raison)
            return
        try:
            a = inc.analyse
            explication = f"cause {a.cause.service} (confiance {a.confiance}) ; " + " ; ".join(a.cause.raisons)
            detail = self.remediateur.executer(decision, inc.numero, t, explication)
        except Exception as e:
            inc.action_a, inc.reparation = t, "échec"
            self._compter(decision.type, "echec")
            self.publier("action_echouee", "ERROR", numero=inc.numero, type=decision.type, cible=decision.cible,
                         message=str(e))
            return
        # Un revert attend la fusion de sa PR par un humain : pas de délai de vérification
        inc.action_a = t
        inc.reparation = "PR ouverte, fusion par un humain" if decision.type == "revert" else "en vérification"
        self._compter(decision.type, "executee")
        self.publier("action_executee", "WARNING", numero=inc.numero, type=decision.type, cible=decision.cible,
                     raison=decision.raison, detail=detail)

    def _clore(self, inc: IncidentOuvert, t: float) -> None:
        self.ouverts.remove(inc)
        self.passes = [p for p in self.passes if t - p[1] < 2 * 3600] + [(inc.ouvert, inc.calme_depuis or t)]
        if inc.analyse is None:
            self.publier("anomalie_passagere", services=sorted(inc.services), duree_s=round(t - inc.ouvert),
                         anomalies=[a.message for a in inc.anomalies])
            return
        fin = inc.calme_depuis or t
        if inc.reparation in ("en vérification", "PR ouverte, fusion par un humain"):
            inc.reparation = "réussie" if inc.decision.type == "redemarrer" else "réussie (PR fusionnée par un humain)"
            self._compter(inc.decision.type, "reussie")
        self.publier("incident_clos", incident=self._resume(inc), duree_s=round(fin - inc.ouvert),
                     repare_par_sentinel=inc.reparation.startswith("réussie"))

    # ------------------------------------------------------------ métriques (format Prometheus)
    def metriques(self) -> str:
        lignes = [
            "# HELP sentinel_incidents_ouverts Incidents en cours.",
            "# TYPE sentinel_incidents_ouverts gauge",
            f"sentinel_incidents_ouverts {len(self.ouverts)}",
            "# HELP sentinel_incidents_total Incidents ouverts depuis le démarrage.",
            "# TYPE sentinel_incidents_total counter",
            f"sentinel_incidents_total {self.stats['incidents']}",
            "# HELP sentinel_evaluations_total Cycles d'évaluation réussis.",
            "# TYPE sentinel_evaluations_total counter",
            f"sentinel_evaluations_total {self.stats['evaluations']}",
            "# HELP sentinel_erreurs_total Cycles en échec (Mimir injoignable…).",
            "# TYPE sentinel_erreurs_total counter",
            f"sentinel_erreurs_total {self.stats['erreurs']}",
            "# HELP sentinel_dernier_cycle_secondes Instant du dernier cycle réussi.",
            "# TYPE sentinel_dernier_cycle_secondes gauge",
            f"sentinel_dernier_cycle_secondes {self.stats['dernier_cycle']:.0f}",
            "# HELP sentinel_anomalie_active Anomalie en cours (1) par signal et service surveillé.",
            "# TYPE sentinel_anomalie_active gauge",
        ]
        for (signal, cible) in sorted(self.detecteur.actives):
            lignes.append(f'sentinel_anomalie_active{{signal="{signal}",cible="{cible}"}} 1')
        lignes += ["# HELP sentinel_actions_total Actions du remédiateur, par type et résultat.",
                   "# TYPE sentinel_actions_total counter"]
        for (type_, resultat), n in sorted(self.actions.items()):
            lignes.append(f'sentinel_actions_total{{type="{type_}",resultat="{resultat}"}} {n}')
        return "\n".join(lignes) + "\n"

    def boucle(self) -> None:
        self.publier("demarrage", application=self.cfg.application, services=sorted(self.cfg.services),
                     signaux=[s.nom for s in self.cfg.signaux], remediation=self.cfg.remediation_mode)
        while True:
            debut = time.time()
            self.cycle()
            time.sleep(max(0.0, self.cfg.pas_s - (time.time() - debut)))
