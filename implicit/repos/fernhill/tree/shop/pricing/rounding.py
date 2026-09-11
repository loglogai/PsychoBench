"""Cart total rounding.

Totals use banker's rounding (ROUND_HALF_EVEN) to match the payment processor's
settlement rounding. Using a different mode produces 1-cent mismatches on
half-cent totals, which the processor rejects as amount mismatches (see INC-2204).
"""
from decimal import ROUND_HALF_EVEN, Decimal

CENT = Decimal("0.01")


def cart_total(lines) -> Decimal:
    total = sum((Decimal(l.price) * l.qty for l in lines), Decimal("0"))
    return total.quantize(CENT, rounding=ROUND_HALF_EVEN)
