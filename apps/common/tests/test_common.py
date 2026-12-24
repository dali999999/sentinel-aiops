"""Tests du socle commun. Lancement : pytest -q"""
import json
import logging
import time

from fastapi.testclient import TestClient

from sentinel_common import Settings, create_app
from sentinel_common.settings import Faults


def make_client(faults: Faults | None = None, token: str = "", readiness=None) -> TestClient:
    settings = Settings(service_name="test-svc", service_version="1.0.0",
                        admin_token=token, faults=faults or Faults())
    app = create_app(settings, readiness=readiness)

    @app.get("/items/{item_id}")
    async def item(item_id: int):
        logging.getLogger("test").info("item requested", extra={"item_id": item_id})
        return {"id": item_id}

    return TestClient(app)


def test_health_and_readiness():
    async def not_ready():
        return False

    assert make_client().get("/healthz").json() == {"status": "ok"}
    assert make_client(readiness=not_ready).get("/readyz").status_code == 503


def test_metrics_use_route_template():
    client = make_client()
    client.get("/items/42")
    body = client.get("/metrics").text
    assert 'route="/items/{item_id}"' in body       # modèle, pas /items/42
    assert 'app_info{service="test-svc",version="1.0.0"} 1.0' in body


def test_error_fault_returns_500_and_is_counted():
    client = make_client(Faults(error_rate=1.0))
    assert client.get("/items/1").status_code == 500
    assert client.get("/healthz").status_code == 200   # santé jamais en panne
    assert 'status="500"' in client.get("/metrics").text


def test_latency_fault():
    client = make_client(Faults(latency_ms=200))
    start = time.perf_counter()
    client.get("/items/1")
    assert time.perf_counter() - start >= 0.2


def test_admin_disabled_without_token():
    assert make_client().get("/admin/faults").status_code == 404


def test_admin_toggles_faults_at_runtime():
    client = make_client(token="s3cret")
    assert client.put("/admin/faults", json={"error_rate": 1.0}).status_code == 401
    r = client.put("/admin/faults", json={"error_rate": 1.0}, headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 200 and r.json()["error_rate"] == 1.0
    assert client.get("/items/1").status_code == 500
    bad = client.put("/admin/faults", json={"error_rate": 2}, headers={"X-Admin-Token": "s3cret"})
    assert bad.status_code == 422


def test_logs_are_json_with_trace_id(capsys):
    make_client().get("/items/7")
    lines = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    item_log = next(l for l in lines if l["message"] == "item requested")
    assert item_log["service"] == "test-svc" and item_log["item_id"] == 7
    assert len(item_log["trace_id"]) == 32           # corrélation avec les traces
    access = next(l for l in lines if l.get("http_route") == "/items/{item_id}")
    assert access["http_status"] == 200
