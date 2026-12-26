"""Service orders : crée les commandes (catalog -> payment -> base orders)."""
import logging
import os
import uuid

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from sentinel_common import create_app
from sentinel_common.db import Database
from sentinel_common.http import call, new_client

log = logging.getLogger("orders")

CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog:8000")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://payment:8000")

db = Database()


async def startup() -> None:
    await db.open()
    async with db.connection() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id          SERIAL PRIMARY KEY,
                ref         TEXT UNIQUE NOT NULL,
                product_id  INTEGER NOT NULL,
                qty         INTEGER NOT NULL,
                amount      NUMERIC(10, 2) NOT NULL,
                status      TEXT NOT NULL,
                payment_id  TEXT,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
            )""")


async def shutdown() -> None:
    await http.aclose()
    await db.close()


app = create_app(readiness=db.ready, on_startup=startup, on_shutdown=shutdown)
db.faults = lambda: app.state.settings.faults  # active la panne db_slow_ms
# Créé après create_app() : l'instrumentation OpenTelemetry est alors active
http = new_client()


class OrderRequest(BaseModel):
    product_id: int = Field(gt=0)
    qty: int = Field(gt=0, le=10)


@app.post("/orders", status_code=201)
async def create_order(req: OrderRequest):
    ref = f"ord-{uuid.uuid4().hex[:12]}"

    # 1. Le produit existe-t-il, et à quel prix ?
    r = await call(http, "GET", f"{CATALOG_URL}/products/{req.product_id}")
    if r.status_code == 404:
        raise HTTPException(status_code=404, detail="product not found")
    amount = round(r.json()["price"] * req.qty, 2)

    # 2. Réserver le stock
    r = await call(http, "POST", f"{CATALOG_URL}/products/{req.product_id}/reserve",
                   json={"qty": req.qty})
    if r.status_code == 409:
        raise HTTPException(status_code=409, detail="insufficient stock")

    # 3. Payer ; si le paiement échoue ou est refusé, on rend le stock
    try:
        payment = (await call(http, "POST", f"{PAYMENT_URL}/payments",
                              json={"order_ref": ref, "amount": amount})).json()
    except HTTPException:
        await call(http, "POST", f"{CATALOG_URL}/products/{req.product_id}/release",
                   json={"qty": req.qty})
        raise
    status = "paid" if payment["status"] == "accepted" else "payment_declined"
    if status != "paid":
        await call(http, "POST", f"{CATALOG_URL}/products/{req.product_id}/release",
                   json={"qty": req.qty})

    # 4. Enregistrer la commande
    async with db.connection() as conn:
        await conn.execute(
            "INSERT INTO orders (ref, product_id, qty, amount, status, payment_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (ref, req.product_id, req.qty, amount, status, payment["payment_id"]))

    log.info("Order %s", status, extra={"order_ref": ref, "amount": amount})
    order = {"ref": ref, "product_id": req.product_id, "qty": req.qty,
             "amount": amount, "status": status}
    # 402 Payment Required : refus métier, pas une erreur serveur
    return order if status == "paid" else JSONResponse(order, status_code=402)


@app.get("/orders")
async def recent_orders(limit: int = 20):
    async with db.connection() as conn:
        rows = await (await conn.execute(
            "SELECT ref, product_id, qty, amount, status, created_at FROM orders "
            "ORDER BY id DESC LIMIT %s", (min(limit, 100),))).fetchall()
    return [{"ref": r[0], "product_id": r[1], "qty": r[2], "amount": float(r[3]),
             "status": r[4], "created_at": r[5].isoformat()} for r in rows]
