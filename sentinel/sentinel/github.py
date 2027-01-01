"""Ce qu'un déploiement a changé dans Git : l'API « compare » de GitHub (dépôt public).

Sans jeton, GitHub accepte 60 requêtes par heure : largement assez, car chaque
comparaison est gardée en mémoire. Un jeton (variable GITHUB_TOKEN) relève la limite.
"""
import json
import os
import urllib.request


class GitHub:
    def __init__(self, depot: str, jeton: str | None = None, delai_s: float = 15,
                 api: str = "https://api.github.com"):
        self.depot, self.delai_s, self.api = depot, delai_s, api
        self.jeton = jeton if jeton is not None else os.environ.get("GITHUB_TOKEN")
        self._cache: dict = {}

    def _get(self, chemin: str) -> dict:
        if chemin not in self._cache:
            req = urllib.request.Request(f"{self.api}/repos/{self.depot}{chemin}",
                                         headers={"Accept": "application/vnd.github+json"})
            if self.jeton:
                req.add_header("Authorization", f"Bearer {self.jeton}")
            with urllib.request.urlopen(req, timeout=self.delai_s) as r:
                self._cache[chemin] = json.load(r)
        return self._cache[chemin]

    def comparer(self, base: str, tete: str) -> dict:
        """{"fichiers": [...], "commits": [(sha, titre), …]} entre deux révisions."""
        d = self._get(f"/compare/{base}...{tete}")
        return {"fichiers": [f["filename"] for f in d.get("files", [])],
                "commits": [(c["sha"], c["commit"]["message"].splitlines()[0]) for c in d.get("commits", [])]}

    def fichiers_du_commit(self, sha: str) -> list[str]:
        return [f["filename"] for f in self._get(f"/commits/{sha}").get("files", [])]
