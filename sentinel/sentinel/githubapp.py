"""Le revert d'un commit, par une PR ouverte au nom de la GitHub App de Sentinel.

Sentinel OUVRE la PR ; un humain la FUSIONNE. Annuler du code en production reste
une décision humaine (un clic). Attention : la permission GitHub « Contents: write »
permettrait techniquement de fusionner, puisque main n'exige pas d'approbation ;
c'est ce code, qui n'appelle jamais l'API de fusion, qui garantit le « jamais seul ».

Comment, sans cloner le dépôt : pour chaque fichier touché par le commit fautif,
on remet sur une nouvelle branche la version d'avant le commit (API « Contents »).
Si un fichier a été modifié depuis par un autre commit, on refuse : c'est un revert
« avec conflit », qu'un humain doit faire lui-même.

Authentification : un jeton d'installation de 1 h, obtenu avec un JWT signé par la
clé privée de l'App (RS256). La clé est montée depuis un SealedSecret.
"""
import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _b64url(donnees: bytes) -> str:
    return base64.urlsafe_b64encode(donnees).rstrip(b"=").decode()


def jwt_app(app_id: str, cle_pem: bytes, maintenant: float | None = None) -> str:
    """JWT de l'App : valable 9 min, antidaté de 60 s (horloges décalées), signé RS256."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    t = int(maintenant or time.time())
    entete = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    charge = _b64url(json.dumps({"iat": t - 60, "exp": t + 540, "iss": str(app_id)}).encode())
    cle = serialization.load_pem_private_key(cle_pem, password=None)
    signature = cle.sign(f"{entete}.{charge}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{entete}.{charge}.{_b64url(signature)}"


class RevertImpossible(Exception):
    """Le revert ne peut pas se faire automatiquement : un humain doit le faire."""


class GitHubApp:
    def __init__(self, depot: str, app_id: str, cle_pem: bytes, api: str = "https://api.github.com",
                 branche_principale: str = "main", delai_s: float = 20):
        self.depot, self.app_id, self.cle_pem, self.api = depot, app_id, cle_pem, api.rstrip("/")
        self.principale, self.delai_s = branche_principale, delai_s
        self._jeton, self._expire = "", 0.0

    @classmethod
    def depuis_dossier(cls, depot: str, dossier: str | Path) -> "GitHubApp | None":
        """Depuis le secret monté (app-id, private-key.pem) ; None si l'App n'est pas configurée."""
        d = Path(dossier)
        if not (d / "app-id").exists() or not (d / "private-key.pem").exists():
            return None
        app_id = (d / "app-id").read_text().strip()
        if not app_id.isdigit():
            raise ValueError(f"{d / 'app-id'} doit contenir l'App ID (un nombre), pas {app_id[:20]!r}")
        return cls(depot, app_id, (d / "private-key.pem").read_bytes())

    # ------------------------------------------------------------ HTTP
    def _appel(self, methode: str, chemin: str, corps: dict | None = None, jeton: str | None = None):
        req = urllib.request.Request(
            f"{self.api}{chemin}", method=methode,
            data=json.dumps(corps).encode() if corps is not None else None,
            headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {jeton or self.jeton()}",
                     "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.delai_s) as r:
                brut = r.read()
                return json.loads(brut) if brut else None
        except urllib.error.HTTPError as e:
            # Le message de GitHub explique la cause (« 'iss' must be an Integer »…) : on le garde
            e.msg = f"{e.msg} : {e.read().decode(errors='replace')[:200]}"
            raise

    def jeton(self) -> str:
        """Jeton d'installation (1 h), renouvelé 5 min avant expiration."""
        if time.time() < self._expire - 300:
            return self._jeton
        jwt = jwt_app(self.app_id, self.cle_pem)
        installation = self._appel("GET", f"/repos/{self.depot}/installation", jeton=jwt)["id"]
        r = self._appel("POST", f"/app/installations/{installation}/access_tokens", {}, jeton=jwt)
        self._jeton = r["token"]
        self._expire = time.time() + 3600
        return self._jeton

    def _contenu(self, chemin: str, ref: str) -> dict | None:
        """{sha, content} d'un fichier à une révision donnée ; None s'il n'existe pas."""
        try:
            return self._appel("GET", f"/repos/{self.depot}/contents/{urllib.parse.quote(chemin)}"
                                      f"?ref={urllib.parse.quote(ref)}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    # ------------------------------------------------------------ revert
    def ouvrir_pr_de_revert(self, sha: str, explication: str) -> str:
        """Ouvre la PR qui annule le commit `sha` ; renvoie son adresse. Ne fusionne JAMAIS."""
        commit = self._appel("GET", f"/repos/{self.depot}/commits/{sha}")
        titre = commit["commit"]["message"].splitlines()[0]
        parent = commit["parents"][0]["sha"]
        branche = f"sentinel/revert-{sha[:7]}"
        existantes = self._appel("GET", f"/repos/{self.depot}/pulls?state=open&head="
                                        f"{urllib.parse.quote(self.depot.split('/')[0] + ':' + branche)}")
        if existantes:
            return existantes[0]["html_url"]  # déjà ouverte (incident précédent) : on ne la duplique pas

        # 1. Chaque fichier doit être resté tel que le commit l'a laissé, sinon : conflit, humain
        fichiers = []
        for f in commit["files"]:
            chemin = f["filename"]
            apres, actuel = self._contenu(chemin, sha), self._contenu(chemin, self.principale)
            if (apres or {}).get("sha") != (actuel or {}).get("sha"):
                raise RevertImpossible(f"{chemin} a été modifié depuis {sha[:7]} : revert à faire par un humain")
            fichiers.append((chemin, self._contenu(chemin, parent), actuel))

        # 2. Une branche partant de main, où chaque fichier reprend sa version d'avant le commit
        tete = self._appel("GET", f"/repos/{self.depot}/git/ref/heads/{self.principale}")["object"]["sha"]
        self._appel("POST", f"/repos/{self.depot}/git/refs", {"ref": f"refs/heads/{branche}", "sha": tete})
        message = f'Revert "{titre}"\n\nThis reverts commit {sha}.\nProposé par Sentinel : {explication}'
        for chemin, avant, actuel in fichiers:
            url = f"/repos/{self.depot}/contents/{urllib.parse.quote(chemin)}"
            if avant is None:  # le commit avait créé ce fichier : le revert le supprime
                if actuel is not None:
                    self._appel("DELETE", url, {"message": message, "sha": actuel["sha"], "branch": branche})
            else:
                corps = {"message": message, "content": avant["content"].replace("\n", ""), "branch": branche}
                if actuel is not None:
                    corps["sha"] = actuel["sha"]
                self._appel("PUT", url, corps)

        # 3. La PR : la CI la vérifie, un humain la fusionne
        pr = self._appel("POST", f"/repos/{self.depot}/pulls", {
            "title": f'Revert "{titre}"', "head": branche, "base": self.principale,
            "body": f"**Proposé automatiquement par Sentinel.**\n\n{explication}\n\n"
                    f"Annule {sha}. Vérifiez, puis fusionnez : Sentinel ne fusionne jamais lui-même."})
        return pr["html_url"]
