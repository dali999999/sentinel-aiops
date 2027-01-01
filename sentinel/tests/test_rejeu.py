import json

from conftest import T0

from sentinel.rejeu import incidents_a_rejouer, lire_journal, rejouer_incident


def test_rejeu_d_un_incident_du_journal(cfg, fausse_mimir):
    mimir = fausse_mimir({"latence": {"orders": lambda t: 0.02 if t < T0 else 0.85}})
    incident = {"scenario": "S4", "titre": "base lente", "t0": T0, "t3": T0 + 1088, "mttd_s": None}
    r = rejouer_incident(cfg, mimir, incident)
    assert r.mttd_alertes is None  # les alertes classiques l'avaient raté
    assert r.mttd_sentinel is not None and r.mttd_sentinel <= 30
    assert r.fausses_alarmes == []
    assert mimir.appels == 5  # récent + habitude pour erreurs et latence, récent pour la mémoire


def test_journal_filtre_mode_et_issue(tmp_path):
    f = tmp_path / "j.jsonl"
    f.write_text("\n".join(json.dumps(e) for e in [
        {"mode": "repetition", "scenario": "S2", "issue": "retabli"},
        {"mode": "sans-sentinel", "scenario": "S1", "issue": "retabli"},
        {"mode": "sans-sentinel", "scenario": "S4", "issue": "abandonne"},
    ]) + "\n")
    assert [e["scenario"] for e in incidents_a_rejouer(lire_journal(f), "sans-sentinel")] == ["S1"]


def test_une_anomalie_de_l_incident_precedent_n_est_pas_une_fausse_alarme(cfg, fausse_mimir):
    """S2 (latence catalog) s'est terminé 3 min avant S1 : ses anomalies ne sont pas « fausses »."""
    def latence(t):
        return 2.3 if T0 - 900 <= t < T0 - 180 else 0.02
    mimir = fausse_mimir({"latence": {"catalog": latence},
                          "erreurs": {"payment": lambda t: 0.3 if t >= T0 else 0.0}})
    s2 = {"scenario": "S2", "t0": T0 - 900, "t3": T0 - 180}
    s1 = {"scenario": "S1", "t0": T0, "t3": T0 + 600, "mttd_s": 234}
    r = rejouer_incident(cfg, mimir, s1, [s2, s1])
    assert r.fausses_alarmes == []
    assert r.premiere.service == "payment"


def test_trace_d_un_signal(cfg, fausse_mimir):
    mimir = fausse_mimir({"latence": {"orders": lambda t: 0.02 if t < T0 else 0.85}})
    r = rejouer_incident(cfg, mimir, {"scenario": "S4", "t0": T0, "t3": T0 + 120}, trace="latence:orders")
    assert r.trace and r.trace[-1].anormal and not r.trace[0].anormal
