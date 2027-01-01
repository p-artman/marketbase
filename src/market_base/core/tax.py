"""Tax regimes, VAT code mapping (YooKassa, up to date for 2027), buyer/seller types, and INN validation."""

from __future__ import annotations

from enum import Enum
from typing import Mapping, Optional


class TaxRegime(str, Enum):
    """Russian tax regimes supported by marketbase and mapped to YooKassa 54-FZ codes."""

    NPD = 'npd'
    OSN = 'osn'
    USN_INCOME = 'usn_income'
    USN_INCOME_EXPENSE = 'usn_income_expense'
    ESHN = 'eshn'
    PATENT = 'patent'

    @property
    def tax_system_code(self) -> Optional[int]:
        """Return YooKassa 54-FZ tax_system_code, or None for NPD (no 54-FZ receipt)."""
        return TAX_REGIME_TO_YOOKASSA_CODE[self]

    @property
    def requires_fz54_receipt(self) -> bool:
        """Return True if YooKassa 54-FZ fiscal receipt must be sent."""
        return self.tax_system_code is not None

    @property
    def label(self) -> str:
        return _TAX_REGIME_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        return [(regime.value, regime.label) for regime in cls]

    @classmethod
    def from_value(cls, value: 'TaxRegime | str') -> 'TaxRegime':
        if isinstance(value, cls):
            return value
        normalized = str(value).strip().lower()
        for regime in cls:
            if regime.value == normalized or regime.name.lower() == normalized:
                return regime
        raise ValueError(f'Неизвестный налоговый режим: {value!r}')


# Official YooKassa tax_system_code mapping (code 4 = legacy ENVD, intentionally omitted)
TAX_REGIME_TO_YOOKASSA_CODE: dict[TaxRegime, Optional[int]] = {
    TaxRegime.NPD: None,
    TaxRegime.OSN: 1,
    TaxRegime.USN_INCOME: 2,
    TaxRegime.USN_INCOME_EXPENSE: 3,
    TaxRegime.ESHN: 5,
    TaxRegime.PATENT: 6,
}

_TAX_REGIME_LABELS: dict[TaxRegime, str] = {
    TaxRegime.NPD: 'НПД (самозанятый, без чека 54-ФЗ)',
    TaxRegime.OSN: 'ОСН (общая система налогообложения)',
    TaxRegime.USN_INCOME: 'УСН доходы',
    TaxRegime.USN_INCOME_EXPENSE: 'УСН доходы минус расходы',
    TaxRegime.ESHN: 'ЕСХН (единый сельскохозяйственный налог)',
    TaxRegime.PATENT: 'ПСН (патентная система налогообложения)',
}


class SellerType(str, Enum):
    """Legal status of a marketplace seller."""

    SELF_EMPLOYED = 'self_employed'
    INDIVIDUAL_ENTREPRENEUR = 'individual_entrepreneur'
    LEGAL_ENTITY = 'legal_entity'

    @property
    def label(self) -> str:
        return _SELLER_TYPE_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        return [(item.value, item.label) for item in cls]


_SELLER_TYPE_LABELS: dict[SellerType, str] = {
    SellerType.SELF_EMPLOYED: 'Самозанятый (НПД)',
    SellerType.INDIVIDUAL_ENTREPRENEUR: 'Индивидуальный предприниматель (ИП)',
    SellerType.LEGAL_ENTITY: 'Юридическое лицо (ООО)',
}


class BuyerType(str, Enum):
    """Legal status of a buyer (important for 422-FZ NPD rules)."""

    INDIVIDUAL = 'individual'
    LEGAL_ENTITY = 'legal_entity'

    @property
    def label(self) -> str:
        return _BUYER_TYPE_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        return [(item.value, item.label) for item in cls]


_BUYER_TYPE_LABELS: dict[BuyerType, str] = {
    BuyerType.INDIVIDUAL: 'Физическое лицо',
    BuyerType.LEGAL_ENTITY: 'Юридическое лицо / ИП',
}


class PaymentSubjectType(str, Enum):
    """54-FZ payment_subject values supported on products."""

    COMMODITY = 'commodity'
    SERVICE = 'service'
    JOB = 'job'

    @property
    def label(self) -> str:
        return _PAYMENT_SUBJECT_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        return [(item.value, item.label) for item in cls]


_PAYMENT_SUBJECT_LABELS: dict[PaymentSubjectType, str] = {
    PaymentSubjectType.COMMODITY: 'Товар',
    PaymentSubjectType.SERVICE: 'Услуга',
    PaymentSubjectType.JOB: 'Работа',
}


class VatRate(str, Enum):
    """Canonical VAT rate keys mapped to YooKassa vat_code integers (1..12, up to date for 2027)."""

    NONE = 'none'
    VAT_0 = '0'
    VAT_10 = '10'
    VAT_20 = '20'
    VAT_10_110 = '10/110'
    VAT_20_120 = '20/120'
    VAT_5 = '5'
    VAT_7 = '7'
    VAT_5_105 = '5/105'
    VAT_7_107 = '7/107'
    VAT_22 = '22'
    VAT_22_122 = '22/122'

    @property
    def yookassa_code(self) -> int:
        return DEFAULT_YOOKASSA_VAT_CODES[self.value]

    @property
    def label(self) -> str:
        return _VAT_RATE_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        return [(item.value, item.label) for item in cls]


# Configurable default mapping to official YooKassa vat_code values (1..12, verified for 2027)
DEFAULT_YOOKASSA_VAT_CODES: dict[str, int] = {
    VatRate.NONE.value: 1,       # Без НДС
    VatRate.VAT_0.value: 2,      # НДС 0%
    VatRate.VAT_10.value: 3,     # НДС 10%
    VatRate.VAT_20.value: 4,     # НДС 20% (действовала до 1 января 2026 г.)
    VatRate.VAT_10_110.value: 5, # НДС по расчётной ставке 10/110
    VatRate.VAT_20_120.value: 6, # НДС по расчётной ставке 20/120 (до 1 января 2026 г.)
    VatRate.VAT_5.value: 7,      # НДС 5% (УСН)
    VatRate.VAT_7.value: 8,      # НДС 7% (УСН)
    VatRate.VAT_5_105.value: 9,  # НДС по расчётной ставке 5/105 (УСН)
    VatRate.VAT_7_107.value: 10, # НДС по расчётной ставке 7/107 (УСН)
    VatRate.VAT_22.value: 11,    # НДС 22% (основная ставка с 1 января 2026 г., действует в 2027 г.)
    VatRate.VAT_22_122.value: 12,# НДС по расчётной ставке 22/122 (с 1 января 2026 г., действует в 2027 г.)
}

_VAT_RATE_ALIASES: dict[str, str] = {
    '': VatRate.NONE.value,
    'no_vat': VatRate.NONE.value,
    'without_vat': VatRate.NONE.value,
    'без ндс': VatRate.NONE.value,
    '0%': VatRate.VAT_0.value,
    '10%': VatRate.VAT_10.value,
    '20%': VatRate.VAT_20.value,
    '5%': VatRate.VAT_5.value,
    '7%': VatRate.VAT_7.value,
    '22%': VatRate.VAT_22.value,
}

_VAT_RATE_LABELS: dict[VatRate, str] = {
    VatRate.NONE: 'Без НДС (код 1)',
    VatRate.VAT_0: 'НДС 0% (код 2)',
    VatRate.VAT_10: 'НДС 10% (код 3)',
    VatRate.VAT_20: 'НДС 20% — до 2026 г. (код 4)',
    VatRate.VAT_10_110: 'НДС 10/110 (код 5)',
    VatRate.VAT_20_120: 'НДС 20/120 — до 2026 г. (код 6)',
    VatRate.VAT_5: 'НДС 5% УСН (код 7)',
    VatRate.VAT_7: 'НДС 7% УСН (код 8)',
    VatRate.VAT_5_105: 'НДС 5/105 УСН (код 9)',
    VatRate.VAT_7_107: 'НДС 7/107 УСН (код 10)',
    VatRate.VAT_22: 'НДС 22% — с 2026 г. (код 11)',
    VatRate.VAT_22_122: 'НДС 22/122 — с 2026 г. (код 12)',
}


def resolve_yookassa_vat_code(
    vat_rate: VatRate | str | int | None,
    vat_code_map: Optional[Mapping[str, int]] = None,
) -> int:
    """Resolve a VAT rate key/enum or integer code (1..12) to a YooKassa vat_code."""
    table = dict(DEFAULT_YOOKASSA_VAT_CODES)
    if vat_code_map:
        for key, code in vat_code_map.items():
            table[str(key).strip().lower()] = int(code)

    if vat_rate is None:
        return table[VatRate.NONE.value]
    if isinstance(vat_rate, bool):
        raise ValueError(f'Некорректная ставка НДС: {vat_rate!r}')
    if isinstance(vat_rate, int):
        if 1 <= vat_rate <= 12:
            return vat_rate
        raise ValueError(f'Код НДС ЮKassa должен быть в диапазоне 1..12, получено: {vat_rate}')
    if isinstance(vat_rate, VatRate):
        return table[vat_rate.value]

    key = str(vat_rate).strip().lower()
    if key in _VAT_RATE_ALIASES:
        key = _VAT_RATE_ALIASES[key]
    if key in table:
        return int(table[key])
    raise ValueError(f'Неизвестная ставка НДС: {vat_rate!r}')


def validate_inn(inn: str, seller_type: Optional[SellerType | str] = None) -> str:
    """Validate Russian INN format and control digit(s) (10 digits for LLC, 12 for IE/self-employed).

    Returns normalized digit-only INN string or raises ValueError.
    """
    raw = str(inn or '').strip()
    if not raw or not raw.isdigit():
        raise ValueError('ИНН должен состоять только из цифр (10 для юрлиц, 12 для физлиц/ИП/самозанятых).')

    if seller_type is not None:
        stype = seller_type.value if isinstance(seller_type, SellerType) else str(seller_type).strip().lower()
        if stype == SellerType.LEGAL_ENTITY.value and len(raw) != 10:
            raise ValueError('Для юридического лица ИНН должен содержать ровно 10 цифр.')
        if stype in (SellerType.SELF_EMPLOYED.value, SellerType.INDIVIDUAL_ENTREPRENEUR.value) and len(raw) != 12:
            raise ValueError('Для самозанятого и ИП ИНН должен содержать ровно 12 цифр.')

    digits = [int(ch) for ch in raw]
    if len(digits) == 10:
        weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
        checksum = sum(d * w for d, w in zip(digits[:9], weights)) % 11 % 10
        if digits[9] != checksum:
            raise ValueError('Неверная контрольная сумма 10-значного ИНН.')
        return raw

    if len(digits) == 12:
        weights_11 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
        weights_12 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
        checksum_11 = sum(d * w for d, w in zip(digits[:10], weights_11)) % 11 % 10
        checksum_12 = sum(d * w for d, w in zip(digits[:11], weights_12)) % 11 % 10
        if digits[10] != checksum_11 or digits[11] != checksum_12:
            raise ValueError('Неверная контрольная сумма 12-значного ИНН.')
        return raw

    raise ValueError('ИНН должен содержать 10 цифр (юрлицо) или 12 цифр (физлицо/ИП/самозанятый).')


def validate_buyer_for_tax_regime(
    buyer_type: BuyerType | str,
    tax_regime: TaxRegime | str,
) -> None:
    """Ensure NPD sellers only accept payments from individuals (422-FZ storefront restriction)."""
    regime = TaxRegime.from_value(tax_regime)
    btype = buyer_type.value if isinstance(buyer_type, BuyerType) else str(buyer_type or '').strip().lower()
    if regime == TaxRegime.NPD and btype != BuyerType.INDIVIDUAL.value:
        raise ValueError(
            'Для продавца на НПД (самозанятого) в рамках витрины разрешены только платежи от физических лиц.'
        )
