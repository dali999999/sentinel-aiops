"""Les logs d'erreur : quels messages sont NOUVEAUX ou en forte hausse au moment de la panne ?

On regroupe en modèles (Drain) les logs d'erreur de la période de référence et ceux de la
période récente, puis on compare. Un modèle jamais vu avant, qui apparaît pile au moment
de la panne, est souvent l'indice le plus parlant (« connection refused to payment:8080 »).
"""
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .drain import Drain


@dataclass(frozen=True)
class Ligne:
    t: float
    service: str
    niveau: str
    message: str


@dataclass(frozen=True)
class Indice:
    service: str
    modele: str
    recent: int  # occurrences dans la période récente
    reference: int  # occurrences dans la période de référence (ramenées à la même durée)
    nouveau: bool
    premier: float  # première occurrence récente
    exemple: str

    @property
    def resume(self) -> str:
        quoi = "nouveau" if self.nouveau else f"×{self.recent / max(self.reference, 1e-9):.0f}"
        return f"{self.service} : « {self.modele} » ({self.recent} fois, {quoi})"


class Loki:
    def __init__(self, url: str, delai_s: float = 30):
        self.url, self.delai_s = url.rstrip("/"), delai_s

    def lignes(self, requete: str, debut: float, fin: float, lot: int = 5000) -> list[Ligne]:
        """Toutes les lignes entre debut et fin, lues par lots dans l'ordre chronologique."""
        resultat, curseur = [], int(debut * 1e9)
        while True:
            params = {"query": requete, "start": str(curseur), "end": str(int(fin * 1e9)),
                      "limit": str(lot), "direction": "forward"}
            with urllib.request.urlopen(f"{self.url}/loki/api/v1/query_range?{urllib.parse.urlencode(params)}",
                                        timeout=self.delai_s) as r:
                data = json.load(r)["data"]["result"]
            lot_lu = []
            for flux in data:
                etiquettes = flux["stream"]
                for ts, brut in flux["values"]:
                    lot_lu.append((int(ts), _analyser(int(ts), brut, etiquettes)))
            resultat += [l for _, l in lot_lu]
            if len(lot_lu) < lot:
                break
            curseur = max(ts for ts, _ in lot_lu) + 1  # lot plein : on reprend après la dernière ligne
        return sorted(resultat, key=lambda l: l.t)


def _analyser(ts_ns: int, brut: str, etiquettes: dict) -> Ligne:
    try:
        d = json.loads(brut)
    except ValueError:
        d = {"message": brut}
    return Ligne(ts_ns / 1e9, d.get("service") or etiquettes.get("service_name", "?"),
                 d.get("level") or etiquettes.get("level", "?"), str(d.get("message", brut)))


def hors_periodes(lignes: list[Ligne], periodes: list[tuple[float, float]], marge_s: float = 300) -> list[Ligne]:
    """Retire les lignes écrites pendant un incident passé (et jusqu'à 5 min après) :
    les erreurs d'une panne précédente ne doivent pas devenir « l'habitude »."""
    return [l for l in lignes if not any(d <= l.t <= f + marge_s for d, f in periodes)]


def indices(reference: list[Ligne], recentes: list[Ligne], duree_reference: float, duree_recente: float,
            ignorer: list[re.Pattern] = (), min_occurrences: int = 3, facteur: float = 5.0) -> list[Indice]:
    """Les modèles nouveaux ou en forte hausse, les plus parlants d'abord."""
    drains: dict[str, Drain] = {}  # un regroupement par service : leurs messages ne se mélangent pas
    compte: dict[tuple[str, int], dict] = {}
    for periode, lignes in (("reference", reference), ("recent", recentes)):
        for l in lignes:
            if any(m.search(l.message) for m in ignorer):
                continue
            modele = drains.setdefault(l.service, Drain()).ajouter(l.message)
            c = compte.setdefault((l.service, modele.id), {"reference": 0, "recent": 0, "premier": None,
                                                           "exemple": l.message, "modele": modele})
            c[periode] += 1
            if periode == "recent" and c["premier"] is None:
                c["premier"], c["exemple"] = l.t, l.message
    echelle = duree_recente / duree_reference if duree_reference else 0.0
    resultat = []
    for (service, _), c in compte.items():
        attendu = c["reference"] * echelle
        nouveau = c["reference"] == 0
        if c["recent"] >= min_occurrences and (nouveau or c["recent"] >= facteur * attendu):
            resultat.append(Indice(service, c["modele"].texte, c["recent"], round(attendu, 1), nouveau,
                                   c["premier"], c["exemple"]))
    return sorted(resultat, key=lambda i: (not i.nouveau, i.premier))
