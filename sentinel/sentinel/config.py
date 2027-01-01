"""Lecture de sentinel.yaml : tout ce qui est propre à l'application surveillée."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DUREE = re.compile(r"^(\d+(?:\.\d+)?)(s|m|h)$")


def duree(texte: str | int | float) -> float:
    """« 15s », « 5m », « 1h » -> secondes."""
    if isinstance(texte, (int, float)):
        return float(texte)
    m = _DUREE.match(texte.strip())
    if not m:
        raise ValueError(f"durée illisible : {texte!r} (exemples : 15s, 5m, 1h)")
    return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


@dataclass(frozen=True)
class Signal:
    nom: str
    type: str  # « ecart » ou « pente »
    requete: str
    etiquette: str
    description: str = ""
    unite: str = ""
    # type « ecart »
    ecart_min: float = 0.0
    facteur_min: float = 1.0
    z_min: float = 6.0
    # type « pente »
    fenetre_s: float = 180.0
    horizon_s: float = 300.0
    niveau_min: float = 0.5


@dataclass(frozen=True)
class Config:
    application: str
    namespace: str
    mimir: str
    services: dict[str, list[str]]
    signaux: list[Signal]
    pas_s: float = 15.0
    reference_s: float = 3600.0
    exclusion_s: float = 300.0
    reference_min_s: float = 900.0
    recul_max_s: float = 86400.0
    pas_reference_s: float = 60.0
    confirmations: int = 2
    loki: str = ""
    logs_requete: str = ""
    logs_fenetre_s: float = 300.0
    logs_min_occurrences: int = 3
    logs_facteur: float = 5.0
    logs_ignorer: tuple[re.Pattern, ...] = ()
    kubernetes: str = "https://kubernetes.default.svc"
    depot: str = ""
    argocd_namespace: str = "argocd"
    argocd_applications: tuple[str, ...] = ()
    fichiers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    fichiers_communs: tuple[str, ...] = ()
    changements_fenetre_s: float = 1800.0
    remediation_mode: str = "proposer"  # observer | proposer | agir
    remediation_confiance: str = "élevée"
    remediation_redemarrer: tuple[str, ...] = ()
    remediation_revert: bool = False
    remediation_delai_service_s: float = 900.0
    remediation_max_par_heure: int = 3
    remediation_verification_s: float = 300.0
    remediation_github_app: str = ""  # dossier du secret monté (app-id, private-key.pem)
    extra: dict = field(default_factory=dict)


def charger(chemin: str | Path) -> Config:
    brut = yaml.safe_load(Path(chemin).read_text())
    ns = brut["namespace"]
    det = brut.get("detection", {})
    logs = brut.get("logs", {})
    sources = brut["sources"]
    rem = brut.get("remediation", {})
    if rem.get("mode", "proposer") not in ("observer", "proposer", "agir"):
        raise ValueError(f"remediation.mode : {rem.get('mode')!r} (observer, proposer ou agir)")
    signaux = []
    for nom, s in brut["signaux"].items():
        if s["type"] not in ("ecart", "pente"):
            raise ValueError(f"signal {nom} : type inconnu {s['type']!r} (ecart ou pente)")
        signaux.append(Signal(
            nom=nom, type=s["type"], requete=s["requete"].replace("$namespace", ns),
            etiquette=s["etiquette"], description=s.get("description", ""), unite=s.get("unite", ""),
            ecart_min=float(s.get("ecart_min", 0)), facteur_min=float(s.get("facteur_min", 1)),
            z_min=float(s.get("z_min", 6)), fenetre_s=duree(s.get("fenetre", "3m")),
            horizon_s=duree(s.get("horizon", "5m")), niveau_min=float(s.get("niveau_min", 0.5)),
        ))
    return Config(
        application=brut["application"], namespace=ns, mimir=brut["sources"]["mimir"].rstrip("/"),
        services={n: list((v or {}).get("depend_de", [])) for n, v in brut["services"].items()},
        signaux=signaux, pas_s=duree(det.get("pas", "15s")), reference_s=duree(det.get("reference", "60m")),
        exclusion_s=duree(det.get("exclusion", "5m")), reference_min_s=duree(det.get("reference_min", "15m")),
        recul_max_s=duree(det.get("recul_max", "24h")), pas_reference_s=duree(det.get("pas_reference", "60s")),
        confirmations=int(det.get("confirmations", 2)),
        loki=brut["sources"].get("loki", "").rstrip("/"),
        logs_requete=logs.get("requete", "").replace("$namespace", ns),
        logs_fenetre_s=duree(logs.get("fenetre", "5m")),
        logs_min_occurrences=int(logs.get("min_occurrences", 3)),
        logs_facteur=float(logs.get("facteur", 5)),
        logs_ignorer=tuple(re.compile(m) for m in logs.get("ignorer", [])),
        kubernetes=sources.get("kubernetes", "https://kubernetes.default.svc").rstrip("/"),
        depot=sources.get("depot", ""),
        argocd_namespace=sources.get("argocd", {}).get("namespace", "argocd"),
        argocd_applications=tuple(sources.get("argocd", {}).get("applications", [])),
        fichiers={n: tuple((v or {}).get("fichiers", [])) for n, v in brut["services"].items()},
        fichiers_communs=tuple(brut.get("fichiers_communs", [])),
        changements_fenetre_s=duree(brut.get("changements", {}).get("fenetre", "30m")),
        remediation_mode=rem.get("mode", "proposer"),
        remediation_confiance=rem.get("confiance_min", "élevée"),
        remediation_redemarrer=tuple(rem.get("actions", {}).get("redemarrer", [])),
        remediation_revert=bool(rem.get("actions", {}).get("revert", False)),
        remediation_delai_service_s=duree(rem.get("delai_par_service", "15m")),
        remediation_max_par_heure=int(rem.get("max_par_heure", 3)),
        remediation_verification_s=duree(rem.get("verification", "5m")),
        remediation_github_app=rem.get("github_app", ""),
    )
