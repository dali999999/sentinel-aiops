"""Rejeu : que se serait-il passé si Sentinel avait surveillé les incidents déjà mesurés ?

On relit dans Mimir les données réelles de chaque incident du journal (mesures/incidents.jsonl)
et on y fait tourner le détecteur, pas à pas, comme s'il avait été là.
"""
import json
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .detecteur import Anomalie, Detecteur, recuperer

AVANT_S = 600  # on rejoue aussi les 10 min précédant la panne, pour compter les fausses alarmes


@dataclass
class Resultat:
    scenario: str
    titre: str
    mttd_alertes: float | None
    mttd_sentinel: float | None
    premiere: Anomalie | None
    fausses_alarmes: list[Anomalie]


def rejouer(cfg: Config, mimir, debut: float, fin: float) -> list[tuple[str, Anomalie]]:
    series = recuperer(cfg, mimir, debut, fin)
    det, evenements, t = Detecteur(cfg), [], debut
    while t <= fin:
        evenements += det.evaluer(series, t)
        t += cfg.pas_s
    return evenements


def rejouer_incident(cfg: Config, mimir, incident: dict) -> Resultat:
    t0 = incident["t0"]
    fin = incident.get("t3") or t0 + 1800
    debuts = [a for e, a in rejouer(cfg, mimir, t0 - AVANT_S, fin) if e == "debut"]
    apres = [a for a in debuts if a.confirmee >= t0]
    premiere = min(apres, key=lambda a: a.confirmee) if apres else None
    return Resultat(
        scenario=incident["scenario"], titre=incident.get("titre", ""),
        mttd_alertes=incident.get("mttd_s"),
        mttd_sentinel=round(premiere.confirmee - t0) if premiere else None,
        premiere=premiere, fausses_alarmes=[a for a in debuts if a.confirmee < t0],
    )


def lire_journal(chemin: str | Path, mode: str) -> list[dict]:
    lignes = Path(chemin).read_text().splitlines()
    return [e for e in map(json.loads, filter(str.strip, lignes))
            if e.get("mode") == mode and e.get("issue") == "retabli"]
