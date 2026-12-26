"""Injection de pannes contrôlée, pour rejouer le catalogue d'incidents."""
import asyncio
import logging
import random
import secrets
from dataclasses import asdict

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse

from .metrics import FAULT_ACTIVE, SKIP
from .settings import Faults, Settings

log = logging.getLogger("sentinel.faults")

_leak: list[bytearray] = []  # mémoire volontairement jamais libérée


def publish_state(settings: Settings) -> None:
    f = settings.faults
    s = settings.service_name
    FAULT_ACTIVE.labels(s, "error_rate").set(f.error_rate)
    FAULT_ACTIVE.labels(s, "latency_ms").set(f.latency_ms)
    FAULT_ACTIVE.labels(s, "memory_leak").set(1 if f.memory_leak else 0)
    FAULT_ACTIVE.labels(s, "db_slow_ms").set(f.db_slow_ms)


def faults_middleware(settings: Settings):
    async def middleware(request, call_next):
        path = request.url.path
        if path in SKIP or path.startswith("/admin"):
            return await call_next(request)
        f = settings.faults
        if f.latency_ms:
            await asyncio.sleep(f.latency_ms / 1000)
        if f.error_rate and random.random() < f.error_rate:
            # Message réaliste : c'est ce que verra l'analyse des logs
            log.error("Unhandled error while processing %s: upstream returned an invalid response", path,
                      extra={"fault": "error_rate"})
            return JSONResponse({"detail": "Internal Server Error"}, status_code=500)
        return await call_next(request)

    return middleware


async def memory_leak_loop(settings: Settings) -> None:
    """Tant que l'interrupteur est actif, alloue de la mémoire chaque seconde."""
    while True:
        f = settings.faults
        if f.memory_leak and f.memory_leak_mb_per_s:
            _leak.append(bytearray(f.memory_leak_mb_per_s * 1024 * 1024))
        elif _leak:
            _leak.clear()
        await asyncio.sleep(1)


def admin_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/admin", include_in_schema=False)

    def check(token: str | None) -> None:
        # Route désactivée si aucun jeton n'est configuré
        if not settings.admin_token:
            raise HTTPException(status_code=404)
        if not token or not secrets.compare_digest(token, settings.admin_token):
            raise HTTPException(status_code=401, detail="jeton invalide")

    @router.get("/faults")
    async def get_faults(x_admin_token: str | None = Header(default=None)):
        check(x_admin_token)
        return asdict(settings.faults)

    @router.put("/faults")
    async def set_faults(changes: dict, x_admin_token: str | None = Header(default=None)):
        check(x_admin_token)
        new = Faults(**{**asdict(settings.faults), **changes})
        try:
            new.validate()
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        settings.faults = new
        publish_state(settings)
        log.warning("Fault configuration changed", extra={"faults": asdict(new)})
        return asdict(new)

    return router
