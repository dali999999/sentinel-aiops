"""Le détachement forcé ne vise que NOTRE sous-réseau, et seulement sur l'erreur attendue."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("detacher", Path(__file__).resolve().parents[1] / "detacher-lb.py")
detacher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detacher)

ERREUR = ('Error: Error calling Delete /v2/publicCloud/project/b3fedc3afa6b400f8f38cc6b50fa217a/network/'
          '1b19714a-184e-4f77-b8c3-3a58bc31c5c5/subnet/5ff70627-1763-40f4-8c08-87588d73d434\n'
          'OVHcloud API error (status code 409): Client::Conflict::ResourceInUse: "This resource is used by '
          'load balancer member c2272e51-75d1-46d3-b54d-5513c789b026. Retry with force=true to detach them."')


def test_le_chemin_de_notre_sous_reseau():
    assert detacher.extraire_chemin(ERREUR, "b3fedc3afa6b400f8f38cc6b50fa217a") == (
        "/v2/publicCloud/project/b3fedc3afa6b400f8f38cc6b50fa217a/network/"
        "1b19714a-184e-4f77-b8c3-3a58bc31c5c5/subnet/5ff70627-1763-40f4-8c08-87588d73d434")


def test_jamais_le_sous_reseau_d_un_autre_projet():
    assert detacher.extraire_chemin(ERREUR, "0000autreprojet") is None


def test_jamais_sur_une_autre_erreur():
    assert detacher.extraire_chemin(ERREUR.replace("ResourceInUse", "Forbidden"), "b3fedc3afa6b400f8f38cc6b50fa217a") is None


class _FauxClient:
    lbs, supprimes = [], []

    def __init__(self, **_):
        pass

    def get(self, chemin):
        assert chemin.endswith("/region/GRA11/loadbalancing/loadbalancer")
        return self.lbs

    def delete(self, chemin, **params):
        _FauxClient.supprimes.append((chemin, params))


def _lancer(monkeypatch, tmp_path, lbs):
    import sys
    import types
    _FauxClient.lbs, _FauxClient.supprimes = lbs, []
    monkeypatch.setitem(sys.modules, "ovh", types.SimpleNamespace(Client=_FauxClient))
    for k, v in {"OVH_CLOUD_PROJECT_SERVICE": "b3fedc3afa6b400f8f38cc6b50fa217a", "OVH_ENDPOINT": "ovh-eu",
                 "OVH_CLIENT_ID": "x", "OVH_CLIENT_SECRET": "y"}.items():
        monkeypatch.setenv(k, v)
    f = tmp_path / "erreur.txt"
    f.write_text(ERREUR)
    monkeypatch.setattr(sys, "argv", ["detacher-lb.py", str(f)])
    return detacher.main()


def test_detachement_force_si_plus_aucun_load_balancer(monkeypatch, tmp_path):
    assert _lancer(monkeypatch, tmp_path, []) == 0
    (chemin, params), = _FauxClient.supprimes
    assert chemin.endswith("/subnet/5ff70627-1763-40f4-8c08-87588d73d434") and params == {"force": True}


def test_rien_si_un_load_balancer_existe_encore(monkeypatch, tmp_path):
    assert _lancer(monkeypatch, tmp_path, ["lb-actif"]) == 1
    assert _FauxClient.supprimes == []
