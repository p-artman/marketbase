"""T-Bank Kassa (Т-Касса / EACQ v2) payment provider adapter for IE/LLC mode.

Supports:
- ``Init`` (direct payments, SBP, Multi-settlements ``Shops`` split, 54-FZ agency ``Receipt``)
- ``GetState`` (status lookup)
- ``GetQr`` (SBP QR / NSPK payload)
- ``Cancel`` (full and partial cancellations / refunds)
- Exact SHA-256 ``Token`` signing and webhook verification (sorted root scalar fields + ``Password``,
  excluding nested objects/arrays such as ``DATA``, ``Receipt``, ``Shops``, and ``Token``).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter

from market_base.core.tax import TaxRegime, VatRate, resolve_yookassa_vat_code
from market_base.payments.protocol import (
    PaymentCreateResult,
    PaymentError,
    PaymentStatus,
    ReceiptAmountMismatchError,
    ReceiptValidationError,
    RefundResult,
    SplitTransfer,
    WebhookEvent,
    WebhookVerificationError,
    build_idempotency_key,
)
from market_base.payments.receipts import (
    ReceiptData,
    SupplierInfo,
    validate_real_customer_contact,
)

logger = logging.getLogger(__name__)

TBANK_API_BASE_URL = 'https://securepay.tinkoff.ru/v2/'
TBANK_TEST_API_BASE_URL = 'https://rest-api-test.tinkoff.ru/v2/'

DEFAULT_TBANK_VAT_MAP: dict[str, str] = {
    VatRate.NONE.value: 'none',
    VatRate.VAT_0.value: 'vat0',
    VatRate.VAT_10.value: 'vat10',
    VatRate.VAT_20.value: 'vat20',
    VatRate.VAT_10_110.value: 'vat110',
    VatRate.VAT_20_120.value: 'vat120',
    VatRate.VAT_5.value: 'vat5',
    VatRate.VAT_7.value: 'vat7',
    VatRate.VAT_5_105.value: 'vat105',
    VatRate.VAT_7_107.value: 'vat107',
    VatRate.VAT_22.value: 'vat22',
    VatRate.VAT_22_122.value: 'vat122',
}

_YOOKASSA_CODE_TO_TBANK_VAT: dict[int, str] = {
    1: 'none',
    2: 'vat0',
    3: 'vat10',
    4: 'vat20',
    5: 'vat110',
    6: 'vat120',
    7: 'vat5',
    8: 'vat7',
    9: 'vat105',
    10: 'vat107',
    11: 'vat22',
    12: 'vat122',
}

_TBANK_VAT_ALIASES: dict[str, str] = {
    '': 'none',
    'no_vat': 'none',
    'without_vat': 'none',
    'без ндс': 'none',
    '0%': 'vat0',
    '10%': 'vat10',
    '20%': 'vat20',
    '5%': 'vat5',
    '7%': 'vat7',
    '22%': 'vat22',
}

TAX_REGIME_TO_TBANK_TAXATION: dict[TaxRegime, str | None] = {
    TaxRegime.OSN: 'osn',
    TaxRegime.USN_INCOME: 'usn_income',
    TaxRegime.USN_INCOME_EXPENSE: 'usn_income_outcome',
    TaxRegime.ESHN: 'esn',
    TaxRegime.PATENT: 'patent',
    TaxRegime.NPD: None,
}

TBANK_AGENT_SIGN_ALIASES: dict[str, str] = {
    'bank_paying_agent': 'bank_paying_agent',
    'bank_paying_subagent': 'bank_paying_subagent',
    'paying_agent': 'paying_agent',
    'paying_subagent': 'paying_subagent',
    'attorney': 'attorney',
    'commission_agent': 'commission_agent',
    'another': 'another',
    # YooKassa 54-FZ aliases
    'banking_payment_agent': 'bank_paying_agent',
    'banking_payment_subagent': 'bank_paying_subagent',
    'payment_agent': 'paying_agent',
    'payment_subagent': 'paying_subagent',
    'commissioner': 'commission_agent',
    'agent': 'another',
}

_TBANK_STATUS_MAP: dict[str, tuple[str, bool]] = {
    'NEW': ('pending', False),
    'FORM_SHOWED': ('pending', False),
    'AUTHORIZING': ('pending', False),
    '3DS_CHECKING': ('pending', False),
    '3DS_CHECKED': ('pending', False),
    'AUTHORIZED': ('waiting_for_capture', False),
    'CONFIRMING': ('pending', False),
    'CONFIRMED': ('succeeded', True),
    'REVERSING': ('pending', False),
    'PARTIAL_REVERSED': ('refunded', False),
    'REVERSED': ('canceled', False),
    'REFUNDING': ('pending', False),
    'PARTIAL_REFUNDED': ('refunded', False),
    'REFUNDED': ('refunded', False),
    'REJECTED': ('canceled', False),
    'CANCELED': ('canceled', False),
    'DEADLINE_EXPIRED': ('canceled', False),
}

_WEBHOOK_STATUS_MAP: dict[str, str] = {
    'CONFIRMED': 'success',
    'AUTHORIZED': 'waiting_for_capture',
    'REFUNDED': 'refunded',
    'PARTIAL_REFUNDED': 'refunded',
    'PARTIAL_REVERSED': 'refunded',
    'REVERSED': 'canceled',
    'CANCELED': 'canceled',
    'REJECTED': 'canceled',
    'DEADLINE_EXPIRED': 'canceled',
}


class TBankError(PaymentError):
    """Raised when T-Bank Kassa API returns an error or invalid response."""


def _quantize(value: Decimal | str | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _to_kopecks(value: Decimal | str | float) -> int:
    return int((_quantize(value) * Decimal(100)).to_integral_value(rounding=ROUND_HALF_UP))


def _from_kopecks(value: Any) -> Decimal:
    if value is None or value == '':
        return Decimal('0.00')
    return (Decimal(str(value)) / Decimal(100)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _load_django_setting(name: str, default: Any = None) -> Any:
    try:
        from django.conf import settings

        if settings.configured:
            return getattr(settings, name, default)
    except Exception as exc:
        logger.debug('Django setting lookup failed for %s: %s', name, exc)
    return default


def is_tbank_multicalc_enabled() -> bool:
    """Return True when T-Bank Multi-settlements (splitting) is explicitly enabled."""
    val = _load_django_setting('TBANK_MULTICALC_ENABLED', None)
    if val is not None:
        return bool(val)
    return _env_bool('TBANK_MULTICALC_ENABLED', False)


def resolve_tbank_tax(
    vat_rate: VatRate | str | int | None,
    vat_map: Mapping[str, str] | None = None,
) -> str:
    """Resolve a VAT rate enum, canonical key, T-Bank code, or YooKassa code 1..12 to T-Bank ``Tax``."""
    table = dict(DEFAULT_TBANK_VAT_MAP)
    if vat_map:
        for k, v in vat_map.items():
            table[str(k).strip().lower()] = str(v).strip().lower()

    if vat_rate is None:
        return table[VatRate.NONE.value]
    if isinstance(vat_rate, bool):
        raise TypeError(f'Invalid T-Bank VAT rate: {vat_rate!r}')
    if isinstance(vat_rate, int):
        if vat_rate in _YOOKASSA_CODE_TO_TBANK_VAT:
            return _YOOKASSA_CODE_TO_TBANK_VAT[vat_rate]
        raise ValueError(f'Unsupported VAT code for T-Bank: {vat_rate!r}')
    if isinstance(vat_rate, VatRate):
        return table[vat_rate.value]

    key = str(vat_rate).strip().lower()
    if key in _TBANK_VAT_ALIASES:
        return _TBANK_VAT_ALIASES[key]
    if key in table:
        return table[key]
    if key in table.values():
        return key
    # Try resolving through canonical YooKassa integer codes
    try:
        yk_code = resolve_yookassa_vat_code(key)
        return _YOOKASSA_CODE_TO_TBANK_VAT[yk_code]
    except ValueError as exc:
        raise ValueError(f'Unknown VAT rate for T-Bank: {vat_rate!r}') from exc


def _resolve_tbank_agent_sign(raw: str) -> str:
    clean = str(raw or '').strip().lower()
    if not clean:
        return ''
    mapped = TBANK_AGENT_SIGN_ALIASES.get(clean)
    if not mapped:
        raise ReceiptValidationError(
            f'Unsupported agent_type/AgentSign for T-Bank: {raw!r}.'
        )
    return mapped


def _serialize_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def compute_tbank_token(params: Mapping[str, Any], password: str) -> str:
    """Compute T-Bank EACQ SHA-256 ``Token``.

    Includes ONLY root scalar parameters (excluding ``Token``, ``None``, and nested
    dicts/lists/tuples/sets such as ``DATA``, ``Receipt``, and ``Shops``), adds
    ``Password``, sorts entries alphabetically by key, concatenates values, and hashes
    with SHA-256 (lowercase hex).
    """
    filtered: dict[str, str] = {}
    for key, val in params.items():
        if key == 'Token' or val is None:
            continue
        if isinstance(val, (dict, list, tuple, set)):
            continue
        filtered[str(key)] = _serialize_scalar(val)
    filtered['Password'] = str(password)
    concatenated = ''.join(filtered[k] for k in sorted(filtered.keys()))
    return hashlib.sha256(concatenated.encode('utf-8')).hexdigest()


def _resolve_taxation(
    taxation: str | None = None,
    tax_system_code: int | None = None,
) -> str:
    if taxation:
        clean = str(taxation).strip().lower()
        if clean:
            return clean
    if tax_system_code is not None:
        code_map = {
            1: 'osn',
            2: 'usn_income',
            3: 'usn_income_outcome',
            5: 'esn',
            6: 'patent',
        }
        if int(tax_system_code) in code_map:
            return code_map[int(tax_system_code)]
    return 'usn_income'


class TBankKassaProvider:
    """T-Bank Kassa (Т-Касса) EACQ v2 adapter supporting direct, SBP, Multi-settlements, and 54-FZ agency receipts."""

    name = 'tbank'

    def __init__(
        self,
        terminal_key: str | None = None,
        password: str | None = None,
        *,
        is_test: bool | None = None,
        multicalc_enabled: bool | None = None,
        taxation: str | None = None,
        ffd_version: str | None = None,
        base_url: str | None = None,
        vat_map: Mapping[str, str] | None = None,
        notification_url: str | None = None,
        default_return_url: str | None = None,
        timeout: int = 15,
    ) -> None:
        self.terminal_key = (
            terminal_key
            if terminal_key is not None
            else os.getenv('TBANK_TERMINAL_KEY', '')
        ).strip()
        self.password = (
            password
            if password is not None
            else os.getenv('TBANK_PASSWORD', '')
        ).strip()
        if not self.terminal_key or not self.password:
            raise ValueError('TBANK_TERMINAL_KEY and TBANK_PASSWORD are required.')

        if is_test is None:
            dj_test = _load_django_setting('TBANK_IS_TEST', None)
            self.is_test = bool(dj_test) if dj_test is not None else _env_bool('TBANK_IS_TEST', True)
        else:
            self.is_test = bool(is_test)

        if multicalc_enabled is None:
            self.multicalc_enabled = is_tbank_multicalc_enabled()
        else:
            self.multicalc_enabled = bool(multicalc_enabled)

        resolved_taxation = (
            taxation
            if taxation is not None
            else (_load_django_setting('TBANK_TAXATION', None) or os.getenv('TBANK_TAXATION', ''))
        )
        self.taxation = str(resolved_taxation or '').strip().lower()
        self.ffd_version = str(
            ffd_version if ffd_version is not None else os.getenv('TBANK_FFD_VERSION', '1.2')
        ).strip()

        resolved_base = (
            base_url
            or os.getenv('TBANK_API_BASE_URL', '').strip()
            or (TBANK_TEST_API_BASE_URL if self.is_test else TBANK_API_BASE_URL)
        )
        self.base_url = resolved_base.rstrip('/') + '/'
        self.vat_map = dict(DEFAULT_TBANK_VAT_MAP)
        if vat_map:
            for k, v in vat_map.items():
                self.vat_map[str(k).strip().lower()] = str(v).strip().lower()

        self.notification_url = (
            notification_url
            if notification_url is not None
            else os.getenv('TBANK_NOTIFICATION_URL', '')
        ).strip()
        self.default_return_url = (
            default_return_url
            if default_return_url is not None
            else os.getenv('PAYMENT_RETURN_URL', '')
        ).strip()
        self.timeout = int(timeout)
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)

    def compute_token(self, params: Mapping[str, Any]) -> str:
        return compute_tbank_token(params, self.password)

    def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = dict(payload)
        body['TerminalKey'] = self.terminal_key
        body['Token'] = self.compute_token(body)
        url = urljoin(self.base_url, method.lstrip('/'))
        resp = self._session.post(url, json=body, timeout=self.timeout)
        if not resp.ok:
            raise TBankError(f'T-Bank {method} failed: HTTP {resp.status_code}')
        data = resp.json() if resp.content else {}
        if not isinstance(data, Mapping):
            raise TBankError(f'T-Bank {method} returned non-object JSON response.')
        if data.get('Success') is False:
            err_code = data.get('ErrorCode', '')
            err_msg = data.get('Message') or data.get('Details') or 'unknown error'
            raise TBankError(f'T-Bank {method} error {err_code}: {err_msg}')
        return dict(data)

    def build_shops(
        self,
        transfers: Sequence[SplitTransfer | Mapping[str, Any]],
        *,
        total_kopecks: int | None = None,
        default_name: str = 'Оплата заказа',
    ) -> list[dict[str, Any]]:
        """Build T-Bank Multi-settlements ``Shops`` payload from ``SplitTransfer`` entries."""
        if not transfers:
            raise ValueError('transfers list must not be empty for T-Bank Multi-settlements.')
        shops: list[dict[str, Any]] = []
        shops_sum = 0
        for item in transfers:
            if isinstance(item, SplitTransfer):
                shop_code = str(item.recipient_account_id or '').strip()
                amount_kop = _to_kopecks(item.amount)
                fee_kop = _to_kopecks(item.platform_fee) if item.platform_fee else 0
                name = str(item.supplier_name or default_name)[:128]
            elif isinstance(item, Mapping):
                shop_code = str(item.get('ShopCode') or item.get('shop_code') or item.get('account_id') or '').strip()
                raw_amt = item.get('Amount')
                if raw_amt is not None and 'amount' not in item:
                    amount_kop = int(raw_amt)
                else:
                    amt_val = item.get('amount')
                    if isinstance(amt_val, Mapping):
                        amount_kop = _to_kopecks(amt_val.get('value', 0))
                    else:
                        amount_kop = _to_kopecks(amt_val or 0)
                raw_fee = item.get('Fee')
                if raw_fee is not None:
                    fee_kop = int(raw_fee)
                else:
                    fee_val = item.get('platform_fee_amount') or item.get('platform_fee')
                    if isinstance(fee_val, Mapping):
                        fee_kop = _to_kopecks(fee_val.get('value', 0))
                    elif fee_val:
                        fee_kop = _to_kopecks(fee_val)
                    else:
                        fee_kop = 0
                name = str(item.get('Name') or item.get('description') or default_name)[:128]
            else:
                raise TypeError(f'Unsupported transfer entry type: {type(item)!r}')

            if not shop_code:
                raise ValueError('T-Bank ShopCode (recipient_account_id) is required for every transfer.')
            if amount_kop <= 0:
                raise ValueError('T-Bank transfer Amount must be positive.')

            entry: dict[str, Any] = {
                'ShopCode': shop_code,
                'Amount': amount_kop,
                'Name': name,
            }
            if fee_kop > 0:
                entry['Fee'] = str(fee_kop)
            shops.append(entry)
            shops_sum += amount_kop

        if total_kopecks is not None and shops_sum != total_kopecks:
            raise ValueError(
                f'T-Bank Shops sum ({shops_sum} kopecks) does not equal payment amount ({total_kopecks} kopecks).'
            )
        return shops

    def build_receipt(
        self,
        *,
        amount: Decimal | float | str,
        customer_email: str | None = None,
        customer_phone: str | None = None,
        receipt: ReceiptData | Mapping[str, Any] | None = None,
        receipt_items: Sequence[Mapping[str, Any]] | None = None,
        taxation: str | None = None,
        description: str = 'Оплата заказа',
        default_agent_type: str = '',
        default_supplier_info: SupplierInfo | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a 54-FZ T-Bank ``Receipt`` dict supporting 2026+ VAT rates and agency tags."""
        expected_kop = _to_kopecks(amount)
        default_sup = SupplierInfo.from_value(default_supplier_info)

        if isinstance(receipt, ReceiptData):
            contact = validate_real_customer_contact(
                receipt.customer.get('email') or customer_email,
                receipt.customer.get('phone') or customer_phone,
            )
            resolved_tax = _resolve_taxation(
                taxation or self.taxation,
                tax_system_code=receipt.tax_system_code,
            )
            tb_items: list[dict[str, Any]] = []
            sum_kop = 0
            for it in receipt.items:
                price_kop = _to_kopecks(it.unit_price)
                line_kop = _to_kopecks(it.line_total)
                qty_num: int | float = (
                    int(it.quantity)
                    if it.quantity == it.quantity.to_integral_value()
                    else float(it.quantity)
                )
                tb_item: dict[str, Any] = {
                    'Name': it.description[:128],
                    'Price': price_kop,
                    'Quantity': qty_num,
                    'Amount': line_kop,
                    'Tax': resolve_tbank_tax(it.vat_code, self.vat_map),
                    'PaymentMethod': it.payment_mode or 'full_payment',
                    'PaymentObject': it.payment_subject or 'commodity',
                }
                if self.ffd_version == '1.2':
                    tb_item['MeasurementUnit'] = 'шт'
                item_agent = _resolve_tbank_agent_sign(it.agent_type or default_agent_type)
                item_sup = it.supplier_info or default_sup
                if item_sup is not None and item_sup.has_data and not item_agent:
                    raise ReceiptValidationError(
                        'Для передачи SupplierInfo в чеке Т-Кассы обязателен agent_type/AgentSign.'
                    )
                if item_agent:
                    tb_item['AgentData'] = {'AgentSign': item_agent}
                if item_sup is not None and item_sup.has_data:
                    tb_item['SupplierInfo'] = item_sup.to_tbank_dict()
                tb_items.append(tb_item)
                sum_kop += line_kop

            if sum_kop != expected_kop:
                raise ReceiptAmountMismatchError(
                    f'T-Bank receipt sum ({sum_kop} kopecks) does not match payment amount ({expected_kop} kopecks).'
                )
            out: dict[str, Any] = {
                'Taxation': resolved_tax,
                'Items': tb_items,
            }
            if self.ffd_version:
                out['FfdVersion'] = self.ffd_version
            if contact.get('email'):
                out['Email'] = contact['email']
            if contact.get('phone'):
                out['Phone'] = contact['phone']
            return out

        if isinstance(receipt, Mapping):
            return dict(receipt)

        contact = validate_real_customer_contact(customer_email, customer_phone)
        resolved_tax = _resolve_taxation(taxation or self.taxation)
        tb_items = []
        sum_kop = 0
        if receipt_items:
            for raw in receipt_items:
                qty = Decimal(str(raw.get('quantity', raw.get('Quantity', 1))))
                qty_num = int(qty) if qty == qty.to_integral_value() else float(qty)
                if 'Amount' in raw and raw['Amount'] is not None:
                    line_kop = int(raw['Amount'])
                    price_kop = int(raw.get('Price', line_kop // max(int(qty), 1)))
                elif 'sum' in raw and raw['sum'] is not None:
                    line_kop = _to_kopecks(raw['sum'])
                    price_kop = _to_kopecks(Decimal(str(raw['sum'])) / qty)
                elif 'amount' in raw and raw['amount'] is not None:
                    amt_val = raw['amount']
                    unit = amt_val.get('value', 0) if isinstance(amt_val, Mapping) else amt_val
                    price_kop = _to_kopecks(unit)
                    line_kop = _to_kopecks(_quantize(unit) * qty)
                else:
                    price_kop = _to_kopecks(raw.get('price', raw.get('Price', 0)))
                    line_kop = _to_kopecks(_quantize(raw.get('price', raw.get('Price', 0))) * qty)

                raw_tax = raw.get('Tax') or raw.get('vat_code') or raw.get('vat_rate') or raw.get('tax') or 'none'
                tb_item = {
                    'Name': str(raw.get('Name') or raw.get('name') or raw.get('description') or description)[:128],
                    'Price': price_kop,
                    'Quantity': qty_num,
                    'Amount': line_kop,
                    'Tax': resolve_tbank_tax(raw_tax, self.vat_map),
                    'PaymentMethod': str(raw.get('PaymentMethod') or raw.get('payment_mode') or raw.get('payment_method') or 'full_payment'),
                    'PaymentObject': str(raw.get('PaymentObject') or raw.get('payment_subject') or raw.get('payment_object') or 'commodity'),
                }
                if self.ffd_version == '1.2':
                    tb_item['MeasurementUnit'] = str(raw.get('MeasurementUnit') or 'шт')
                raw_agent_data = raw.get('AgentData')
                raw_agent = (
                    raw_agent_data.get('AgentSign')
                    if isinstance(raw_agent_data, Mapping)
                    else (raw.get('agent_type') or raw.get('AgentSign') or default_agent_type)
                )
                item_agent = _resolve_tbank_agent_sign(str(raw_agent or ''))
                item_sup = (
                    SupplierInfo.from_value(raw.get('SupplierInfo') or raw.get('supplier_info') or raw.get('supplier'))
                    or default_sup
                )
                if item_sup is not None and item_sup.has_data and not item_agent:
                    raise ReceiptValidationError(
                        'Для передачи SupplierInfo в чеке Т-Кассы обязателен agent_type/AgentSign.'
                    )
                if item_agent:
                    tb_item['AgentData'] = {'AgentSign': item_agent}
                if item_sup is not None and item_sup.has_data:
                    tb_item['SupplierInfo'] = item_sup.to_tbank_dict()
                tb_items.append(tb_item)
                sum_kop += line_kop
        else:
            tb_item = {
                'Name': (description or 'Оплата заказа')[:128],
                'Price': expected_kop,
                'Quantity': 1,
                'Amount': expected_kop,
                'Tax': resolve_tbank_tax('none', self.vat_map),
                'PaymentMethod': 'full_payment',
                'PaymentObject': 'commodity',
            }
            if self.ffd_version == '1.2':
                tb_item['MeasurementUnit'] = 'шт'
            if default_agent_type:
                tb_item['AgentData'] = {'AgentSign': _resolve_tbank_agent_sign(default_agent_type)}
            if default_sup is not None and default_sup.has_data:
                tb_item['SupplierInfo'] = default_sup.to_tbank_dict()
            tb_items.append(tb_item)
            sum_kop = expected_kop

        if sum_kop != expected_kop:
            raise ReceiptAmountMismatchError(
                f'T-Bank receipt sum ({sum_kop} kopecks) does not match payment amount ({expected_kop} kopecks).'
            )
        out = {
            'Taxation': resolved_tax,
            'Items': tb_items,
        }
        if self.ffd_version:
            out['FfdVersion'] = self.ffd_version
        if contact.get('email'):
            out['Email'] = contact['email']
        if contact.get('phone'):
            out['Phone'] = contact['phone']
        return out

    def create_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str = '',
        metadata: Mapping[str, str] | None = None,
        customer_email: str | None = None,
        customer_phone: str | None = None,
        receipt_items: list[dict[str, Any]] | None = None,
        idempotency_key: str | None = None,
        transfers: list[SplitTransfer | dict[str, Any]] | None = None,
        payment_method_hint: str | None = None,
        receipt: ReceiptData | Mapping[str, Any] | None = None,
        include_receipt: bool | None = None,
        order_id: str | None = None,
        part_id: str | None = None,
        attempt: int = 1,
        taxation: str | None = None,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del currency, kwargs
        amount_kop = _to_kopecks(amount)
        if amount_kop <= 0:
            raise ValueError('Payment amount must be positive for T-Bank Kassa.')

        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        resolved_order_id = str(order_id or meta.get('order_id') or idempotency_key or '1').strip()
        resolved_part_id = str(part_id or meta.get('part_id') or '1').strip()
        tbank_order_id = (
            f'{resolved_order_id}-{resolved_part_id}'
            if resolved_part_id and resolved_part_id != '1' and '-' not in resolved_order_id
            else resolved_order_id
        )[:36]

        payload: dict[str, Any] = {
            'Amount': amount_kop,
            'OrderId': tbank_order_id,
            'Description': (description or f'Заказ #{resolved_order_id}')[:140],
        }
        resolved_return = (return_url or self.default_return_url or '').strip()
        if resolved_return:
            payload['SuccessURL'] = resolved_return
            payload['FailURL'] = resolved_return
        if self.notification_url:
            payload['NotificationURL'] = self.notification_url

        data_field: dict[str, str] = {}
        if customer_email:
            data_field['Email'] = customer_email.strip()
        if customer_phone:
            data_field['Phone'] = customer_phone.strip()
        for k, v in meta.items():
            if len(data_field) >= 20:
                break
            data_field[k] = v
        if data_field:
            payload['DATA'] = data_field

        if transfers:
            payload['Shops'] = self.build_shops(
                transfers,
                total_kopecks=amount_kop,
                default_name=description[:128],
            )

        should_attach_receipt = include_receipt is True or (
            include_receipt is not False and (receipt is not None or bool(receipt_items))
        )
        if should_attach_receipt:
            payload['Receipt'] = self.build_receipt(
                amount=amount,
                customer_email=customer_email or meta.get('customer_email'),
                customer_phone=customer_phone or meta.get('customer_phone'),
                receipt=receipt,
                receipt_items=receipt_items,
                taxation=taxation,
                description=description,
            )

        resp = self._post('Init', payload)
        payment_id = str(resp.get('PaymentId') or '').strip()
        if not payment_id:
            raise TBankError('T-Bank Init response missing PaymentId.')
        payment_url = str(resp.get('PaymentURL') or '').strip()

        qr_payload = ''
        if (payment_method_hint or '').strip().lower() == 'sbp':
            qr_payload = self.get_qr(payment_id)

        resolved_idem = idempotency_key or build_idempotency_key(
            resolved_order_id,
            resolved_part_id,
            attempt,
        )
        return PaymentCreateResult(
            payment_id=payment_id,
            confirmation_url=payment_url,
            idempotency_key=resolved_idem,
            provider=self.name,
            qr_payload=qr_payload,
        )

    def create_split_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str = '',
        transfers: list[dict[str, Any] | SplitTransfer],
        receipt: ReceiptData | Mapping[str, Any] | None = None,
        metadata: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        order_id: str | None = None,
        attempt: int = 1,
        payment_method_hint: str | None = None,
    ) -> PaymentCreateResult:
        """Create a T-Bank Multi-settlements split payment via ``Init`` with ``Shops`` and optional 54-FZ agency ``Receipt``."""
        if not transfers:
            raise ValueError('transfers list must not be empty for T-Bank split payment.')
        return self.create_payment(
            amount=amount,
            currency=currency,
            description=description,
            return_url=return_url,
            metadata=metadata,
            idempotency_key=idempotency_key,
            order_id=order_id,
            part_id='split',
            attempt=attempt,
            transfers=transfers,
            receipt=receipt,
            include_receipt=True if receipt is not None else None,
            payment_method_hint=payment_method_hint,
        )

    def get_qr(self, payment_id: str, *, data_type: str = 'PAYLOAD') -> str:
        """Request an SBP QR payload or SVG image via ``POST GetQr``."""
        if not payment_id:
            raise ValueError('payment_id is required for T-Bank GetQr.')
        resp = self._post(
            'GetQr',
            {
                'PaymentId': str(payment_id),
                'DataType': str(data_type or 'PAYLOAD').upper(),
            },
        )
        return str(resp.get('Data') or '')

    def get_status(self, payment_id: str) -> PaymentStatus:
        """Query T-Bank payment state via ``POST GetState``."""
        if not payment_id:
            raise ValueError('payment_id is required for T-Bank GetState.')
        resp = self._post('GetState', {'PaymentId': str(payment_id)})
        raw_status = str(resp.get('Status') or '').strip().upper()
        mapped_status, is_paid = _TBANK_STATUS_MAP.get(raw_status, ('pending', False))
        return PaymentStatus(
            payment_id=str(resp.get('PaymentId') or payment_id),
            status=mapped_status,
            amount=_from_kopecks(resp.get('Amount')),
            currency='RUB',
            paid=is_paid,
            metadata={
                'order_id': str(resp.get('OrderId') or ''),
                'tbank_status': raw_status,
            },
        )

    def cancel_payment(
        self,
        payment_id: str,
        *,
        amount: Decimal | float | str | None = None,
        receipt: ReceiptData | Mapping[str, Any] | None = None,
        reason: str = '',
    ) -> PaymentStatus:
        """Cancel or refund a T-Bank payment via signed ``POST Cancel``."""
        del reason
        if not payment_id:
            raise ValueError('payment_id is required for T-Bank Cancel.')
        payload: dict[str, Any] = {'PaymentId': str(payment_id)}
        if amount is not None:
            payload['Amount'] = _to_kopecks(amount)
        if receipt is not None:
            payload['Receipt'] = (
                receipt.to_payment_receipt_dict()
                if isinstance(receipt, ReceiptData)
                else dict(receipt)
            )
        resp = self._post('Cancel', payload)
        raw_status = str(resp.get('Status') or 'CANCELED').strip().upper()
        mapped_status, is_paid = _TBANK_STATUS_MAP.get(raw_status, ('canceled', False))
        return PaymentStatus(
            payment_id=str(resp.get('PaymentId') or payment_id),
            status=mapped_status,
            amount=_from_kopecks(resp.get('NewAmount') if resp.get('NewAmount') is not None else resp.get('OriginalAmount')),
            currency='RUB',
            paid=is_paid,
            metadata={'order_id': str(resp.get('OrderId') or ''), 'tbank_status': raw_status},
        )

    def create_refund(
        self,
        *,
        payment_id: str,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str = '',
        receipt: ReceiptData | Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> RefundResult:
        del idempotency_key
        st = self.cancel_payment(payment_id, amount=amount, receipt=receipt, reason=description)
        return RefundResult(
            refund_id=f'tb-ref-{payment_id}',
            payment_id=st.payment_id,
            status='succeeded' if st.status in ('refunded', 'canceled') else st.status,
            amount=_quantize(amount),
            currency=currency,
            description=description,
        )

    def refund(
        self,
        payment_id: str,
        *,
        amount: Decimal | None = None,
        reason: str = '',
    ) -> dict[str, Any]:
        target_amount = amount
        if target_amount is None:
            target_amount = self.get_status(payment_id).amount
        res = self.create_refund(
            payment_id=payment_id,
            amount=target_amount,
            description=reason,
        )
        return {
            'refund_id': res.refund_id,
            'payment_id': res.payment_id,
            'status': res.status,
            'amount': str(res.amount),
            'currency': res.currency,
        }

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
        remote_ip: str | None = None,
    ) -> bool:
        del headers, raw_body, remote_ip
        if not isinstance(payload, Mapping):
            return False
        received_token = str(payload.get('Token') or '').strip()
        if not received_token:
            return False
        term = str(payload.get('TerminalKey') or '').strip()
        if term and term != self.terminal_key:
            return False
        expected = compute_tbank_token(payload, self.password)
        return hmac.compare_digest(expected.lower(), received_token.lower())

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
        remote_ip: str | None = None,
    ) -> WebhookEvent:
        if not self.verify_webhook(
            payload=payload,
            headers=headers,
            raw_body=raw_body,
            remote_ip=remote_ip,
        ):
            raise WebhookVerificationError('T-Bank webhook Token verification failed.')

        raw_status = str(payload.get('Status') or '').strip().upper()
        mapped_status = _WEBHOOK_STATUS_MAP.get(raw_status, 'unknown')
        payment_id = str(payload.get('PaymentId') or '').strip()
        order_id = str(payload.get('OrderId') or '').strip()
        # Extract base order ID when formatted as "{order_id}-{part_id}"
        part_id = ''
        if '-' in order_id and order_id.rsplit('-', 1)[0].isdigit():
            order_id, part_id = order_id.rsplit('-', 1)

        return WebhookEvent(
            event=f'tbank.{raw_status.lower() or "unknown"}',
            status=mapped_status,
            payment_id=payment_id,
            order_id=order_id,
            part_id=part_id,
            amount=str(_from_kopecks(payload.get('Amount'))),
            currency='RUB',
            raw=dict(payload),
            provider=self.name,
            event_id=f'tbank:{payment_id}:{raw_status}',
            signature_verified=True,
            ack_body='OK',
            ack_content_type='text/plain',
        )
