"""Les clients HTTP (Kubernetes, GitHub) contre de faux serveurs locaux."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sentinel.github import GitHub
from sentinel.kube import Kube


class _Serveur(BaseHTTPRequestHandler):
    vus = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        _Serveur.vus.append((self.path, self.headers.get("Authorization")))
        if "/compare/" in self.path:
            corps = {"files": [{"filename": "k8s/shop/base/orders.yaml"}],
                     "commits": [{"sha": "f2705ca0123", "commit": {"message": "config(orders): port\n\ndétails"}}]}
        else:
            corps = {"items": []}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(corps).encode())


@pytest.fixture
def serveur():
    s = HTTPServer(("127.0.0.1", 0), _Serveur)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    _Serveur.vus = []
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_kube_envoie_le_jeton(serveur):
    assert Kube(serveur, jeton="abc").get("/apis/apps/v1/namespaces/shop/replicasets") == {"items": []}
    assert _Serveur.vus == [("/apis/apps/v1/namespaces/shop/replicasets", "Bearer abc")]


def test_kube_depuis_le_pc_sans_jeton(serveur):
    Kube.depuis(serveur).get("/x")  # http:// (kubectl proxy) : jamais de jeton
    assert _Serveur.vus[-1][1] is None


def test_github_compare_et_cache(serveur):
    gh = GitHub("moi/depot", jeton="", api=serveur)
    d = gh.comparer("aaa", "bbb")
    gh.comparer("aaa", "bbb")
    assert d == {"fichiers": ["k8s/shop/base/orders.yaml"], "commits": [("f2705ca0123", "config(orders): port")]}
    assert _Serveur.vus == [("/repos/moi/depot/compare/aaa...bbb", None)]  # une seule requête
