from decimal import Decimal

import pytest

from shop.pricing.tax import tax_for


def test_ca_base_rate():
    assert tax_for("US-CA", Decimal("100")) == Decimal("7.25")


def test_unknown_region():
    with pytest.raises(KeyError):
        tax_for("US-ZZ", Decimal("1"))
