"""Le corrélateur sur les 5 scénarios mesurés : désigne-t-il la bonne cause ?"""
from sentinel.changements import Changement
from sentinel.correlateur import correler, services_cites
from sentinel.detecteur import Anomalie
from sentinel.logs import Indice

T0 = 1_000_000.0


def anomalie(service, signal="erreurs", apres=30, message=None):
    return Anomalie(signal, service, T0 + apres - 15, T0 + apres, message or f"{service} : {signal}", 1.0, 0.0, 10.0)


def indice(service, modele, nouveau=True):
    return Indice(service, modele, 40, 0.0 if nouveau else 4.0, nouveau, T0 + 5, modele)


def deploiement(service, avant_s, titre="config: changement", sha="f2705ca00"):
    return Changement(T0 - avant_s, "deploiement", (service,), f"Argo CD a déployé « {titre} »",
                      commits=((sha, titre),))


def test_services_cites():
    assert services_cites("Timeout calling POST http://payment:8080/payments") == {"payment"}
    assert services_cites("Database connection pool exhausted") == set()


def test_s1_payment_echoue_les_autres_relaient(cfg):
    inc = correler(cfg, [anomalie("frontend"), anomalie("orders", apres=45)], [
        indice("payment", "Unhandled error while processing /payments: upstream returned an invalid response"),
        indice("orders", "Upstream error <NUM> from POST http://payment:8000/payments"),
        indice("frontend", "Upstream error <NUM> from POST http://orders:8000/orders"),
    ], [])
    assert inc.cause.service == "payment"
    assert inc.action.startswith("redémarrer payment")
    assert any("message d'erreur interne nouveau" in r for r in inc.cause.raisons)


def test_s2_le_plus_profond_des_services_lents(cfg):
    inc = correler(cfg, [anomalie("frontend", "latence"), anomalie("catalog", "latence", 45),
                         anomalie("orders", "latence", 90)], [], [])
    assert inc.cause.service == "catalog" and inc.confiance == "élevée"
    assert [c.service for c in inc.autres] in (["frontend", "orders"], ["orders", "frontend"])


def test_s4_orders_seul_et_un_redemarrage_sans_importance(cfg):
    redemarrage = Changement(T0 - 169, "redemarrage", ("orders",), "orders : redémarrage manuel")
    inc = correler(cfg, [anomalie("orders", "latence")], [], [redemarrage])
    assert inc.cause.service == "orders" and inc.suspect is None
    assert inc.action.startswith("redémarrer orders")


def test_s5_mauvaise_configuration_deployee(cfg):
    inc = correler(cfg, [anomalie("orders"), anomalie("frontend", apres=45)], [
        indice("orders", "Timeout calling POST http://payment:8080/payments"),
        indice("frontend", "Upstream error <NUM> from POST http://orders:8000/orders"),
    ], [deploiement("orders", 17, "config(orders): nouvelle adresse du service de paiement")])
    assert inc.cause.service == "orders" and inc.confiance == "élevée"
    assert inc.suspect is not None and inc.action.startswith("annuler le commit f2705ca")
    assert any("alors que payment va bien" in r for r in inc.cause.raisons)


def test_s3_un_revert_recent_n_est_pas_accuse(cfg):
    revert = deploiement("orders", 177, 'Revert "config(orders): nouvelle adresse" (#34)', "fc7a2da00")
    inc = correler(cfg, [anomalie("orders", "memoire")], [], [revert])
    assert inc.cause.service == "orders"
    assert inc.action.startswith("redémarrer orders")  # et surtout pas « annuler le revert »


def test_un_deploiement_ancien_pese_moins(cfg):
    inc = correler(cfg, [anomalie("orders")], [], [deploiement("orders", 1500)])
    assert inc.action.startswith("redémarrer orders")  # 25 min avant : suspect, mais pas assez pour l'annuler
    assert any(r.startswith("+1.5 un déploiement ciblé le concerne, 25 min") for r in inc.cause.raisons)


def test_contexte_de_demarrage(cfg):
    demarrage = Changement(T0 - 90, "demarrage", tuple(cfg.services), "Argo CD : premier déploiement")
    inc = correler(cfg, [anomalie("frontend")], [], [demarrage])
    assert "démarrage du cluster" in inc.contexte


def test_une_nouvelle_version_de_toute_la_boutique_n_est_pas_annulee_d_office(cfg):
    """Constaté le 01/01 : panne S1 4 min après le déploiement de v1.0.6 -> « annuler v1.0.6 »."""
    def version(avant_s, numero, sha):
        return Changement(T0 - avant_s, "deploiement", tuple(cfg.services), f"Argo CD a déployé « deploy: v{numero} »",
                          commits=((sha, f"deploy: v{numero}"),))
    inc = correler(cfg, [anomalie("payment")],
                   [indice("payment", "Unhandled error while processing /payments: upstream returned an invalid response")],
                   [version(868, "1.0.5", "a54fa1200"), version(263, "1.0.6", "590372200")])
    assert inc.cause.service == "payment"
    assert inc.action.startswith("redémarrer payment")
    deploiements = [r for r in inc.cause.raisons if "déploiement" in r]
    assert len(deploiements) == 1 and deploiements[0].startswith("+1 un déploiement de TOUS les services")


def test_un_service_pas_encore_confirme_n_est_pas_sain(cfg):
    """Constaté le 01/01 : payment allait mal mais n'était pas encore confirmé ; orders a été accusé."""
    inc = correler(cfg, [anomalie("orders")],
                   [indice("orders", "Upstream error <NUM> from POST http://payment:8000/payments")], [],
                   en_attente={"payment": "payment : part de réponses en erreur (5xx) à 15.0 %"})
    assert inc.cause.service == "payment"
    assert not any("alors que payment va bien" in r for c in [inc.cause, *inc.autres] for r in c.raisons)
