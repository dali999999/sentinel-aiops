"""Détecteur d'anomalies : chaque service est comparé à SON habitude, pas à un seuil fixe.

Deux façons de juger un signal (voir sentinel.yaml) :
  ecart : la valeur actuelle s'éloigne-t-elle fortement de l'habitude ?
          L'habitude = la médiane de la dernière heure, et sa dispersion = la MAD
          (écart absolu médian). Les deux sont « robustes » : un pic isolé ne les déforme pas.
  pente : au rythme actuel, dans combien de temps atteindra-t-on 100 % ?
          (régression linéaire sur les dernières minutes, pour la mémoire)

Une anomalie n'est déclarée qu'après plusieurs évaluations anormales d'affilée
(« confirmations »), et close après autant d'évaluations normales.

D'où vient l'habitude ? Des dernières données DISPONIBLES (jusqu'à 24 h en arrière),
et pas seulement de la dernière heure : le cluster est détruit chaque soir, mais Mimir
garde l'historique dans son bucket. Dès le démarrage, Sentinel connaît donc la boutique.
Les périodes où une anomalie était en cours sont retirées de l'habitude : une panne
ne doit jamais devenir « normale », même si une autre la suit de près.
"""
import statistics
from dataclasses import dataclass, field

from .config import Config, Signal
from .mimir import Serie


@dataclass(frozen=True)
class Constat:
    """Le jugement d'un signal, pour un service, à un instant."""
    signal: str
    service: str
    t: float
    anormal: bool
    valeur: float
    reference: float | None  # habitude (ecart) ou secondes avant saturation (pente)
    score: float | None
    message: str


@dataclass
class Anomalie:
    signal: str
    service: str
    debut: float  # première évaluation anormale
    confirmee: float  # instant où elle est déclarée (après les confirmations)
    message: str
    valeur: float
    reference: float | None
    score: float | None
    fin: float | None = None


def ecart(valeur: float, historique: list[float], s: Signal) -> tuple[bool, float, float]:
    """(anormal ?, score robuste, habitude)."""
    habitude = statistics.median(historique)
    mad = statistics.median(abs(x - habitude) for x in historique)
    # Plancher de dispersion : un service parfaitement stable (MAD = 0) ne doit pas
    # crier à l'anomalie pour une variation minuscule.
    dispersion = max(1.4826 * mad, s.ecart_min / s.z_min if s.z_min else 0.0, 1e-9)
    score = (valeur - habitude) / dispersion
    anormal = (valeur - habitude >= s.ecart_min
               and valeur >= s.facteur_min * habitude
               and score >= s.z_min)
    return anormal, score, habitude


def saturation(points: Serie) -> tuple[float, float | None]:
    """(niveau actuel estimé, secondes avant 100 %) par régression linéaire.
    Secondes = None si le niveau ne monte pas."""
    if len(points) < 4:
        return (points[-1][1] if points else 0.0), None
    n = len(points)
    mt = sum(t for t, _ in points) / n
    mv = sum(v for _, v in points) / n
    var = sum((t - mt) ** 2 for t, _ in points)
    if var == 0:
        return mv, None
    pente = sum((t - mt) * (v - mv) for t, v in points) / var
    niveau = mv + pente * (points[-1][0] - mt)
    if pente <= 0:
        return niveau, None
    return niveau, max(0.0, (1.0 - niveau) / pente)


def _format(v: float, unite: str) -> str:
    if unite == "%":
        return f"{v * 100:.1f} %"
    if unite == "s":
        return f"{v * 1000:.0f} ms" if v < 1 else f"{v:.2f} s"
    return f"{v:.3g}{unite}"


def _entre(serie: Serie, debut: float, fin: float) -> list[float]:
    return [v for t, v in serie if debut < t <= fin]


@dataclass
class Donnees:
    """Pour chaque signal : les séries récentes (pas fin) et l'historique d'apprentissage (pas large)."""
    actuel: dict[str, dict[str, Serie]] = field(default_factory=dict)
    reference: dict[str, dict[str, Serie]] = field(default_factory=dict)


class Detecteur:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.anormaux: dict[tuple[str, str], list[Constat]] = {}  # série d'évaluations anormales en cours
        self.normaux: dict[tuple[str, str], int] = {}
        self.actives: dict[tuple[str, str], Anomalie] = {}
        self.periodes: dict[tuple[str, str], list[tuple[float, float]]] = {}  # anomalies passées et en cours

    def _hors_anomalies(self, cle: tuple[str, str], t: float) -> bool:
        return not any(d <= t <= f for d, f in self.periodes.get(cle, []))

    def habitude(self, cle: tuple[str, str], serie: Serie, t: float) -> list[float]:
        """Les dernières valeurs disponibles avant t - exclusion, hors périodes d'anomalie."""
        cfg = self.cfg
        limite, recul = t - cfg.exclusion_s, t - cfg.recul_max_s
        utiles = [v for ti, v in serie if recul < ti <= limite and self._hors_anomalies(cle, ti)]
        return utiles[-int(cfg.reference_s // cfg.pas_reference_s):]

    def constater(self, donnees: Donnees, t: float) -> list[Constat]:
        """Juge chaque signal de chaque service à l'instant t."""
        cfg, constats = self.cfg, []
        for s in cfg.signaux:
            for service, serie in donnees.actuel.get(s.nom, {}).items():
                if service not in cfg.services:
                    continue
                actuels = _entre(serie, t - 2 * cfg.pas_s, t)
                if not actuels:
                    continue  # pas de donnée fraîche : on ne juge pas
                if s.type == "ecart":
                    historique = self.habitude((s.nom, service), donnees.reference.get(s.nom, {}).get(service, []), t)
                    if len(historique) * cfg.pas_reference_s < cfg.reference_min_s:
                        continue  # encore en apprentissage
                    valeur = actuels[-1]
                    anormal, score, habitude = ecart(valeur, historique, s)
                    message = (f"{service} : {s.description} à {_format(valeur, s.unite)}, "
                               f"habituellement {_format(habitude, s.unite)}")
                    constats.append(Constat(s.nom, service, t, anormal, valeur, habitude, score, message))
                else:
                    points = [(ti, v) for ti, v in serie if t - s.fenetre_s < ti <= t]
                    niveau, secondes = saturation(points)
                    anormal = secondes is not None and secondes <= s.horizon_s and niveau >= s.niveau_min
                    message = (f"{service} : {s.description} à {_format(niveau, s.unite)}, "
                               + (f"limite atteinte dans ~{secondes:.0f} s" if secondes is not None
                                  else "stable"))
                    constats.append(Constat(s.nom, service, t, anormal, niveau, secondes, None, message))
        return constats

    def evaluer(self, donnees: Donnees, t: float) -> list[tuple[str, Anomalie]]:
        """Événements à l'instant t : (« debut », anomalie) ou (« fin », anomalie)."""
        evenements = []
        for c in self.constater(donnees, t):
            cle = (c.signal, c.service)
            if c.anormal:
                self.normaux[cle] = 0
                suite = self.anormaux.setdefault(cle, [])
                suite.append(c)
                if cle not in self.actives and len(suite) >= self.cfg.confirmations:
                    a = Anomalie(c.signal, c.service, suite[0].t, t, c.message, c.valeur, c.reference, c.score)
                    self.actives[cle] = a
                    self.periodes.setdefault(cle, []).append((a.debut, float("inf")))
                    evenements.append(("debut", a))
            else:
                self.anormaux.pop(cle, None)
                if cle in self.actives:
                    self.normaux[cle] = self.normaux.get(cle, 0) + 1
                    if self.normaux[cle] >= self.cfg.confirmations:
                        a = self.actives.pop(cle)
                        a.fin = t
                        self.periodes[cle][-1] = (a.debut, t)
                        evenements.append(("fin", a))
        return evenements


def periodes(points: Serie, pas: float) -> list[tuple[float, float]]:
    """Des instants où une anomalie était active -> des périodes (début, fin).
    Deux points séparés de plus de 2 pas appartiennent à deux périodes différentes."""
    resultat: list[tuple[float, float]] = []
    for t, _ in sorted(points):
        if resultat and t - resultat[-1][1] <= 2 * pas:
            resultat[-1] = (resultat[-1][0], t)
        else:
            resultat.append((t, t))
    return [(d, f + pas) for d, f in resultat]


def recuperer_actuel(cfg: Config, mimir, debut: float, fin: float) -> dict[str, dict[str, Serie]]:
    """Les séries récentes (pas fin), une requête par signal."""
    series = {}
    for s in cfg.signaux:
        recent = max(2 * cfg.pas_s, s.fenetre_s if s.type == "pente" else 0) + cfg.pas_s
        series[s.nom] = mimir.plage(s.requete, debut - recent, fin, cfg.pas_s, s.etiquette)
    return series


def recuperer_reference(cfg: Config, mimir, debut: float, fin: float) -> dict[str, dict[str, Serie]]:
    """L'historique d'apprentissage (pas large, jusqu'à recul_max en arrière)."""
    return {s.nom: mimir.plage(s.requete, debut - cfg.recul_max_s, fin - cfg.exclusion_s,
                               cfg.pas_reference_s, s.etiquette)
            for s in cfg.signaux if s.type == "ecart"}


def recuperer(cfg: Config, mimir, debut: float, fin: float) -> Donnees:
    """Tout ce qu'il faut pour évaluer entre debut et fin."""
    return Donnees(recuperer_actuel(cfg, mimir, debut, fin), recuperer_reference(cfg, mimir, debut, fin))
