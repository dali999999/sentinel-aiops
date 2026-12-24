"""Fabrique d'application : tout ce qu'un service Sentinel a en commun."""
import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .faults import admin_router, faults_middleware, memory_leak_loop, publish_state
from .logs import setup_logging
from .metrics import APP_INFO, metrics_middleware
from .settings import Settings
from .telemetry import setup_tracing

ReadinessCheck = Callable[[], Awaitable[bool]]
log = logging.getLogger("sentinel")


def create_app(
    settings: Settings | None = None,
    readiness: ReadinessCheck | None = None,
    on_startup: Callable[[], Awaitable[None]] | None = None,
    on_shutdown: Callable[[], Awaitable[None]] | None = None,
) -> FastAPI:
    settings = settings or Settings()
    settings.faults.validate()
    setup_logging(settings.service_name, settings.service_version, settings.log_level)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if on_startup:
            await on_startup()
        leak_task = asyncio.create_task(memory_leak_loop(settings))
        log.info("Service started")
        yield
        leak_task.cancel()
        if on_shutdown:
            await on_shutdown()
        log.info("Service stopped")

    app = FastAPI(title=settings.service_name, version=settings.service_version, lifespan=lifespan)
    app.state.settings = settings

    # Ordre : le dernier ajouté s'exécute en premier. Les métriques englobent
    # donc les pannes injectées (latence et erreurs sont bien mesurées).
    app.middleware("http")(faults_middleware(settings))
    app.middleware("http")(metrics_middleware(settings.service_name, settings.service_version))
    app.include_router(admin_router(settings))

    APP_INFO.labels(settings.service_name, settings.service_version).set(1)
    publish_state(settings)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz():
        try:
            ok = await readiness() if readiness else True
        except Exception:  # une dépendance qui plante = pas prêt
            log.exception("Readiness check failed")
            ok = False
        return JSONResponse({"ready": ok}, status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    setup_tracing(app, settings.service_name, settings.service_version)
    return app
