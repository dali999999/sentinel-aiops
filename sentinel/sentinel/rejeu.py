"""Rejeu : que se serait-il passé si Sentinel avait surveillé les incidents déjà mesurés ?

On relit dans Mimir les données réelles de chaque incident du journal (mesures/incidents.jsonl)
et on y fait tourner le détecteur, pas à pas, comme s'il avait été là.
Le détecteur démarre une heure avant la panne : il voit donc aussi un éventuel incident
précédent, et ne l'apprend pas comme « normal ».
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .detecteur import Anomalie, Constat, Detecteur, recuperer

AVANT_S = 600  # fenêtre avant la panne où une anomalie compte comme fausse alarme
APRES_INCIDENT_S = 300  # une anomalie jusqu'à 5 min après la fin d'un incident lui appartient encore


@dataclass
class Resultat:
    scenario: str
    titre: str
    mttd_alertes: float | None
    mttd_sentinel: float | None
    premiere: Anomalie | None
    fausses_alarmes: list[Anomalie]
    incident_precedent: list[Anomalie]
    trace: list[Constat] = field(default_factory=list)
    anomalies: list[Anomalie] = field(default_factory=list)  # toutes celles confirmées après t0


def rejouer(cfg: Config, mimir, debut: float, fin: float, trace: str | None = None):
    """Évènements du détecteur entre debut et fin ; et, si demandé, tous les jugements « signal:service »."""
    donnees = recuperer(cfg, mimir, debut, fin)
    det, evenements, jugements, t = Detecteur(cfg), [], [], debut
    while t <= fin:
        if trace:
            jugements += [c for c in det.constater(donnees, t) if f"{c.signal}:{c.service}" == trace]
        evenements += det.evaluer(donnees, t)
        t += cfg.pas_s
    return evenements, jugements


def rejouer_incident(cfg: Config, mimir, incident: dict, journal: list[dict] = (),
                     trace: str | None = None) -> Resultat:
    t0 = incident["t0"]
    fin = incident.get("t3") or t0 + 1800
    debut = t0 - cfg.reference_s - cfg.exclusion_s
    evenements, jugements = rejouer(cfg, mimir, debut, fin, trace)
    debuts = [a for e, a in evenements if e == "debut" and a.confirmee >= t0 - AVANT_S]
    apres = [a for a in debuts if a.confirmee >= t0]
    premiere = min(apres, key=lambda a: a.confirmee) if apres else None

    def pendant_un_autre(a: Anomalie) -> bool:
        return any(e is not incident and e["t0"] <= a.debut <= (e.get("t3") or e["t0"]) + APRES_INCIDENT_S
                   for e in journal)

    avant = [a for a in debuts if a.confirmee < t0]
    return Resultat(
        scenario=incident["scenario"], titre=incident.get("titre", ""),
        mttd_alertes=incident.get("mttd_s"),
        mttd_sentinel=round(premiere.confirmee - t0) if premiere else None, premiere=premiere,
        fausses_alarmes=[a for a in avant if not pendant_un_autre(a)],
        incident_precedent=[a for a in avant if pendant_un_autre(a)],
        trace=[c for c in jugements if c.t >= t0 - AVANT_S], anomalies=apres,
    )


def lire_journal(chemin: str | Path) -> list[dict]:
    lignes = Path(chemin).read_text().splitlines()
    return [json.loads(l) for l in lignes if l.strip()]


def incidents_a_rejouer(journal: list[dict], mode: str) -> list[dict]:
    return [e for e in journal if e.get("mode") == mode and e.get("issue") == "retabli"]
