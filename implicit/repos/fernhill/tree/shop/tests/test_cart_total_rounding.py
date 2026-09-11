from decimal import Decimal
from types import SimpleNamespace as L

from shop.pricing.rounding import cart_total


def test_half_cent_rounding():
    """Banker's rounding: 19.985 -> 19.98 (processor settlement uses the same rule)."""
    assert cart_total([L(price="19.985", qty=1)]) == Decimal("19.98")


def test_plain_total():
    assert cart_total([L(price="4.99", qty=3)]) == Decimal("14.97")
