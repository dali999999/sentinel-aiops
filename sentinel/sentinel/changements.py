"""Les changements récents : qu'est-ce qui a bougé juste avant la panne ?

Deux sources :
  - Argo CD : chaque déploiement, avec la révision Git ; GitHub dit quels fichiers
    ont changé depuis le déploiement précédent, donc quels services sont concernés ;
  - Kubernetes : chaque nouvelle version d'un Deployment (ReplicaSet), y compris les
    redémarrages manuels (kubectl rollout restart) et le démarrage du cluster.
"""
from dataclasses import dataclass
from datetime import datetime

from .config import Config


@dataclass(frozen=True)
class Changement:
    t: float
    type: str  # « deploiement », « redemarrage » ou « demarrage »
    services: tuple[str, ...]
    resume: str
    revision: str = ""
    fichiers: tuple[str, ...] = ()
    commits: tuple[tuple[str, str], ...] = ()  # (sha, titre) des commits qui concernent les services

    @property
    def est_un_revert(self) -> bool:
        """Un revert restaure un état déjà connu : c'est en général une réparation, pas une cause."""
        return bool(self.commits) and all(titre.startswith("Revert ") for _, titre in self.commits)


def date_iso(texte: str) -> float:
    return datetime.fromisoformat(texte.replace("Z", "+00:00")).timestamp()


def services_touches(fichiers: list[str], cfg: Config) -> tuple[str, ...]:
    """Les services concernés par une liste de fichiers modifiés."""
    if any(f.startswith(c) for f in fichiers for c in cfg.fichiers_communs):
        return tuple(cfg.services)
    return tuple(s for s, prefixes in cfg.fichiers.items() if any(f.startswith(p) for f in fichiers for p in prefixes))


def depuis_argocd(application: dict, github, cfg: Config) -> list[Changement]:
    nom = application["metadata"]["name"]
    historique = sorted(application.get("status", {}).get("history", []), key=lambda h: h.get("id", 0))
    resultat = []
    for avant, h in zip([None] + historique, historique):
        t, revision = date_iso(h["deployedAt"]), h.get("revision", "")
        if avant is None:
            resultat.append(Changement(t, "demarrage", tuple(cfg.services),
                                       f"Argo CD : premier déploiement de {nom} ({revision[:7]})", revision))
            continue
        diff = github.comparer(avant["revision"], revision)
        touches = services_touches(diff["fichiers"], cfg)
        if not touches:
            continue  # rien qui concerne les services surveillés
        commits = diff["commits"]
        if len(commits) > 1:
            # Argo CD déploie d'un coup tout ce qui s'est accumulé : on ne garde que les
            # commits qui touchent vraiment un service (S5 : 3 commits, un seul coupable)
            commits = [(sha, titre) for sha, titre in commits
                       if services_touches(github.fichiers_du_commit(sha), cfg)] or commits
        titres = " ; ".join(f"« {titre} » ({sha[:7]})" for sha, titre in commits[-3:])
        resultat.append(Changement(t, "deploiement", touches, f"Argo CD a déployé {titres}", revision,
                                   tuple(f for f in diff["fichiers"] if services_touches([f], cfg)),
                                   tuple(commits)))
    return resultat


def depuis_replicasets(replicasets: list[dict], cfg: Config) -> list[Changement]:
    resultat = []
    for rs in replicasets:
        proprietaires = [o["name"] for o in rs["metadata"].get("ownerReferences", []) if o.get("kind") == "Deployment"]
        if not proprietaires or proprietaires[0] not in cfg.services:
            continue
        service, meta = proprietaires[0], rs["metadata"]
        t = date_iso(meta["creationTimestamp"])
        revision = meta.get("annotations", {}).get("deployment.kubernetes.io/revision", "?")
        annotations = rs["spec"]["template"]["metadata"].get("annotations", {})
        redemarre = annotations.get("kubectl.kubernetes.io/restartedAt")
        if revision == "1":
            type_, resume = "demarrage", f"{service} : démarrage (révision 1)"
        elif redemarre and abs(date_iso(redemarre) - t) < 120 and annotations.get("sentinel-aiops/incident"):
            type_ = "redemarrage"
            resume = f"{service} : redémarrage par Sentinel (incident n°{annotations['sentinel-aiops/incident']})"
        elif redemarre and abs(date_iso(redemarre) - t) < 120:
            type_, resume = "redemarrage", f"{service} : redémarrage manuel (kubectl rollout restart)"
        else:
            type_, resume = "deploiement", f"{service} : nouvelle version déployée (révision {revision})"
        resultat.append(Changement(t, type_, (service,), resume))
    return resultat


def collecter(cfg: Config, kube, github) -> list[Changement]:
    changements = []
    for app in cfg.argocd_applications:
        changements += depuis_argocd(
            kube.get(f"/apis/argoproj.io/v1alpha1/namespaces/{cfg.argocd_namespace}/applications/{app}"), github, cfg)
    argo = [c for c in changements if c.type == "deploiement"]
    for c in depuis_replicasets(kube.get(f"/apis/apps/v1/namespaces/{cfg.namespace}/replicasets")["items"], cfg):
        # La nouvelle version d'un Deployment qu'Argo CD vient de déployer : déjà comptée, avec son commit
        if c.type == "deploiement" and any(a.t - 30 <= c.t <= a.t + 300 and c.services[0] in a.services for a in argo):
            continue
        changements.append(c)
    return sorted(changements, key=lambda c: c.t)


def avant(changements: list[Changement], t: float, fenetre_s: float, apres_s: float = 0) -> list[Changement]:
    """Les changements entre t - fenêtre et t + apres_s, les plus récents d'abord."""
    return sorted((c for c in changements if t - fenetre_s <= c.t <= t + apres_s), key=lambda c: -c.t)
