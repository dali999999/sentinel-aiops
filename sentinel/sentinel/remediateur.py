"""Le remédiateur : Sentinel applique lui-même la réparation… mais seulement si tout le permet.

Garde-fous, dans l'ordre (le premier qui dit non arrête tout) :
  1. le mode global : « observer » (rien), « proposer » (journalise seulement), « agir » ;
  2. la confiance de l'analyse doit être au moins celle exigée (« élevée » par défaut) ;
  3. jamais juste après un démarrage du cluster (anomalies attendues) ;
  4. l'action et sa cible doivent être dans la liste blanche de sentinel.yaml
     (le revert exige en plus que la GitHub App de Sentinel soit configurée) ;
  5. au plus une action par service toutes les 15 min, et 3 par heure en tout :
     une réparation qui ne marche pas ne doit pas tourner en boucle ;
  6. une seule action par incident : si elle échoue, un humain prend la main.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import Config
from .correlateur import Incident

CONFIANCES = {"faible": 0, "moyenne": 1, "élevée": 2}


@dataclass(frozen=True)
class Decision:
    type: str  # « redemarrer », « revert » ou « » (aucune action possible)
    cible: str
    executer: bool  # False : proposée seulement, ou refusée
    raison: str


class Remediateur:
    def __init__(self, cfg: Config, kube, github=None):
        self.cfg, self.kube, self.github = cfg, kube, github  # github : GitHubApp, ou None
        self.historique: list[tuple[float, str, str]] = []  # (instant, type, cible) des actions exécutées

    def decider(self, incident: Incident, t: float) -> Decision:
        cfg = self.cfg
        type_, cible = incident.plan
        if not type_:
            return Decision("", "", False, "aucune action planifiée")
        if cfg.remediation_mode == "observer":
            return Decision(type_, cible, False, "mode « observer » : aucune action")
        if CONFIANCES.get(incident.confiance, 0) < CONFIANCES.get(cfg.remediation_confiance, 2):
            return Decision(type_, cible, False,
                            f"confiance {incident.confiance}, « {cfg.remediation_confiance} » exigée : un humain décide")
        if incident.contexte:
            return Decision(type_, cible, False, f"contexte particulier ({incident.contexte}) : un humain décide")
        if type_ == "revert" and cfg.remediation_revert and self.github is None:
            return Decision(type_, cible, False, "revert autorisé mais GitHub App absente : un humain décide")
        autorise = (cible in cfg.remediation_redemarrer if type_ == "redemarrer"
                    else cfg.remediation_revert if type_ == "revert" else False)
        if not autorise:
            return Decision(type_, cible, False, f"« {type_} {cible[:12]} » n'est pas dans la liste blanche")
        recentes = [(ti, ty, ci) for ti, ty, ci in self.historique if t - ti < 3600]
        if any(ci == cible and t - ti < cfg.remediation_delai_service_s for ti, _, ci in recentes):
            return Decision(type_, cible, False,
                            f"{cible} a déjà été réparé il y a moins de {cfg.remediation_delai_service_s / 60:g} min")
        if len(recentes) >= cfg.remediation_max_par_heure:
            return Decision(type_, cible, False, f"déjà {len(recentes)} actions cette heure-ci : un humain décide")
        if cfg.remediation_mode == "proposer":
            return Decision(type_, cible, False, "mode « proposer » : action suggérée, non exécutée")
        return Decision(type_, cible, True, "tous les garde-fous sont satisfaits")

    def executer(self, decision: Decision, numero: int, t: float, explication: str = "") -> str:
        """Exécute l'action ; renvoie un détail lisible (ex. l'adresse de la PR de revert)."""
        if decision.type == "revert":
            # Sentinel OUVRE la PR ; un humain la fusionne (voir githubapp.py)
            url = self.github.ouvrir_pr_de_revert(decision.cible, f"incident n°{numero} : {explication}")
            self.historique.append((t, decision.type, decision.cible))
            return url
        if decision.type != "redemarrer":
            raise NotImplementedError(f"action « {decision.type} » inconnue")
        maintenant = datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")
        # Exactement ce que fait « kubectl rollout restart », plus le numéro de l'incident (traçabilité)
        self.kube.patch(f"/apis/apps/v1/namespaces/{self.cfg.namespace}/deployments/{decision.cible}",
                        {"spec": {"template": {"metadata": {"annotations": {
                            "kubectl.kubernetes.io/restartedAt": maintenant,
                            "sentinel-aiops/incident": str(numero)}}}}})
        self.historique.append((t, decision.type, decision.cible))
        return f"deployment/{decision.cible} redémarré"
