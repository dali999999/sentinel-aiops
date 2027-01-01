"""Accès en lecture à l'API Kubernetes (bibliothèque standard uniquement).

Dans le cluster : le jeton du compte de service du pod. Depuis le PC : `kubectl proxy`,
qui s'occupe de l'authentification (http://localhost:8001, sans jeton).
"""
import json
import ssl
import urllib.request
from pathlib import Path

COMPTE = Path("/var/run/secrets/kubernetes.io/serviceaccount")


class Kube:
    def __init__(self, url: str, jeton: str | None = None, ca: str | None = None, delai_s: float = 15):
        self.url, self.jeton, self.delai_s = url.rstrip("/"), jeton, delai_s
        self.contexte = ssl.create_default_context(cafile=ca) if ca else None

    @classmethod
    def depuis(cls, url: str) -> "Kube":
        if url.startswith("https://") and (COMPTE / "token").exists():
            return cls(url, (COMPTE / "token").read_text().strip(), str(COMPTE / "ca.crt"))
        return cls(url)

    def _envoyer(self, req: urllib.request.Request) -> dict:
        if self.jeton:
            req.add_header("Authorization", f"Bearer {self.jeton}")
        with urllib.request.urlopen(req, timeout=self.delai_s, context=self.contexte) as r:
            return json.load(r)

    def get(self, chemin: str) -> dict:
        return self._envoyer(urllib.request.Request(self.url + chemin))

    def patch(self, chemin: str, corps: dict) -> dict:
        """Modification partielle (« strategic merge patch »), comme kubectl patch."""
        return self._envoyer(urllib.request.Request(
            self.url + chemin, data=json.dumps(corps).encode(), method="PATCH",
            headers={"Content-Type": "application/strategic-merge-patch+json"}))
