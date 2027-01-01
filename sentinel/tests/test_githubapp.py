"""La PR de revert, contre un faux GitHub local : jamais de fusion, refus en cas de conflit."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote, urlparse, parse_qs

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from sentinel.githubapp import GitHubApp, RevertImpossible, jwt_app

CLE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = CLE.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption())


def b64(texte):
    return base64.b64encode(texte.encode()).decode()


def test_le_jwt_est_signe_par_la_cle_de_l_app():
    jeton = jwt_app("12345", PEM, maintenant=1_000_000)
    entete, charge, signature = jeton.split(".")
    dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    assert json.loads(dec(charge)) == {"iat": 999_940, "exp": 1_000_540, "iss": "12345"}
    CLE.public_key().verify(dec(signature), f"{entete}.{charge}".encode(), padding.PKCS1v15(), hashes.SHA256())


class FauxGitHub(BaseHTTPRequestHandler):
    """Dépôt x/y : le commit c2 (parent c1) a modifié a.yaml et créé b.yaml."""
    fichiers = {}   # (chemin, ref) -> (sha, contenu)
    appels = []
    prs_ouvertes = []

    def log_message(self, *a):
        pass

    def _repondre(self, code, corps=None):
        brut = json.dumps(corps).encode() if corps is not None else b""
        self.send_response(code)
        self.send_header("Content-Length", str(len(brut)))
        self.end_headers()
        self.wfile.write(brut)

    def _traiter(self):
        u = urlparse(self.path)
        chemin, q = unquote(u.path), parse_qs(u.query)
        longueur = int(self.headers.get("Content-Length") or 0)
        corps = json.loads(self.rfile.read(longueur)) if longueur else None
        auth = self.headers["Authorization"]
        FauxGitHub.appels.append((self.command, chemin, corps))
        if chemin.startswith("/app/") or chemin.endswith("/installation"):
            assert auth.count(".") == 2  # le JWT, pas le jeton
            if self.command == "GET":
                return self._repondre(200, {"id": 42})
            return self._repondre(201, {"token": "jeton-installation"})
        assert auth == "Bearer jeton-installation"
        if "/merge" in chemin:
            raise AssertionError("Sentinel ne doit JAMAIS fusionner")
        if chemin == "/repos/x/y/commits/c2":
            return self._repondre(200, {"commit": {"message": "feat: nouvelle adresse\n\ndétails"},
                                        "parents": [{"sha": "c1"}],
                                        "files": [{"filename": "a.yaml"}, {"filename": "b.yaml"}]})
        if chemin == "/repos/x/y/pulls" and self.command == "GET":
            return self._repondre(200, FauxGitHub.prs_ouvertes)
        if chemin == "/repos/x/y/pulls":
            return self._repondre(201, {"html_url": "https://github.com/x/y/pull/7"})
        if chemin == "/repos/x/y/git/ref/heads/main":
            return self._repondre(200, {"object": {"sha": "tete"}})
        if chemin == "/repos/x/y/git/refs":
            return self._repondre(201, {})
        if chemin.startswith("/repos/x/y/contents/"):
            fichier = chemin.removeprefix("/repos/x/y/contents/")
            if self.command == "GET":
                f = FauxGitHub.fichiers.get((fichier, q["ref"][0]))
                return self._repondre(200, {"sha": f[0], "content": b64(f[1])}) if f else self._repondre(404, {})
            return self._repondre(200, {})
        return self._repondre(404, {"message": "ressource inconnue"})

    do_GET = do_POST = do_PUT = do_DELETE = _traiter


@pytest.fixture
def github():
    FauxGitHub.appels, FauxGitHub.prs_ouvertes = [], []
    FauxGitHub.fichiers = {
        ("a.yaml", "c1"): ("s-a1", "url: http://payment:8080\n"),
        ("a.yaml", "c2"): ("s-a2", "url: http://payment:9999\n"),
        ("a.yaml", "main"): ("s-a2", "url: http://payment:9999\n"),
        ("b.yaml", "c2"): ("s-b2", "nouveau\n"),
        ("b.yaml", "main"): ("s-b2", "nouveau\n"),
    }
    serveur = HTTPServer(("127.0.0.1", 0), FauxGitHub)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    yield GitHubApp("x/y", "12345", PEM, api=f"http://127.0.0.1:{serveur.server_port}")
    serveur.shutdown()


def ecritures():
    return [(m, c, corps) for m, c, corps in FauxGitHub.appels if m in ("PUT", "DELETE", "POST")
            and "/app/" not in c]


def test_ouvre_la_pr_qui_annule_le_commit(github):
    assert github.ouvrir_pr_de_revert("c2", "incident n°3") == "https://github.com/x/y/pull/7"
    e = ecritures()
    assert e[0] == ("POST", "/repos/x/y/git/refs", {"ref": "refs/heads/sentinel/revert-c2", "sha": "tete"})
    methode, _, corps = e[1]  # a.yaml reprend sa version d'avant (c1)
    assert methode == "PUT" and base64.b64decode(corps["content"]).decode() == "url: http://payment:8080\n"
    assert corps["sha"] == "s-a2" and corps["branch"] == "sentinel/revert-c2"
    assert corps["message"].startswith('Revert "feat: nouvelle adresse"')
    assert e[2][0] == "DELETE" and e[2][2]["sha"] == "s-b2"  # b.yaml avait été créé : supprimé
    assert e[3][1] == "/repos/x/y/pulls" and e[3][2]["head"] == "sentinel/revert-c2"
    assert "ne fusionne jamais" in e[3][2]["body"]


def test_refuse_si_le_fichier_a_change_depuis(github):
    FauxGitHub.fichiers[("a.yaml", "main")] = ("s-a3", "url: autre\n")
    with pytest.raises(RevertImpossible, match="a.yaml a été modifié"):
        github.ouvrir_pr_de_revert("c2", "incident n°3")
    assert ecritures() == []  # rien écrit


def test_ne_duplique_pas_une_pr_deja_ouverte(github):
    FauxGitHub.prs_ouvertes = [{"html_url": "https://github.com/x/y/pull/5"}]
    assert github.ouvrir_pr_de_revert("c2", "incident n°4") == "https://github.com/x/y/pull/5"
    assert ecritures() == []


def test_sans_secret_monte_pas_d_app(tmp_path):
    assert GitHubApp.depuis_dossier("x/y", tmp_path) is None
    (tmp_path / "app-id").write_text("12345\n")
    (tmp_path / "private-key.pem").write_bytes(PEM)
    assert GitHubApp.depuis_dossier("x/y", tmp_path).app_id == "12345"
    (tmp_path / "app-id").write_text("VOTRE_APP_ID\n")  # vécu le 01/01 : l'exemple laissé tel quel
    with pytest.raises(ValueError, match="un nombre"):
        GitHubApp.depuis_dossier("x/y", tmp_path)


def test_le_message_de_github_est_garde(github):
    FauxGitHub.fichiers = {}
    import urllib.error
    with pytest.raises(urllib.error.HTTPError, match="ressource inconnue"):
        github._appel("GET", "/repos/x/y/inconnu")
