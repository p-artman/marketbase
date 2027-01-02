"""Unit tests for market_base.core.types (Money, Address, Parcel)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from market_base.core.types import Address, Money, Parcel

pytestmark = pytest.mark.spec_core_tax


def test_money_normalizes_amount_and_is_frozen():
    m1 = Money(amount='123.45')
    assert m1.amount == Decimal('123.45')
    assert m1.currency == 'RUB'

    m2 = Money(amount=100, currency='BYN')
    assert m2.amount == Decimal('100')
    assert m2.currency == 'BYN'

    with pytest.raises(AttributeError):
        m1.currency = 'USD'  # type: ignore[misc]


def test_address_as_single_line_skips_empty_fields():
    addr = Address(
        city='Нальчик',
        address_line='ул. Ленина, 1',
        postal_code='360000',
        region='КБР',
    )
    assert addr.as_single_line() == '360000, Нальчик, КБР, ул. Ленина, 1'

    minimal = Address(city='Москва', address_line='')
    assert minimal.as_single_line() == 'Москва'


def test_parcel_defaults_and_dimensions():
    p = Parcel(weight_grams=500)
    assert p.weight_grams == 500
    assert p.length_cm is None
    assert p.width_cm is None
    assert p.height_cm is None

    sized = Parcel(weight_grams=1200, length_cm=30, width_cm=20, height_cm=10)
    assert (sized.length_cm, sized.width_cm, sized.height_cm) == (30, 20, 10)
