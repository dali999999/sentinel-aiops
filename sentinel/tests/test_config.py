import pytest

from sentinel.config import duree


def test_configuration_de_la_boutique(cfg):
    assert cfg.application == "boutique"
    assert set(cfg.services) == {"frontend", "orders", "catalog", "payment"}
    assert cfg.services["orders"] == ["catalog", "payment"]
    assert [s.nom for s in cfg.signaux] == ["erreurs", "latence", "memoire"]
    assert all("$namespace" not in s.requete and 'namespace="shop"' in s.requete for s in cfg.signaux)
    assert (cfg.pas_s, cfg.reference_s, cfg.exclusion_s, cfg.confirmations) == (15, 3600, 300, 2)
    assert cfg.loki == "http://loki.observability.svc:3100"
    assert cfg.logs_requete == '{namespace="shop", level=~"ERROR|WARNING|CRITICAL"}'
    assert cfg.logs_ignorer[0].search("Fault configuration changed")


@pytest.mark.parametrize("texte, secondes", [("15s", 15), ("5m", 300), ("1h", 3600), ("1.5m", 90), (30, 30)])
def test_durees(texte, secondes):
    assert duree(texte) == secondes


def test_duree_illisible():
    with pytest.raises(ValueError, match="durée illisible"):
        duree("5 minutes")
