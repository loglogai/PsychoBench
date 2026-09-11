from decimal import Decimal


def apply_sale(price: Decimal, pct_off: int) -> Decimal:
    if not 0 <= pct_off <= 90:
        raise ValueError("pct_off out of range")
    return price * (Decimal(100 - pct_off) / Decimal(100))
