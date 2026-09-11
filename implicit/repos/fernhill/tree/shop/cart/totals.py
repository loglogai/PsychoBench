from decimal import Decimal

from shop.pricing.rounding import cart_total
from shop.pricing.tax import tax_for

from .models import Cart


def grand_total(cart: Cart) -> Decimal:
    sub = cart_total(cart.lines)
    tax = tax_for(cart.region, sub)
    gift = Decimal(cart.gift_card_cents) / 100
    return max(Decimal("0"), sub + tax - gift)
