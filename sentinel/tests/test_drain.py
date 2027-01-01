from sentinel.drain import Drain, masquer


def test_masquage_garde_les_ports_et_les_noms():
    assert masquer("Cannot reach POST http://payment:8080/pay: [Errno 111] Connection refused") \
        == "Cannot reach POST http://payment:8080/pay: [Errno <NUM>] Connection refused"
    assert masquer("GET /api/products/12 took 1.5 s") == "GET /api/products/<NUM> took <NUM> s"
    assert masquer("order 3f2b8c1e-aaaa-4bbb-8ccc-1234567890ab from 10.2.0.17") == "order <UUID> from <IP>"
    assert masquer("trace 4bf92f3577b34da6a3ce929d0e0e4736") == "trace <HEX>"


def test_les_variantes_d_un_meme_message_forment_un_seul_modele():
    d = Drain()
    a = d.ajouter("Timeout calling GET http://catalog:8000/api/products/3")
    b = d.ajouter("Timeout calling GET http://catalog:8000/api/products/12")
    c = d.ajouter("Upstream error 503 from POST http://payment:8000/pay")
    d.ajouter("Upstream error 500 from POST http://payment:8000/pay")
    assert a is b and a.taille == 2
    assert a.texte == "Timeout calling GET http://catalog:8000/api/products/<NUM>"
    assert c is not a and c.texte == "Upstream error <NUM> from POST http://payment:8000/pay"


def test_des_messages_differents_restent_separes():
    d = Drain()
    a = d.ajouter("Database connection pool exhausted")
    b = d.ajouter("Database still unreachable, giving up")
    assert a is not b and len(d.modeles) == 2


def test_la_partie_qui_change_devient_un_joker():
    d = Drain()
    d.ajouter("Fault injected by operator alice during test")
    m = d.ajouter("Fault injected by operator bob during test")
    assert m.texte == "Fault injected by operator <*> during test"


def test_deux_adresses_differentes_ne_sont_jamais_fusionnees():
    """Scénario S5 : le mauvais port est toute l'information."""
    d = Drain()
    a = d.ajouter("Timeout calling POST http://payment:8000/payments")
    b = d.ajouter("Timeout calling POST http://payment:8080/payments")
    assert a is not b and "payment:8080" in b.texte
