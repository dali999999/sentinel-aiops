"""Tests des calculs de chaos.py (sans cluster)."""
import importlib.util
import random
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("chaos", RACINE / "scripts" / "chaos.py")
chaos = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chaos)


def test_les_cinq_premiers_incidents_couvrent_les_cinq_scenarios():
    journal, rng = [], random.Random(42)
    for _ in range(5):
        s = chaos.choisir_scenario(journal, rng, "sans-sentinel")
        journal.append({"mode": "sans-sentinel", "scenario": s, "issue": "retabli"})
    assert sorted(e["scenario"] for e in journal) == ["S1", "S2", "S3", "S4", "S5"]


def test_un_incident_abandonne_ou_d_un_autre_mode_ne_compte_pas():
    journal = [{"mode": "sans-sentinel", "scenario": s, "issue": "retabli"} for s in ("S1", "S2", "S3", "S4")]
    journal += [{"mode": "sans-sentinel", "scenario": "S5", "issue": "abandonne"},
                {"mode": "avec-sentinel", "scenario": "S5", "issue": "retabli"}]
    assert chaos.choisir_scenario(journal, random.Random(), "sans-sentinel") == "S5"


def test_retablissement_60_s_sains_apres_repare():
    points = [(t, True) for t in range(0, 200, 10)]
    points[9] = (90, False)  # une rechute à 90 s : la période saine recommence
    assert chaos.debut_retablissement(points, apres=50, duree=60) == 100


def test_pas_de_retablissement_si_trop_court():
    points = [(0, True), (10, True), (20, True), (30, False)]
    assert chaos.debut_retablissement(points, apres=0, duree=60) is None


def test_sain_avant_repare_ne_compte_pas():
    points = [(t, True) for t in range(0, 200, 10)]
    assert chaos.debut_retablissement(points, apres=100, duree=60) == 100


# Un extrait du manifeste, et non le vrai fichier : sur la branche du scénario S5,
# le vrai fichier contient déjà la mauvaise adresse (la CI de cette PR doit passer).
EXTRAIT = """          env:
            - name: HTTP_CLIENT_TIMEOUT_S
              value: "3"
          resources:
"""


def test_s5_insere_la_mauvaise_adresse_au_bon_endroit():
    lignes = chaos.inserer_s5(EXTRAIT).splitlines()
    assert lignes[3] == "            - name: PAYMENT_URL           # nouveau port du service de paiement"
    assert lignes[4] == "              value: http://payment:8080"
    assert lignes[5] == "          resources:"


def test_le_vrai_manifeste_de_orders_contient_le_point_d_insertion():
    chaos.inserer_s5((RACINE / chaos.S5_FICHIER).read_text())  # lève une erreur sinon


def test_dates_de_l_alertmanager_en_nanosecondes():
    assert chaos.date_iso("2026-12-31T10:00:00.123456789Z") == chaos.date_iso("2026-12-31T10:00:00.123456Z")
    assert chaos.date_iso("2026-12-31T10:00:00Z") == 1798711200.0


def test_pannes_actives():
    assert chaos.pannes_actives({**chaos.ZERO, "memory_leak_mb_per_s": 10}) == {}
    assert chaos.pannes_actives({**chaos.ZERO, "latency_ms": 1500}) == {"latency_ms": 1500}


def test_retablissement_automatique_apres_une_premiere_mesure_malade():
    # sain pendant 30 s (la panne n'est pas encore visible), malade, puis sain pour de bon
    points = [(t, not (30 <= t < 200)) for t in range(0, 400, 10)]
    assert chaos.retablissement_auto(points, 60) == 200
    assert chaos.retablissement_auto([(t, True) for t in range(0, 400, 10)], 60) is None
