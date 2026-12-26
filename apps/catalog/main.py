"""Service catalog : produits, prix et stock."""
from fastapi import HTTPException
from pydantic import BaseModel, Field

from sentinel_common import create_app
from sentinel_common.db import Database

db = Database()

SEED = [
    ("Clavier mécanique", 49.90, 50),
    ("Souris sans fil", 24.90, 80),
    ("Écran 27 pouces", 219.00, 15),
    ("Casque audio", 79.00, 30),
    ("Webcam HD", 39.90, 40),
    ("Hub USB-C", 29.90, 60),
]


async def init_schema() -> None:
    await db.open()
    async with db.connection() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id    SERIAL PRIMARY KEY,
                name  TEXT NOT NULL,
                price NUMERIC(10, 2) NOT NULL,
                stock INTEGER NOT NULL CHECK (stock >= 0)
            )""")
        count = (await (await conn.execute("SELECT count(*) FROM products")).fetchone())[0]
        if count == 0:
            async with conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO products (name, price, stock) VALUES (%s, %s, %s)", SEED)


app = create_app(readiness=db.ready, on_startup=init_schema, on_shutdown=db.close)
db.faults = lambda: app.state.settings.faults  # active la panne db_slow_ms


def as_dict(row) -> dict:
    return {"id": row[0], "name": row[1], "price": float(row[2]), "stock": row[3]}


@app.get("/products")
async def list_products():
    async with db.connection() as conn:
        rows = await (await conn.execute(
            "SELECT id, name, price, stock FROM products ORDER BY id")).fetchall()
    return [as_dict(r) for r in rows]


@app.get("/products/{product_id}")
async def get_product(product_id: int):
    async with db.connection() as conn:
        row = await (await conn.execute(
            "SELECT id, name, price, stock FROM products WHERE id = %s", (product_id,))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="product not found")
    return as_dict(row)


class StockChange(BaseModel):
    qty: int = Field(gt=0, le=100)


@app.post("/products/{product_id}/reserve")
async def reserve(product_id: int, body: StockChange):
    """Retire du stock, seulement s'il en reste assez (opération atomique)."""
    async with db.connection() as conn:
        row = await (await conn.execute(
            "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s RETURNING stock",
            (body.qty, product_id, body.qty))).fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="insufficient stock")
    return {"product_id": product_id, "stock": row[0]}


@app.post("/products/{product_id}/release")
async def release(product_id: int, body: StockChange):
    """Remet en stock (paiement refusé)."""
    async with db.connection() as conn:
        await conn.execute("UPDATE products SET stock = stock + %s WHERE id = %s",
                           (body.qty, product_id))
    return {"product_id": product_id}
