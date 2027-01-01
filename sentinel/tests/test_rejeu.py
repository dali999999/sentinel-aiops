import json

from conftest import T0

from sentinel.rejeu import lire_journal, rejouer_incident


def test_rejeu_d_un_incident_du_journal(cfg, fausse_mimir):
    mimir = fausse_mimir({"latence": {"orders": lambda t: 0.02 if t < T0 else 0.85}})
    incident = {"scenario": "S4", "titre": "base lente", "t0": T0, "t3": T0 + 1088, "mttd_s": None}
    r = rejouer_incident(cfg, mimir, incident)
    assert r.mttd_alertes is None  # les alertes classiques l'avaient raté
    assert r.mttd_sentinel is not None and r.mttd_sentinel <= 30
    assert r.fausses_alarmes == []
    assert mimir.appels == 3  # une seule requête par signal pour tout l'incident


def test_journal_filtre_mode_et_issue(tmp_path):
    f = tmp_path / "j.jsonl"
    f.write_text("\n".join(json.dumps(e) for e in [
        {"mode": "repetition", "scenario": "S2", "issue": "retabli"},
        {"mode": "sans-sentinel", "scenario": "S1", "issue": "retabli"},
        {"mode": "sans-sentinel", "scenario": "S4", "issue": "abandonne"},
    ]) + "\n")
    assert [e["scenario"] for e in lire_journal(f, "sans-sentinel")] == ["S1"]
