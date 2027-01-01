import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from sentinel.logs import Ligne, Loki, hors_periodes, indices

IGNORER = [re.compile("^Fault configuration changed")]


def lignes(service, message, n, debut=0.0):
    return [Ligne(debut + i, service, "ERROR", message.format(i=i)) for i in range(n)]


def test_s5_un_message_nouveau_au_moment_de_la_panne():
    reference = lignes("orders", "Timeout calling GET http://catalog:8000/api/products/{i}", 12)
    recentes = (lignes("orders", "Cannot reach POST http://payment:8080/pay: [Errno 111] Connection refused", 40, 1000)
                + lignes("orders", "Timeout calling GET http://catalog:8000/api/products/{i}", 1, 1000))
    (i,) = indices(reference, recentes, 3600, 300, IGNORER)
    assert i.nouveau and i.service == "orders" and i.recent == 40
    assert "payment:8080" in i.modele
    assert "(40 fois, nouveau)" in i.resume


def test_les_messages_de_services_differents_ne_se_melangent_pas():
    """Constaté sur S5 : le timeout du frontend vers orders masquait celui d'orders vers payment:8080."""
    reference = lignes("frontend", "Timeout calling POST http://orders:8000/orders", 20)
    recentes = lignes("orders", "Timeout calling POST http://payment:8080/payments", 30, 1000)
    (i,) = indices(reference, recentes, 3600, 300, IGNORER)
    assert i.service == "orders" and i.nouveau and i.modele == "Timeout calling POST http://payment:8080/payments"


def test_une_forte_hausse_d_un_message_connu():
    reference = lignes("orders", "Timeout calling GET http://catalog:8000/api/products/{i}", 12)  # 1 / 5 min
    recentes = lignes("orders", "Timeout calling GET http://catalog:8000/api/products/{i}", 30, 1000)
    (i,) = indices(reference, recentes, 3600, 300, IGNORER)
    assert not i.nouveau and i.reference == 1.0 and "×30" in i.resume


def test_le_bruit_habituel_et_les_messages_rares_ne_sont_pas_des_indices():
    reference = lignes("catalog", "Waiting for database to become available", 120)  # 10 / 5 min
    recentes = (lignes("catalog", "Waiting for database to become available", 12, 1000)
                + lignes("orders", "Database connection pool exhausted", 2, 1000))
    assert indices(reference, recentes, 3600, 300, IGNORER) == []


def test_le_journal_des_interrupteurs_de_panne_est_ignore():
    recentes = [Ligne(1000 + i, "payment", "WARNING", "Fault configuration changed") for i in range(5)]
    assert indices([], recentes, 3600, 300, IGNORER) == []


class _FauxLoki(BaseHTTPRequestHandler):
    lignes = []  # (ns, ligne JSON)

    def log_message(self, *a):
        pass

    def do_GET(self):
        q = parse_qs(urlparse(self.path).query)
        debut, fin, limite = int(q["start"][0]), int(q["end"][0]), int(q["limit"][0])
        choisies = [(t, l) for t, l in self.lignes if debut <= t <= fin][:limite]
        corps = json.dumps({"status": "success", "data": {"result": [
            {"stream": {"service_name": "orders", "level": "ERROR"}, "values": [[str(t), l] for t, l in choisies]}]}})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(corps.encode())


def test_client_loki_lit_par_lots_et_analyse_le_json():
    _FauxLoki.lignes = [(i * 10**9, json.dumps({"level": "ERROR", "service": "orders", "message": f"erreur {i}"}))
                        for i in range(1, 26)] + [(30 * 10**9, "ligne brute, pas du JSON")]
    serveur = HTTPServer(("127.0.0.1", 0), _FauxLoki)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        lues = Loki(f"http://127.0.0.1:{serveur.server_port}").lignes("{}", 0, 100, lot=10)
    finally:
        serveur.shutdown()
    assert len(lues) == 26 and lues[0] == Ligne(1.0, "orders", "ERROR", "erreur 1")
    assert lues[-1].message == "ligne brute, pas du JSON" and lues[-1].service == "orders"


def test_les_erreurs_d_un_incident_precedent_ne_deviennent_pas_l_habitude():
    """Deux S1 à 7 min d'écart : le message de payment doit rester « nouveau » la 2e fois."""
    message = "Unhandled error while processing /payments: upstream returned an invalid response"
    reference = lignes("payment", message, 40, debut=100)  # pendant l'incident précédent (100 -> 400)
    recentes = lignes("payment", message, 20, debut=3000)
    (i,) = indices(hors_periodes(reference, [(100, 400)]), recentes, 3600, 300, IGNORER)
    assert i.nouveau and i.service == "payment"
