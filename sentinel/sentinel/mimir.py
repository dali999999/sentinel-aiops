"""Client minimal de l'API Prometheus de Mimir (bibliothèque standard uniquement)."""
import json
import math
import urllib.parse
import urllib.request

Serie = list[tuple[float, float]]  # [(instant, valeur), …], dans l'ordre chronologique


class Mimir:
    def __init__(self, url: str, delai_s: float = 30):
        self.url, self.delai_s = url.rstrip("/"), delai_s

    def _get(self, chemin: str, params: dict) -> dict:
        req = f"{self.url}{chemin}?{urllib.parse.urlencode(params)}"
        with urllib.request.urlopen(req, timeout=self.delai_s) as r:
            reponse = json.load(r)
        if reponse.get("status") != "success":
            raise RuntimeError(f"Mimir : {reponse.get('error', reponse)}")
        return reponse["data"]

    def plage(self, requete: str, debut: float, fin: float, pas: float, etiquette: str) -> dict[str, Serie]:
        """Une série par valeur de l'étiquette (ex. une par service). Les NaN sont ignorés."""
        data = self._get("/api/v1/query_range",
                         {"query": requete, "start": f"{debut:.3f}", "end": f"{fin:.3f}", "step": f"{pas:g}"})
        series: dict[str, Serie] = {}
        for r in data["result"]:
            cle = r["metric"].get(etiquette)
            if cle is None:
                continue
            points = [(float(t), float(v)) for t, v in r["values"]]
            series[cle] = [(t, v) for t, v in points if math.isfinite(v)]
        return series
