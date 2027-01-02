"""Receipt generation strategies for NPD (self-employed) and 54-FZ (IE / LLC) sellers."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Optional, Protocol, Type, runtime_checkable

from market_base.core.tax import (
    DEFAULT_YOOKASSA_VAT_CODES,
    BuyerType,
    PaymentSubjectType,
    TaxRegime,
    VatRate,
    resolve_yookassa_vat_code,
    validate_buyer_for_tax_regime,
    validate_inn,
)
from market_base.notifications import EmailNotifier, OrderEmailPayload, get_email_notifier
from market_base.notifications.django_smtp import mask_email
from market_base.payments.protocol import (
    ReceiptAmountMismatchError,
    ReceiptValidationError,
)

logger = logging.getLogger(__name__)

_PLACEHOLDER_PHONE_DIGITS = frozenset({'70000000000', '80000000000', '00000000000'})
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')

VALID_AGENT_TYPES: tuple[str, ...] = (
    'banking_payment_agent',
    'banking_payment_subagent',
    'payment_agent',
    'payment_subagent',
    'attorney',
    'commissioner',
    'agent',
)


@dataclass(frozen=True)
class SupplierInfo:
    """54-FZ supplier details (FFD tag 1224) for agency/marketplace receipts."""

    name: str = ''
    phone: str = ''
    inn: str = ''

    def __post_init__(self) -> None:
        clean_name = str(self.name or '').strip()
        clean_phone = str(self.phone or '').strip()
        clean_inn = str(self.inn or '').strip()
        if clean_inn:
            try:
                clean_inn = validate_inn(clean_inn)
            except ValueError as exc:
                raise ReceiptValidationError(f'Некорректный ИНН поставщика для чека 54-ФЗ: {exc}') from exc
        object.__setattr__(self, 'name', clean_name)
        object.__setattr__(self, 'phone', clean_phone)
        object.__setattr__(self, 'inn', clean_inn)

    @property
    def has_data(self) -> bool:
        return bool(self.name or self.phone or self.inn)

    def to_yookassa_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.name:
            out['name'] = self.name
        if self.phone:
            out['phone'] = self.phone
        if self.inn:
            out['inn'] = self.inn
        return out

    def to_tbank_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.phone:
            out['Phones'] = [self.phone]
        if self.name:
            out['Name'] = self.name
        if self.inn:
            out['Inn'] = self.inn
        return out

    @classmethod
    def from_value(cls, raw: Any) -> Optional['SupplierInfo']:
        if raw is None:
            return None
        if isinstance(raw, cls):
            return raw if raw.has_data else None
        if isinstance(raw, Mapping):
            raw_phones = raw.get('Phones')
            phone = str(
                raw.get('phone')
                or raw.get('Phone')
                or (raw_phones[0] if isinstance(raw_phones, (list, tuple)) and raw_phones else '')
                or ''
            ).strip()
            name = str(raw.get('name') or raw.get('Name') or '').strip()
            inn = str(raw.get('inn') or raw.get('Inn') or '').strip()
            info = cls(name=name, phone=phone, inn=inn)
            return info if info.has_data else None
        name = str(getattr(raw, 'name', '') or '').strip()
        phone = str(getattr(raw, 'contact_phone', '') or getattr(raw, 'phone', '') or '').strip()
        inn = str(getattr(raw, 'inn', '') or '').strip()
        info = cls(name=name, phone=phone, inn=inn)
        return info if info.has_data else None


def _quantize_money(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def validate_real_customer_contact(
    customer_email: Optional[str],
    customer_phone: Optional[str],
) -> dict[str, str]:
    """Validate and return real customer contact dict for a 54-FZ receipt.

    Placeholder values such as ``user_*@telegram.local`` or ``+70000000000`` are rejected.
    At least one real contact (email or phone) MUST be present when a 54-FZ receipt is required.
    """
    contact: dict[str, str] = {}

    email = (customer_email or '').strip()
    if email:
        lower_email = email.lower()
        if lower_email.endswith('@telegram.local') or lower_email.endswith('.local'):
            raise ReceiptValidationError(
                f'Для чека 54-ФЗ запрещено использовать подставной email: {email!r}. '
                'Укажите реальный email или телефон покупателя.'
            )
        if not _EMAIL_RE.match(email):
            raise ReceiptValidationError(f'Некорректный email покупателя для чека 54-ФЗ: {email!r}.')
        contact['email'] = email

    phone = (customer_phone or '').strip()
    if phone:
        digits = re.sub(r'\D', '', phone)
        if digits in _PLACEHOLDER_PHONE_DIGITS or len(digits) < 10:
            raise ReceiptValidationError(
                f'Для чека 54-ФЗ запрещено использовать подставной или некорректный телефон: {phone!r}. '
                'Укажите реальный телефон или email покупателя.'
            )
        contact['phone'] = phone

    if not contact:
        raise ReceiptValidationError(
            'Для формирования чека 54-ФЗ необходим реальный контакт покупателя (email или телефон).'
        )
    return contact


def _load_settings_vat_code_map() -> Optional[Mapping[str, int]]:
    try:
        from django.conf import settings

        if settings.configured:
            configured = getattr(settings, 'YOOKASSA_VAT_CODE_MAP', None)
            if isinstance(configured, Mapping):
                return configured
    except Exception:
        pass
    return None


@dataclass(frozen=True)
class ReceiptItemData:
    """Single fiscal receipt item (54-FZ)."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    currency: str
    vat_code: int
    payment_subject: str = PaymentSubjectType.COMMODITY.value
    payment_mode: str = 'full_payment'
    agent_type: str = ''
    supplier_info: Optional[SupplierInfo] = None

    @property
    def line_total(self) -> Decimal:
        return _quantize_money(self.unit_price * self.quantity)

    def to_yookassa_dict(self) -> dict[str, Any]:
        qty_str = (
            str(int(self.quantity))
            if self.quantity == self.quantity.to_integral_value()
            else str(self.quantity.normalize())
        )
        out: dict[str, Any] = {
            'description': self.description[:128],
            'quantity': qty_str,
            'amount': {
                'value': str(_quantize_money(self.unit_price)),
                'currency': self.currency,
            },
            'vat_code': int(self.vat_code),
            'payment_subject': self.payment_subject,
            'payment_mode': self.payment_mode,
        }
        has_supplier = self.supplier_info is not None and self.supplier_info.has_data
        clean_agent = str(self.agent_type or '').strip().lower()
        if has_supplier and not clean_agent:
            raise ReceiptValidationError(
                'Для передачи supplier_info в чеке 54-ФЗ обязателен agent_type.'
            )
        if clean_agent:
            if clean_agent not in VALID_AGENT_TYPES:
                raise ReceiptValidationError(
                    f'Недопустимый agent_type для чека 54-ФЗ: {clean_agent!r}. '
                    f'Допустимые значения: {", ".join(VALID_AGENT_TYPES)}.'
                )
            out['agent_type'] = clean_agent
        if has_supplier and self.supplier_info is not None:
            out['supplier'] = self.supplier_info.to_yookassa_dict()
        return out


@dataclass(frozen=True)
class ReceiptData:
    """Structured 54-FZ receipt payload ready for YooKassa PaymentRequest or ReceiptRequest."""

    customer: dict[str, str]
    items: list[ReceiptItemData]
    tax_system_code: int
    currency: str = 'RUB'
    receipt_type: str = 'payment'  # 'payment' | 'refund'
    send: bool = True
    on_behalf_of: str = ''
    payment_id: str = ''
    refund_id: str = ''

    @property
    def total_amount(self) -> Decimal:
        return _quantize_money(sum((item.line_total for item in self.items), Decimal('0.00')))

    def to_payment_receipt_dict(self) -> dict[str, Any]:
        """Dict suitable for embedding in ``POST /v3/payments`` (``receipt`` field)."""
        return {
            'customer': dict(self.customer),
            'items': [item.to_yookassa_dict() for item in self.items],
            'tax_system_code': int(self.tax_system_code),
        }

    def to_standalone_receipt_dict(
        self,
        *,
        payment_id: Optional[str] = None,
        refund_id: Optional[str] = None,
        on_behalf_of: Optional[str] = None,
        receipt_type: Optional[str] = None,
        settlement_type: str = 'prepayment',
    ) -> dict[str, Any]:
        """Dict suitable for standalone ``POST /v3/receipts`` (e.g. split payments flow)."""
        rtype = receipt_type or self.receipt_type
        payload: dict[str, Any] = {
            'type': rtype,
            'send': bool(self.send),
            'customer': dict(self.customer),
            'items': [item.to_yookassa_dict() for item in self.items],
            'tax_system_code': int(self.tax_system_code),
            'settlements': [
                {
                    'type': settlement_type,
                    'amount': {
                        'value': str(self.total_amount),
                        'currency': self.currency,
                    },
                }
            ],
        }
        pid = payment_id or self.payment_id
        rid = refund_id or self.refund_id
        obh = on_behalf_of or self.on_behalf_of
        if rtype == 'refund' and rid:
            payload['refund_id'] = rid
        elif pid:
            payload['payment_id'] = pid
        if obh:
            payload['on_behalf_of'] = obh
        return payload


@runtime_checkable
class ReceiptStrategy(Protocol):
    """Protocol for building fiscal receipt payloads per seller order part."""

    def build(self, part: Any) -> Optional[ReceiptData]: ...


@dataclass
class NpdIncomeRecordData:
    """Data for registering self-employed (NPD / Мой налог) income after payment.succeeded."""

    order_id: str
    part_id: str
    payment_id: str
    seller_id: str
    seller_name: str
    seller_inn: str
    seller_email: str
    service_name: str
    amount: Decimal  # Full gross payment amount BEFORE acquiring commission
    currency: str = 'RUB'
    buyer_type: str = BuyerType.INDIVIDUAL.value
    status: str = 'pending'
    receipt_id: str = ''
    annulled_reason: str = ''
    annulled_at: Optional[datetime] = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NpdRegistrationResult:
    status: str  # pending | registered | failed
    receipt_id: str = ''
    record: Optional[Any] = None


@dataclass(frozen=True)
class NpdAnnulResult:
    status: str  # annulled | not_found
    receipt_id: str = ''
    reason: str = ''


@runtime_checkable
class NpdIncomeRegistrar(Protocol):
    """Pluggable interface for registering/annulling NPD (Мой налог) income."""

    def register_income(self, record: NpdIncomeRecordData) -> NpdRegistrationResult: ...

    def annul_income(
        self,
        *,
        payment_id: str,
        receipt_id: str = '',
        reason: str = '',
    ) -> NpdAnnulResult: ...


class ManualNpdRegistrar:
    """Default NPD registrar: stores admin task record and emails seller via EmailNotifier.

    Works seamlessly for Stage 1 (single self-employed seller on NPD) and scales to multiple
    self-employed sellers without requiring paid/partner FNS API access.
    """

    def __init__(
        self,
        notifier: Optional[EmailNotifier] = None,
        record_model: Optional[Type[Any]] = None,
    ) -> None:
        self._notifier = notifier
        self._record_model = record_model
        self.records: dict[str, NpdIncomeRecordData] = {}

    @property
    def notifier(self) -> EmailNotifier:
        return self._notifier or get_email_notifier()

    def register_income(self, record: NpdIncomeRecordData) -> NpdRegistrationResult:
        validate_buyer_for_tax_regime(record.buyer_type, TaxRegime.NPD)

        if self._record_model is not None:
            existing = self._record_model.objects.filter(payment_id=record.payment_id).first()
            if existing is not None:
                return NpdRegistrationResult(
                    status=existing.status,
                    receipt_id=existing.receipt_id,
                    record=existing,
                )
        elif record.payment_id in self.records:
            existing_mem = self.records[record.payment_id]
            return NpdRegistrationResult(
                status=existing_mem.status,
                receipt_id=existing_mem.receipt_id,
                record=existing_mem,
            )

        record.status = 'pending'
        self.records[record.payment_id] = record

        db_obj = None
        if self._record_model is not None:
            from django.db import IntegrityError

            try:
                db_obj, created = self._record_model.objects.get_or_create(
                    payment_id=record.payment_id,
                    defaults={
                        'order_id': record.order_id,
                        'part_id': record.part_id,
                        'seller_id': record.seller_id,
                        'seller_name': record.seller_name,
                        'seller_inn': record.seller_inn,
                        'seller_email': record.seller_email,
                        'service_name': record.service_name[:255],
                        'amount': _quantize_money(record.amount),
                        'currency': record.currency,
                        'buyer_type': record.buyer_type,
                        'status': 'pending',
                    },
                )
            except IntegrityError:
                db_obj = self._record_model.objects.filter(payment_id=record.payment_id).first()
                created = False
            if not created and db_obj is not None:
                return NpdRegistrationResult(
                    status=db_obj.status,
                    receipt_id=db_obj.receipt_id,
                    record=db_obj,
                )

        if record.seller_email:
            try:
                self.notifier.send_payment_receipt(
                    OrderEmailPayload(
                        to_email=record.seller_email,
                        order_id=record.order_id,
                        customer_name=record.seller_name or 'Продавец (НПД)',
                        total_amount=_quantize_money(record.amount),
                        currency=record.currency,
                        payment_status='succeeded (НПД: зарегистрируйте доход в «Мой налог»)',
                        items_summary=(
                            f'Наименование: {record.service_name}; '
                            f'полная сумма до комиссии: {_quantize_money(record.amount)} {record.currency}; '
                            f'тип покупателя: физлицо ({record.buyer_type})'
                        ),
                    ),
                    payment_id=record.payment_id,
                )
            except Exception as exc:
                logger.warning('Failed to notify NPD seller %s: %s', mask_email(record.seller_email), exc)

        return NpdRegistrationResult(
            status='pending',
            receipt_id=record.receipt_id,
            record=db_obj or record,
        )

    def annul_income(
        self,
        *,
        payment_id: str,
        receipt_id: str = '',
        reason: str = '',
    ) -> NpdAnnulResult:
        now = datetime.now(timezone.utc)
        reason_text = reason or 'Возврат платежа покупателю'
        found = False
        seller_email = ''
        order_id = ''
        seller_name = ''
        amount = Decimal('0.00')
        currency = 'RUB'
        resolved_receipt_id = receipt_id

        if payment_id in self.records:
            rec = self.records[payment_id]
            rec.status = 'annulled'
            rec.annulled_reason = reason_text
            rec.annulled_at = now
            resolved_receipt_id = resolved_receipt_id or rec.receipt_id
            seller_email = rec.seller_email
            order_id = rec.order_id
            seller_name = rec.seller_name
            amount = rec.amount
            currency = rec.currency
            found = True

        if self._record_model is not None:
            qs = self._record_model.objects.filter(payment_id=payment_id)
            db_rec = qs.first()
            if db_rec is not None:
                db_rec.status = 'annulled'
                db_rec.annulled_reason = reason_text
                db_rec.annulled_at = now
                db_rec.save(update_fields=['status', 'annulled_reason', 'annulled_at', 'updated_at'])
                resolved_receipt_id = resolved_receipt_id or db_rec.receipt_id
                seller_email = seller_email or db_rec.seller_email
                order_id = order_id or db_rec.order_id
                seller_name = seller_name or db_rec.seller_name
                amount = amount or db_rec.amount
                currency = currency or db_rec.currency
                found = True

        if found and seller_email:
            try:
                self.notifier.send_order_confirmation(
                    OrderEmailPayload(
                        to_email=seller_email,
                        order_id=order_id or payment_id,
                        customer_name=seller_name or 'Продавец (НПД)',
                        total_amount=_quantize_money(amount),
                        currency=currency,
                        payment_status='annulled (НПД: аннулируйте чек в «Мой налог»)',
                        items_summary=f'Возврат по платежу {payment_id}. Причина: {reason_text}',
                    )
                )
            except Exception as exc:
                logger.warning('Failed to notify NPD seller about annulment %s: %s', mask_email(seller_email), exc)

        return NpdAnnulResult(
            status='annulled' if found else 'not_found',
            receipt_id=resolved_receipt_id,
            reason=reason_text,
        )


class MoyNalogStubRegistrar:
    """Stub registrar for future integration with FNS «Мой налог» API or YooKassa self-employed receipts.

    Replace this stub with an accredited partner API client (ФНС «Мой налог» / ЮKassa авточеки НПД)
    when automated NPD receipt registration is enabled.
    """

    def __init__(self, *, provider_name: str = 'moy_nalog') -> None:
        self.provider_name = provider_name

    def register_income(self, record: NpdIncomeRecordData) -> NpdRegistrationResult:
        raise NotImplementedError(
            f'Автоматическая регистрация дохода НПД через {self.provider_name!r} пока не подключена. '
            'Используйте ManualNpdRegistrar или подключите интеграцию с API «Мой налог» / ЮKassa.'
        )

    def annul_income(
        self,
        *,
        payment_id: str,
        receipt_id: str = '',
        reason: str = '',
    ) -> NpdAnnulResult:
        raise NotImplementedError(
            f'Автоматическое аннулирование чека НПД через {self.provider_name!r} пока не подключено.'
        )


class NpdReceiptStrategy:
    """Receipt strategy for self-employed (NPD) sellers under 422-FZ.

    - ``build(part)`` always returns ``None`` so no 54-FZ ``receipt`` block is sent to YooKassa.
    - On ``payment.succeeded``, records full gross income (before commission) via ``NpdIncomeRegistrar``.
    - On refund, marks the NPD income record as annulled via ``NpdIncomeRegistrar``.
    """

    def __init__(self, registrar: Optional[NpdIncomeRegistrar] = None) -> None:
        self.registrar: NpdIncomeRegistrar = registrar or ManualNpdRegistrar()

    def build(self, part: Any) -> Optional[ReceiptData]:
        buyer_type = getattr(part, 'buyer_type', BuyerType.INDIVIDUAL.value)
        validate_buyer_for_tax_regime(buyer_type, TaxRegime.NPD)
        return None

    def on_payment_succeeded(self, part: Any, *, payment_id: str) -> NpdRegistrationResult:
        parent_order = getattr(part, 'order', None)
        buyer_type = (
            getattr(part, 'buyer_type', None)
            or (getattr(parent_order, 'buyer_type', None) if parent_order is not None else None)
            or BuyerType.INDIVIDUAL.value
        )
        validate_buyer_for_tax_regime(buyer_type, TaxRegime.NPD)

        items_attr = getattr(part, 'items', None)
        if items_attr is None and parent_order is not None:
            order_items = getattr(parent_order, 'items', None)
            if order_items is not None:
                items = list(order_items.all()) if hasattr(order_items, 'all') else list(order_items)
            else:
                items = []
        else:
            items = list(items_attr.all()) if hasattr(items_attr, 'all') else list(items_attr or [])

        names: list[str] = []
        for item in items:
            desc = getattr(item, 'description', '') or ''
            if not desc:
                prod = getattr(item, 'product', None)
                desc = getattr(prod, 'name', '') if prod is not None else ''
            if desc:
                names.append(str(desc))

        order_id = (
            getattr(part, 'order_id', None)
            or (getattr(parent_order, 'pk', None) if parent_order is not None else None)
            or ''
        )
        part_id = (
            getattr(part, 'part_id', None)
            or getattr(part, 'part_index', None)
            or getattr(part, 'pk', None)
            or ''
        )
        shipping_amount = getattr(part, 'shipping_amount', Decimal('0.00')) or Decimal('0.00')
        service_name = ', '.join(names) if names else f'Заказ #{order_id}'
        if Decimal(str(shipping_amount)) > Decimal('0.00'):
            service_name = f'{service_name} (включая доставку)'

        seller = getattr(part, 'seller', None) or getattr(part, 'legal_seller', None)
        seller_email = (
            getattr(part, 'seller_email', '')
            or (getattr(seller, 'email', '') if seller is not None else '')
        )

        raw_amount = getattr(part, 'total_amount', None)
        if raw_amount is None:
            raw_amount = getattr(part, 'amount', Decimal('0.00'))

        record = NpdIncomeRecordData(
            order_id=str(order_id),
            part_id=str(part_id),
            payment_id=payment_id,
            seller_id=str(getattr(part, 'seller_id', '')),
            seller_name=str(getattr(part, 'seller_name', '')),
            seller_inn=str(getattr(part, 'seller_inn', '')),
            seller_email=str(seller_email or ''),
            service_name=service_name[:255],
            amount=_quantize_money(raw_amount),
            currency=str(getattr(part, 'currency', 'RUB') or 'RUB'),
            buyer_type=str(buyer_type),
        )
        return self.registrar.register_income(record)

    def on_refund(
        self,
        part: Any,
        *,
        payment_id: str,
        receipt_id: str = '',
        reason: str = '',
    ) -> NpdAnnulResult:
        del part
        return self.registrar.annul_income(
            payment_id=payment_id,
            receipt_id=receipt_id,
            reason=reason,
        )


class Fz54ReceiptStrategy:
    """54-FZ fiscal receipt strategy for IE and LLC sellers (OSN, USN, ESHN, Patent).

    - Sets ``tax_system_code`` from the seller's ``TaxRegime``.
    - Maps each item's VAT rate using a configurable table (defaulting to YooKassa codes 1..12
      up to date for 2027, including 5%/7% USN rates and 22%/22/122 rates effective Jan 1, 2026).
    - Sets ``payment_subject`` from each product and adds a dedicated shipping item with
      ``payment_subject='service'`` and ``payment_mode='full_payment'``.
    - Enforces real customer contact (no fake email/phone fallbacks) and exact sum equality
      between receipt items and payment amount BEFORE any API request is made.
    """

    def __init__(
        self,
        vat_code_map: Optional[Mapping[str, int]] = None,
    ) -> None:
        merged = dict(DEFAULT_YOOKASSA_VAT_CODES)
        settings_map = _load_settings_vat_code_map()
        if settings_map:
            for key, code in settings_map.items():
                merged[str(key).strip().lower()] = int(code)
        if vat_code_map:
            for key, code in vat_code_map.items():
                merged[str(key).strip().lower()] = int(code)
        self.vat_code_map = merged

    def build(
        self,
        part: Any,
        *,
        agent_type: Optional[str] = None,
        supplier_info: Optional[SupplierInfo | Mapping[str, Any]] = None,
    ) -> ReceiptData:
        regime = TaxRegime.from_value(getattr(part, 'tax_regime'))
        tax_system_code = regime.tax_system_code
        if tax_system_code is None:
            raise ReceiptValidationError(
                'Fz54ReceiptStrategy не применяется для налогового режима НПД (используйте NpdReceiptStrategy).'
            )

        customer = validate_real_customer_contact(
            getattr(part, 'customer_email', None),
            getattr(part, 'customer_phone', None),
        )

        currency = str(getattr(part, 'currency', 'RUB') or 'RUB')
        default_vat = getattr(part, 'default_vat_rate', VatRate.NONE.value) or VatRate.NONE.value

        resolved_agent_type = str(
            agent_type if agent_type is not None else getattr(part, 'agent_type', '') or ''
        ).strip().lower()
        if resolved_agent_type and resolved_agent_type not in VALID_AGENT_TYPES:
            raise ReceiptValidationError(
                f'Недопустимый agent_type для чека 54-ФЗ: {resolved_agent_type!r}. '
                f'Допустимые значения: {", ".join(VALID_AGENT_TYPES)}.'
            )
        resolved_supplier = SupplierInfo.from_value(
            supplier_info if supplier_info is not None else getattr(part, 'supplier_info', None)
        )
        seller = getattr(part, 'seller', None)
        if resolved_agent_type and resolved_supplier is None:
            s_name = str(getattr(part, 'seller_name', '') or '').strip()
            s_phone = str(
                getattr(part, 'seller_phone', '')
                or (getattr(seller, 'contact_phone', '') if seller is not None else '')
                or (getattr(seller, 'phone', '') if seller is not None else '')
                or ''
            ).strip()
            s_inn = str(getattr(part, 'seller_inn', '') or '').strip()
            if s_name or s_phone or s_inn:
                resolved_supplier = SupplierInfo(name=s_name, phone=s_phone, inn=s_inn)

        receipt_items: list[ReceiptItemData] = []
        for item in getattr(part, 'items', []) or []:
            item_vat = getattr(item, 'vat_rate', '') or default_vat
            vat_code = resolve_yookassa_vat_code(item_vat, self.vat_code_map)
            subject = str(
                getattr(item, 'payment_subject', PaymentSubjectType.COMMODITY.value)
                or PaymentSubjectType.COMMODITY.value
            ).strip().lower()
            if subject not in (
                PaymentSubjectType.COMMODITY.value,
                PaymentSubjectType.SERVICE.value,
                PaymentSubjectType.JOB.value,
            ):
                subject = PaymentSubjectType.COMMODITY.value

            item_agent = str(getattr(item, 'agent_type', '') or resolved_agent_type or '').strip().lower()
            item_supplier = SupplierInfo.from_value(getattr(item, 'supplier_info', None)) or resolved_supplier
            if item_supplier is not None and item_supplier.has_data and not item_agent:
                raise ReceiptValidationError(
                    'Для передачи supplier_info в чеке 54-ФЗ обязателен agent_type.'
                )
            if item_agent and item_agent not in VALID_AGENT_TYPES:
                raise ReceiptValidationError(
                    f'Недопустимый agent_type для чека 54-ФЗ: {item_agent!r}. '
                    f'Допустимые значения: {", ".join(VALID_AGENT_TYPES)}.'
                )

            receipt_items.append(
                ReceiptItemData(
                    description=str(getattr(item, 'description', 'Товар') or 'Товар')[:128],
                    quantity=Decimal(str(getattr(item, 'quantity', 1))),
                    unit_price=_quantize_money(getattr(item, 'unit_price', Decimal('0.00'))),
                    currency=currency,
                    vat_code=vat_code,
                    payment_subject=subject,
                    payment_mode='full_payment',
                    agent_type=item_agent,
                    supplier_info=item_supplier if item_agent else None,
                )
            )

        shipping_amount = _quantize_money(getattr(part, 'shipping_amount', Decimal('0.00')))
        if shipping_amount > Decimal('0.00'):
            shipping_vat_code = resolve_yookassa_vat_code(default_vat, self.vat_code_map)
            shipping_desc = str(getattr(part, 'shipping_description', '') or 'Доставка')[:128]
            receipt_items.append(
                ReceiptItemData(
                    description=shipping_desc,
                    quantity=Decimal('1'),
                    unit_price=shipping_amount,
                    currency=currency,
                    vat_code=shipping_vat_code,
                    payment_subject=PaymentSubjectType.SERVICE.value,
                    payment_mode='full_payment',
                    agent_type=resolved_agent_type,
                    supplier_info=resolved_supplier if resolved_agent_type else None,
                )
            )

        if not receipt_items:
            raise ReceiptValidationError('Чек 54-ФЗ не может быть пустым: отсутствуют позиции.')

        expected_total = _quantize_money(getattr(part, 'total_amount', Decimal('0.00')))
        actual_total = _quantize_money(sum((it.line_total for it in receipt_items), Decimal('0.00')))
        if actual_total != expected_total:
            raise ReceiptAmountMismatchError(
                f'Сумма позиций чека 54-ФЗ ({actual_total} {currency}) не совпадает '
                f'с суммой платежа ({expected_total} {currency}).'
            )

        on_behalf_of = ''
        if seller is not None and hasattr(seller, 'get_yookassa_account_id'):
            on_behalf_of = seller.get_yookassa_account_id()
        elif seller is not None:
            on_behalf_of = str(
                getattr(seller, 'yookassa_account_id', '')
                or getattr(seller, 'yookassa_shop_id', '')
            )

        return ReceiptData(
            customer=customer,
            items=receipt_items,
            tax_system_code=tax_system_code,
            currency=currency,
            on_behalf_of=on_behalf_of,
        )


def get_receipt_strategy(
    tax_regime: TaxRegime | str,
    *,
    npd_registrar: Optional[NpdIncomeRegistrar] = None,
    vat_code_map: Optional[Mapping[str, int]] = None,
) -> ReceiptStrategy:
    """Select the appropriate ReceiptStrategy for the given TaxRegime."""
    regime = TaxRegime.from_value(tax_regime)
    if regime == TaxRegime.NPD:
        return NpdReceiptStrategy(registrar=npd_registrar)
    return Fz54ReceiptStrategy(vat_code_map=vat_code_map)
