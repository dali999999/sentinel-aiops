"""Une fausse Mimir : les séries sont des fonctions du temps, échantillonnées comme le ferait Mimir."""
import random
from pathlib import Path

import pytest

from sentinel import config

CONFIG = Path(__file__).resolve().parents[1] / "sentinel.yaml"
T0 = 1_800_000_000.0  # instant de la panne dans les tests


class FausseMimir:
    def __init__(self, fonctions: dict[str, dict[str, callable]]):
        self.fonctions = fonctions  # {"latence": {"orders": f(t)}, …}
        self.appels = 0

    def plage(self, requete, debut, fin, pas, etiquette):
        self.appels += 1
        signal = ("sentinel" if "sentinel_anomalie_active" in requete else  # sa mémoire, clé « signal:cible »
                  "memoire" if "container_memory" in requete else
                  "latence" if "histogram_quantile" in requete else "erreurs")
        series = {}
        for service, f in self.fonctions.get(signal, {}).items():
            points, t = [], debut
            while t <= fin:
                v = f(t)
                if v is not None:
                    points.append((t, v))
                t += pas
            series[service] = points
        return series


@pytest.fixture
def cfg():
    return config.charger(CONFIG)


def bruit(centre: float, ecart: float, graine: int = 1):
    rng = random.Random(graine)
    return lambda t: max(0.0, rng.gauss(centre, ecart))


@pytest.fixture
def fausse_mimir():
    return FausseMimir
