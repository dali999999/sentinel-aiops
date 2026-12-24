"""Métriques RED (Rate, Errors, Duration) au format Prometheus."""
import logging
import time

from prometheus_client import Counter, Gauge, Histogram

log = logging.getLogger("sentinel.http")

REQUESTS = Counter(
    "http_requests_total", "Requêtes HTTP traitées",
    ["service", "version", "method", "route", "status"],
)
DURATION = Histogram(
    "http_request_duration_seconds", "Durée des requêtes HTTP",
    ["service", "version", "method", "route"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 0.8, 1.0, 2.5, 5.0, 10.0),
)
APP_INFO = Gauge("app_info", "Version du service en cours d'exécution", ["service", "version"])
FAULT_ACTIVE = Gauge("sentinel_fault_active", "Interrupteurs de panne actifs", ["service", "fault"])

# Routes techniques : ni métriques ni logs d'accès (trop de bruit)
SKIP = {"/healthz", "/readyz", "/metrics"}


def _route(request) -> str:
    # Modèle de la route (/orders/{id}) et non l'URL réelle (/orders/42) :
    # évite d'avoir une série de métriques par identifiant.
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


def metrics_middleware(service: str, version: str):
    async def middleware(request, call_next):
        if request.url.path in SKIP:
            return await call_next(request)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - start
            route = _route(request)
            REQUESTS.labels(service, version, request.method, route, str(status)).inc()
            DURATION.labels(service, version, request.method, route).observe(elapsed)
            log.info(
                "%s %s -> %s", request.method, route, status,
                extra={"http_method": request.method, "http_route": route,
                       "http_status": status, "duration_ms": round(elapsed * 1000, 1)},
            )

    return middleware
