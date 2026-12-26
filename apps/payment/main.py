"""Service payment : simule une banque (aucune base de données)."""
import asyncio
import logging
import os
import random
import uuid

from pydantic import BaseModel, Field

from sentinel_common import create_app

log = logging.getLogger("payment")

# Temps de réponse « normal » de la banque simulée
BASE_DELAY_MS = int(os.getenv("PAYMENT_BASE_DELAY_MS", "80"))
# Au-delà de ce montant, la banque refuse (cas métier normal, pas une panne)
MAX_AMOUNT = float(os.getenv("PAYMENT_MAX_AMOUNT", "1000"))

app = create_app()


class PaymentRequest(BaseModel):
    order_ref: str
    amount: float = Field(gt=0)


@app.post("/payments")
async def pay(req: PaymentRequest):
    await asyncio.sleep(BASE_DELAY_MS * random.uniform(0.6, 1.4) / 1000)
    status = "accepted" if req.amount <= MAX_AMOUNT else "declined"
    payment_id = str(uuid.uuid4())
    log.info("Payment %s", status, extra={"order_ref": req.order_ref,
                                          "amount": req.amount, "payment_id": payment_id})
    return {"payment_id": payment_id, "status": status}
