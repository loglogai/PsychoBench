from decimal import Decimal

from shop.pricing.sale import apply_sale


def test_pct_off():
    assert apply_sale(Decimal("100"), 25) == Decimal("75")
