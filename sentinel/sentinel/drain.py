"""Drain : regroupe des lignes de logs en « modèles » (He et al., ICWS 2017).

    « Cannot reach GET http://catalog:8000/api/products/3: timed out »
    « Cannot reach GET http://catalog:8000/api/products/12: timed out »
        -> modèle « Cannot reach GET http://catalog:8000/api/products/<NUM>: timed out »

Réimplémentation courte de l'algorithme, plutôt que la bibliothèque drain3 : sa dernière
version (2022) impose des versions anciennes de jsonpickle et cachetools.

Deux étapes :
  1. Masquage : les valeurs variables évidentes (nombres, UUID, identifiants hexadécimaux, IP)
     deviennent <NUM>, <UUID>… Les ports (« payment:8080 ») sont gardés : ils sont souvent
     l'indice lui-même (scénario S5).
  2. Regroupement : deux lignes de même longueur et de même premier mot qui partagent
     au moins `seuil` de leurs mots vont dans le même modèle ; les mots qui diffèrent
     deviennent <*>. Exception : deux adresses différentes (« http://payment:8000/… » et
     « http://payment:8080/… ») ne sont jamais fusionnées, car l'adresse est souvent
     toute l'information (constaté sur le scénario S5).
"""
import re
from dataclasses import dataclass

JOKER = "<*>"
_MASQUES = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<UUID>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<HEX>"),
    (re.compile(r"(?<![:\w.])\d+(?:\.\d+)?(?![\w.])"), "<NUM>"),
]


def masquer(message: str) -> str:
    for motif, remplacement in _MASQUES:
        message = motif.sub(remplacement, message)
    return message


@dataclass
class Modele:
    id: int
    mots: list[str]
    taille: int = 0  # nombre de lignes regroupées

    @property
    def texte(self) -> str:
        return " ".join(self.mots)


def _similarite(modele: list[str], mots: list[str]) -> float:
    if any(a != b and "://" in a + b for a, b in zip(modele, mots)):
        return 0.0  # deux adresses différentes : deux messages différents
    return sum(a == b for a, b in zip(modele, mots) if a != JOKER) / len(mots)


class Drain:
    def __init__(self, seuil: float = 0.5):
        self.seuil = seuil
        self.groupes: dict[tuple[int, str], list[Modele]] = {}
        self.modeles: list[Modele] = []

    def ajouter(self, message: str) -> Modele:
        mots = masquer(message).split()
        if not mots:
            mots = [""]
        groupe = self.groupes.setdefault((len(mots), mots[0]), [])
        meilleur = max(groupe, key=lambda m: _similarite(m.mots, mots), default=None)
        if meilleur is not None and _similarite(meilleur.mots, mots) >= self.seuil:
            meilleur.mots = [a if a == b else JOKER for a, b in zip(meilleur.mots, mots)]
        else:
            meilleur = Modele(len(self.modeles) + 1, mots)
            groupe.append(meilleur)
            self.modeles.append(meilleur)
        meilleur.taille += 1
        return meilleur
