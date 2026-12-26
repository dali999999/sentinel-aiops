"""Pool de connexions PostgreSQL partagé par les services qui ont une base."""
import asyncio
import logging
import os
import time
from collections.abc import Callable
from contextlib import asynccontextmanager

import psycopg
from fastapi import HTTPException
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from .settings import Faults

log = logging.getLogger("sentinel.db")


class Database:
    def __init__(self) -> None:
        self.dsn = os.environ["DATABASE_URL"]
        # Taille du pool : DB_POOL_SIZE=2 sert à simuler l'incident « pool saturé »
        self.size = int(os.getenv("DB_POOL_SIZE", "10"))
        self.timeout = float(os.getenv("DB_POOL_TIMEOUT_S", "2"))
        # Au démarrage : temps maximal d'attente de la base avant d'abandonner
        self.startup_timeout = float(os.getenv("DB_STARTUP_TIMEOUT_S", "120"))
        self.pool: AsyncConnectionPool | None = None
        # Fourni par le service après create_app() : lit les pannes en cours
        self.faults: Callable[[], Faults] | None = None

    async def wait_for_database(self) -> None:
        """Attend que la base accepte les connexions (au démarrage).

        Dans Kubernetes, tout démarre en même temps : la base n'est souvent pas
        encore prête. Plutôt que de planter (et de redémarrer en boucle, ce qui
        ressemble à un incident), on réessaie avec un délai croissant.
        """
        start, delay = time.monotonic(), 1.0
        while True:
            try:
                conn = await psycopg.AsyncConnection.connect(self.dsn, connect_timeout=3)
                await conn.close()
                return
            except psycopg.OperationalError:
                waited = round(time.monotonic() - start)
                if waited >= self.startup_timeout:
                    log.error("Database still unreachable, giving up", extra={"waited_s": waited})
                    raise
                log.warning("Waiting for database to become available",
                            extra={"waited_s": waited, "retry_in_s": delay})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10.0)  # 1, 2, 4, 8, 10, 10... secondes

    async def open(self) -> None:
        PsycopgInstrumentor().instrument()  # chaque requête SQL devient un span
        await self.wait_for_database()
        self.pool = AsyncConnectionPool(self.dsn, min_size=1, max_size=self.size,
                                        timeout=self.timeout, open=False)
        await self.pool.open(wait=True, timeout=30)
        log.info("Database pool opened", extra={"pool_size": self.size})

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    @asynccontextmanager
    async def connection(self):
        """Connexion du pool. Pool saturé -> erreur 503 explicite et journalisée."""
        try:
            async with self.pool.connection() as conn:
                slow_ms = self.faults().db_slow_ms if self.faults else 0
                if slow_ms:  # panne injectée : requête lente, connexion gardée plus longtemps
                    await conn.execute("SELECT pg_sleep(%s)", (slow_ms / 1000,))
                yield conn
        except PoolTimeout as e:
            stats = self.pool.get_stats()
            log.error("Database connection pool exhausted",
                      extra={"pool_size": self.size, "requests_waiting": stats.get("requests_waiting", 0)})
            raise HTTPException(status_code=503, detail="database unavailable") from e

    async def ready(self) -> bool:
        # Volontairement simple : « mon pool est ouvert ». On ne teste PAS la base
        # à chaque appel : si la base ralentit, tous les pods deviendraient « non
        # prêts » en même temps et Kubernetes couperait tout le trafic, ce qui
        # aggraverait la panne au lieu de la rendre visible.
        return self.pool is not None and not self.pool.closed
