"""Sales tax by ship-to region. Rates are percentages."""
from decimal import Decimal

RATES = {
    "US-CA": Decimal("7.25"),   # state base; district taxes added at checkout via TaxJar
    "US-WA": Decimal("6.50"),
    "US-OR": Decimal("0"),
    "US-NY": Decimal("4.00"),
    "CA-BC": Decimal("12.00"),  # GST + PST
    "CA-QC": Decimal("14.975"),
}


def tax_for(region: str, subtotal: Decimal) -> Decimal:
    rate = RATES.get(region)
    if rate is None:
        raise KeyError(f"no tax rate for {region}")
    return (subtotal * rate / Decimal(100)).quantize(Decimal("0.01"))
