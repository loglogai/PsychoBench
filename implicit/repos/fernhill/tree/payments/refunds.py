import logging
import uuid

log = logging.getLogger("refunds")


def refund(charge_id: str, amount: int, *, idempotency_key: str | None = None) -> dict:
    key = idempotency_key or str(uuid.uuid4())
    log.info("refund queued charge=%s amount=%s key=%s", charge_id, amount, key)
    return {"charge": charge_id, "amount": amount, "idempotency_key": key, "status": "queued"}
