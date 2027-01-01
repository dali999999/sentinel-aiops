"""Petit serveur HTTP : /metrics pour Mimir, /health pour les sondes Kubernetes."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SILENCE_MAX_S = 120  # sans cycle réussi depuis 2 min, Sentinel se déclare en mauvaise santé


def demarrer(moteur, port: int = 8000, horloge=None) -> ThreadingHTTPServer:
    import time
    horloge = horloge or time.time

    class Gestionnaire(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # pas de journal d'accès : les sondes passent toutes les 10 s

        def _repondre(self, code: int, corps: str, type_: str = "text/plain; charset=utf-8") -> None:
            donnees = corps.encode()
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(donnees)))
            self.end_headers()
            self.wfile.write(donnees)

        def do_GET(self):
            if self.path == "/metrics":
                self._repondre(200, moteur.metriques(), "text/plain; version=0.0.4; charset=utf-8")
            elif self.path == "/health":
                dernier = moteur.stats["dernier_cycle"]
                # Au démarrage (aucun cycle encore), on laisse le temps du premier cycle
                sain = dernier == 0 or horloge() - dernier <= SILENCE_MAX_S
                self._repondre(200 if sain else 503, "ok" if sain else "aucun cycle réussi depuis 2 min")
            else:
                self._repondre(404, "introuvable")

    serveur = ThreadingHTTPServer(("0.0.0.0", port), Gestionnaire)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return serveur
