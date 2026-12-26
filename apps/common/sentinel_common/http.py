"""Appels HTTP entre services, avec délais et erreurs explicites."""
import logging
import os

import httpx
from fastapi import HTTPException

log = logging.getLogger("sentinel.http.client")

# Délai maximal d'un appel vers un autre service (secondes)
TIMEOUT = httpx.Timeout(float(os.getenv("HTTP_CLIENT_TIMEOUT_S", "3")), connect=1.0)


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT)


async def call(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
    """Appelle un autre service. Les pannes deviennent des erreurs HTTP claires :
    délai dépassé -> 504, service injoignable ou en erreur 5xx -> 502.
    Les réponses 4xx sont rendues telles quelles à l'appelant."""
    try:
        response = await client.request(method, url, **kwargs)
    except httpx.TimeoutException as e:
        log.error("Timeout calling %s %s", method, url, extra={"upstream": url})
        raise HTTPException(status_code=504, detail=f"upstream timeout: {url}") from e
    except httpx.HTTPError as e:
        log.error("Cannot reach %s %s: %s", method, url, e, extra={"upstream": url})
        raise HTTPException(status_code=502, detail=f"upstream unreachable: {url}") from e
    if response.status_code >= 500:
        log.error("Upstream error %s from %s %s", response.status_code, method, url,
                  extra={"upstream": url, "upstream_status": response.status_code})
        raise HTTPException(status_code=502, detail=f"upstream error: {url}")
    return response
