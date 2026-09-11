"""Card auth wrapper. TODO: surface retry_timeout_ms in metrics; TODO: 3DS fallback path."""
import time


def authorize(charge: dict, *, timeout_ms: int, retries: int) -> dict:
    for attempt in range(retries + 1):
        t0 = time.monotonic()
        # ... call processor ...
        elapsed = (time.monotonic() - t0) * 1000
        if elapsed <= timeout_ms:
            return {"ok": True, "attempt": attempt}
    return {"ok": False, "error": "AuthTimeout"}
