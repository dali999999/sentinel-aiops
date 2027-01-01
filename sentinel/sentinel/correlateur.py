"""Corrélateur : de nombreux signaux -> UN incident, avec sa cause la plus probable.

Chaque service « candidat » reçoit des points, et chaque point a une raison lisible :
c'est ce qui permet à un humain (et plus tard à l'agent LLM) de vérifier le raisonnement.

  +2  il est en anomalie (métriques), ou il écrit un message d'erreur interne nouveau
  +2  aucune de ses dépendances n'est touchée : la panne ne vient pas d'en dessous
  -1  une de ses dépendances est touchée : il subit sans doute la panne d'un autre
  +2  il écrit un message d'erreur INTERNE nouveau (qui ne cite aucun autre service)
  +1  ses appels vers un service échouent alors que ce service va bien :
      le problème est de son côté (mauvaise adresse, configuration…)
  +3  un déploiement CIBLÉ le concerne dans les 10 min avant la panne (+1,5 dans les 30 min)
  +1  un déploiement qui touche TOUS les services (nouvelle version, code commun) :
      suspect peu précis, qui ne suffit pas à proposer un revert
  +0,5 si ce déploiement est un revert
      Seul le suspect le plus fort compte pour chaque service (pas d'addition).

Exemples tirés des incidents mesurés :
  S2 : frontend, orders et catalog sont lents ; seul catalog n'a aucune dépendance touchée -> catalog.
  S5 : orders échoue vers payment:8080 alors que payment va bien, et orders.yaml a été
       déployé 17 s avant -> orders, et le suspect est le commit f2705ca.
"""
import re
from dataclasses import dataclass, field

from .changements import Changement
from .config import Config
from .detecteur import Anomalie
from .logs import Indice

_ADRESSE = re.compile(r"https?://([a-z0-9-]+)(?::\d+)?", re.I)
PROCHE_S, FENETRE_S, DEMARRAGE_S = 600, 1800, 600


@dataclass
class Candidat:
    service: str
    score: float = 0.0
    raisons: list[str] = field(default_factory=list)

    def ajouter(self, points: float, raison: str) -> None:
        self.score += points
        self.raisons.append(f"{points:+g} {raison}")


@dataclass
class Incident:
    debut: float
    services: list[str]
    cause: Candidat
    confiance: str  # « élevée », « moyenne » ou « faible »
    autres: list[Candidat]
    suspect: Changement | None
    action: str  # la phrase lisible
    anomalies: list[Anomalie]
    indices: list[Indice]
    contexte: str = ""  # ex. « démarrage du cluster »
    plan: tuple[str, str] = ("", "")  # l'action exécutable : (« redemarrer », service) ou (« revert », commit)


def services_cites(texte: str) -> set[str]:
    return {m.group(1).lower() for m in _ADRESSE.finditer(texte)}


def correler(cfg: Config, anomalies: list[Anomalie], indices: list[Indice],
             changements: list[Changement], en_attente: dict[str, str] | None = None) -> Incident:
    """en_attente : services dont une anomalie est en cours de confirmation (service -> message).
    Sans cela, un service déjà malade mais pas encore confirmé passerait pour « sain »."""
    en_attente = {s: m for s, m in (en_attente or {}).items() if s not in {a.service for a in anomalies}}
    debut = min(a.debut for a in anomalies)
    internes = {i.service for i in indices if i.nouveau and not services_cites(i.modele)}
    touches = {a.service for a in anomalies} | internes | set(en_attente)
    candidats: dict[str, Candidat] = {}

    def candidat(s: str) -> Candidat:
        return candidats.setdefault(s, Candidat(s))

    for s in sorted(touches):
        c = candidat(s)
        propres = [a for a in anomalies if a.service == s]
        if propres:
            c.ajouter(2, f"en anomalie : {min(propres, key=lambda a: a.confirmee).message}")
        elif s in en_attente:
            c.ajouter(1, f"anomalie en cours de confirmation : {en_attente[s]}")
        dependances = [d for d in cfg.services.get(s, []) if d in touches]
        if dependances:
            c.ajouter(-1, f"dépend de {', '.join(dependances)}, lui-même touché : il subit peut-être")
        else:
            c.ajouter(2, "aucune de ses dépendances n'est touchée : la panne ne vient pas d'en dessous")
    for i in indices:
        if i.service not in cfg.services:
            continue
        cites = services_cites(i.modele) & set(cfg.services)
        if i.nouveau and not cites:
            candidat(i.service).ajouter(2, f"message d'erreur interne nouveau : « {i.modele} »")
        for autre in cites - touches:
            candidat(i.service).ajouter(1, f"ses appels vers {autre} échouent alors que {autre} va bien "
                                           f"(« {i.modele} ») : problème de son côté")

    suspects: dict[str, tuple[float, Changement, str]] = {}
    tous = set(cfg.services)
    for ch in changements:
        if ch.type != "deploiement" or not (debut - FENETRE_S <= ch.t <= debut + 60):
            continue
        large = set(ch.services) >= tous and len(tous) > 1
        delai = max(0, round(debut - ch.t))
        quand = f"{delai // 60} min {delai % 60:02d} s" if delai >= 60 else f"{delai} s"
        if ch.est_un_revert:
            points, nature = 0.5, "un revert (retour à un état connu)"
        elif large:
            points, nature = 1, "un déploiement de TOUS les services (suspect peu précis)"
        else:
            points, nature = (3 if debut - ch.t <= PROCHE_S else 1.5), "un déploiement ciblé"
        for s in ch.services:
            if s in candidats and (s not in suspects or points > suspects[s][0]):
                suspects[s] = (points, ch, f"{nature} le concerne, {quand} avant la panne : {ch.resume}")
    for s, (points, _, raison) in suspects.items():
        candidat(s).ajouter(points, raison)  # seul le suspect le plus fort compte

    classement = sorted(candidats.values(), key=lambda c: -c.score)
    cause = classement[0]
    ecart = cause.score - (classement[1].score if len(classement) > 1 else 0)
    confiance = "élevée" if ecart >= 3 else "moyenne" if ecart >= 1 else "faible"
    suspect = suspects.get(cause.service, (0, None, ""))[1]
    if suspect and suspects[cause.service][0] >= 3 and suspect.commits:
        sha, titre = suspect.commits[-1]
        action = f"annuler le commit {sha[:7]} « {titre} » (git revert, par une PR)"
        plan = ("revert", sha)
    else:
        action = f"redémarrer {cause.service} (kubectl rollout restart deployment/{cause.service})"
        plan = ("redemarrer", cause.service)
    demarrage = any(ch.type == "demarrage" and 0 <= debut - ch.t <= DEMARRAGE_S for ch in changements)
    return Incident(debut, sorted(touches), cause, confiance, classement[1:], suspect, action,
                    sorted(anomalies, key=lambda a: a.confirmee), indices,
                    "démarrage du cluster il y a moins de 10 min" if demarrage else "", plan)
