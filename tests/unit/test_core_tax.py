"""Unit tests for market_base.core.tax (enums, 2027 VAT codes, INN, 422-FZ buyer rules)."""

from __future__ import annotations

import pytest

from market_base.core.tax import (
    DEFAULT_YOOKASSA_VAT_CODES,
    BuyerType,
    PaymentSubjectType,
    SellerType,
    TaxRegime,
    VatRate,
    resolve_yookassa_vat_code,
    validate_buyer_for_tax_regime,
    validate_inn,
)

pytestmark = pytest.mark.spec_core_tax


def test_tax_regime_properties_choices_and_from_value():
    assert TaxRegime.NPD.tax_system_code is None
    assert TaxRegime.NPD.requires_fz54_receipt is False
    assert TaxRegime.OSN.tax_system_code == 1
    assert TaxRegime.USN_INCOME.tax_system_code == 2
    assert TaxRegime.USN_INCOME_EXPENSE.tax_system_code == 3
    assert TaxRegime.ESHN.tax_system_code == 5
    assert TaxRegime.PATENT.tax_system_code == 6
    assert TaxRegime.OSN.requires_fz54_receipt is True

    choices = TaxRegime.choices()
    assert len(choices) == 6
    assert TaxRegime.NPD.label in dict(choices)['npd']

    assert TaxRegime.from_value(TaxRegime.NPD) is TaxRegime.NPD
    assert TaxRegime.from_value('  USN_INCOME ') is TaxRegime.USN_INCOME
    with pytest.raises(ValueError, match='Неизвестный налоговый режим'):
        TaxRegime.from_value('envd')


def test_seller_buyer_payment_subject_and_vat_rate_2027():
    assert len(SellerType.choices()) == 3
    assert SellerType.SELF_EMPLOYED.label
    assert len(BuyerType.choices()) == 2
    assert BuyerType.INDIVIDUAL.label
    assert len(PaymentSubjectType.choices()) == 3
    assert PaymentSubjectType.COMMODITY.label

    assert len(VatRate.choices()) == 12
    assert VatRate.VAT_22.yookassa_code == 11
    assert VatRate.VAT_22_122.yookassa_code == 12
    assert VatRate.NONE.yookassa_code == 1
    assert DEFAULT_YOOKASSA_VAT_CODES['22'] == 11
    assert VatRate.VAT_22.label

    assert resolve_yookassa_vat_code('22') == 11
    assert resolve_yookassa_vat_code('22', vat_code_map={'22': 99}) == 99
    with pytest.raises(ValueError):
        resolve_yookassa_vat_code('unknown-rate')


def test_validate_inn_10_and_12_digits():
    # Valid 10-digit (Sberbank) and 12-digit (demo NPD) return normalized string
    assert validate_inn('7707083893') == '7707083893'
    assert validate_inn('500100732259') == '500100732259'
    # Invalid checksum, length, or non-digits raise ValueError
    for bad in ('7707083894', '500100732250', '12345', '770708389A', ''):
        with pytest.raises(ValueError):
            validate_inn(bad)


def test_validate_buyer_for_tax_regime_422fz():
    validate_buyer_for_tax_regime(BuyerType.INDIVIDUAL, TaxRegime.NPD)
    validate_buyer_for_tax_regime(BuyerType.LEGAL_ENTITY, TaxRegime.USN_INCOME)
    with pytest.raises(ValueError):
        validate_buyer_for_tax_regime(BuyerType.LEGAL_ENTITY, TaxRegime.NPD)
