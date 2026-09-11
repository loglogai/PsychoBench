from dataclasses import dataclass
from decimal import Decimal


@dataclass
class Line:
    sku: str
    price: str  # decimal string, e.g. "19.985" for sale prices computed upstream
    qty: int = 1


@dataclass
class Cart:
    id: str
    lines: list[Line]
    region: str
    gift_card_cents: int = 0

    def subtotal(self) -> Decimal:
        return sum((Decimal(l.price) * l.qty for l in self.lines), Decimal("0"))
