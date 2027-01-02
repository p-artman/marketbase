"""Payment routing strategies for single-seller and multi-seller marketplaces.

Architectural overview & 422-FZ legal constraints
-------------------------------------------------
Under Russian Federal Law 422-FZ (НПД), a self-employed individual cannot sell third-party
goods or act as a payment agent collecting funds for other sellers in a single transaction.
Therefore, accepting one consolidated payment for multiple sellers requires the marketplace
operator to be a legal entity (ООО) or sole proprietor (ИП) with a separate YooKassa contract.

Supported / planned routing variants:
- **Variant A — ``SeparatePaymentsRouting`` (DEFAULT, enabled out of the box):**
  Splits the cart by seller and creates an independent payment directly in each seller's own
  YooKassa shop. Requires NO separate platform contract with YooKassa and works immediately
  for Stage 1 (a single self-employed NPD seller) as well as multi-seller expansion.
- **Variant B — ``SplitPaymentsRouting`` (DISABLED by default, future strategy):**
  Creates a single YooKassa payment with ``transfers`` (``account_id`` + ``amount`` per seller)
  and registers separate 54-FZ receipts via ``POST /v3/receipts`` with ``on_behalf_of``.
  Requires the platform owner to operate as an ИП or ООО and sign a split-payments agreement
  with YooKassa. When transitioning in the future, enable ``YOOKASSA_SPLIT_PAYMENTS_ENABLED``
  and switch ``PAYMENT_ROUTING_MODE=split``, keeping ``SeparatePaymentsRouting`` as fallback.
  Exact eligibility terms (including whether self-employed sellers can act as transfer
  recipients) must be confirmed with a YooKassa account manager.
- **Variant C — Safe Deal + Payouts (Безопасная сделка + выплаты, future architectural option):**
  Not implemented in code yet; also requires a separate platform agreement with YooKassa and
  manager confirmation regarding self-employed recipient eligibility.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, runtime_checkable

from market_base.core.tax import TaxRegime, validate_buyer_for_tax_regime
from market_base.payments.factory import get_payment_provider
from market_base.payments.protocol import (
    PaymentProvider,
    ReceiptCreateResult,
    SplitPaymentsDisabledError,
    build_idempotency_key,
)
from market_base.payments.receipts import (
    Fz54ReceiptStrategy,
    NpdIncomeRegistrar,
    NpdReceiptStrategy,
    ReceiptData,
    ReceiptItemData,
    SupplierInfo,
    get_receipt_strategy,
)
from market_base.payments.splitting import OrderSellerPart
from market_base.payments.tbank import is_tbank_multicalc_enabled

YOOKASSA_MAX_RECEIPTS_PER_PAYMENT = 50


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _is_split_payments_enabled() -> bool:
    try:
        from django.conf import settings

        if settings.configured:
            val = getattr(settings, 'YOOKASSA_SPLIT_PAYMENTS_ENABLED', None)
            if val is None:
                val = getattr(settings, 'MARKET_BASE_ENABLE_SPLIT_PAYMENTS', None)
            if val is not None:
                return bool(val)
    except Exception:
        pass
    raw = (
        os.getenv('YOOKASSA_SPLIT_PAYMENTS_ENABLED')
        or os.getenv('MARKET_BASE_ENABLE_SPLIT_PAYMENTS')
        or 'false'
    )
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


@dataclass(frozen=True)
class PaymentLinkStep:
    """Single payment step returned to the storefront / messenger bot."""

    step_number: int
    total_steps: int
    part_id: str
    seller_id: str
    seller_name: str
    amount: Decimal
    currency: str
    payment_id: str
    confirmation_url: str
    idempotency_key: str
    tax_regime: str
    receipt_required: bool
    button_text: str
    provider: str = ''


@dataclass(frozen=True)
class PaymentRoutingResult:
    """Result of creating payments for all seller parts of an order."""

    mode: str  # 'separate' | 'split'
    order_id: str
    payment_links: list[PaymentLinkStep] = field(default_factory=list)
    is_sequential: bool = False
    split_payment_id: str = ''
    transfers: list[dict[str, Any]] = field(default_factory=list)

    def build_messenger_keyboard(self, platform: str = 'telegram') -> list[list[dict[str, str]]]:
        """Build ordered inline payment buttons for Telegram or MAX Messenger.

        For multi-seller separate payments, buttons are ordered sequentially (step 1..N)
        so the customer pays each seller's sub-order in clear order.
        """
        plat = (platform or 'telegram').strip().lower()
        rows: list[list[dict[str, str]]] = []
        for step in self.payment_links:
            if plat == 'max':
                rows.append(
                    [
                        {
                            'type': 'link',
                            'text': step.button_text,
                            'url': step.confirmation_url,
                        }
                    ]
                )
            else:
                rows.append(
                    [
                        {
                            'text': step.button_text,
                            'url': step.confirmation_url,
                        }
                    ]
                )
        return rows


@runtime_checkable
class PaymentRouting(Protocol):
    """Protocol for routing an order's per-seller parts into payment provider requests."""

    def create_payments(
        self,
        order: Any,
        parts: Sequence[OrderSellerPart],
        *,
        return_url: str,
        attempt: int = 1,
        metadata: Optional[Mapping[str, str]] = None,
    ) -> PaymentRoutingResult: ...


class SeparatePaymentsRouting:
    """Variant A (DEFAULT): one independent YooKassa payment per seller part.

    Works immediately without a separate platform agreement with YooKassa and complies with
    422-FZ when the marketplace owner is self-employed (НПД):
    - Single-seller Stage 1 (one self-employed NPD seller): produces a single payment link
      with no 54-FZ receipt block.
    - Multi-seller orders: creates one payment per seller in that seller's own YooKassa shop
      and returns an ordered list of payment links for sequential checkout in Telegram / MAX.
    """

    def __init__(
        self,
        *,
        provider_resolver: Optional[Callable[[Optional[Any]], PaymentProvider]] = None,
        npd_registrar: Optional[NpdIncomeRegistrar] = None,
        vat_code_map: Optional[Mapping[str, int]] = None,
    ) -> None:
        self._provider_resolver = provider_resolver or (lambda seller: get_payment_provider(seller=seller))
        self._npd_registrar = npd_registrar
        self._vat_code_map = vat_code_map

    def create_payments(
        self,
        order: Any,
        parts: Sequence[OrderSellerPart],
        *,
        return_url: str,
        attempt: int = 1,
        metadata: Optional[Mapping[str, str]] = None,
    ) -> PaymentRoutingResult:
        if not parts:
            raise ValueError('Список частей заказа по продавцам не может быть пустым.')

        order_id = str(getattr(order, 'pk', None) or getattr(order, 'id', '') or parts[0].order_id)
        base_meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        total_steps = len(parts)

        # Pre-validate all parts and build receipts BEFORE calling any external API
        prepared: list[tuple[OrderSellerPart, Optional[ReceiptData]]] = []
        for part in parts:
            validate_buyer_for_tax_regime(part.buyer_type, part.tax_regime)
            strategy = get_receipt_strategy(
                part.tax_regime,
                npd_registrar=self._npd_registrar,
                vat_code_map=self._vat_code_map,
            )
            receipt_data = strategy.build(part)
            prepared.append((part, receipt_data))

        links: list[PaymentLinkStep] = []
        for step_number, (part, receipt_data) in enumerate(prepared, start=1):
            provider = self._provider_resolver(part.seller)
            idem_key = build_idempotency_key(order_id, part.part_id, attempt)

            part_meta = dict(base_meta)
            part_meta.update(
                {
                    'order_id': order_id,
                    'part_id': str(part.part_id),
                    'seller_id': str(part.seller_id),
                    'tax_regime': part.tax_regime.value,
                }
            )
            if part.seller_inn:
                part_meta['seller_inn'] = part.seller_inn

            if total_steps == 1:
                description = f'Заказ #{order_id}'
                button_text = f'Оплатить заказ ({part.total_amount} ₽)'
            else:
                description = f'Заказ #{order_id}, часть {step_number}/{total_steps} ({part.seller_name})'
                button_text = (
                    f'Оплатить {step_number}/{total_steps}: '
                    f'{part.seller_name} ({part.total_amount} ₽)'
                )

            part_receipt_items: list[dict[str, Any]] = []
            for it in getattr(part, 'items', []) or []:
                unit_amt = _quantize(getattr(it, 'unit_price', Decimal('0.00')))
                qty_val = getattr(it, 'quantity', 1)
                part_receipt_items.append(
                    {
                        'name': str(getattr(it, 'description', 'Товар'))[:128],
                        'quantity': qty_val,
                        'amount': str(unit_amt),
                        'sum': str(_quantize(unit_amt * Decimal(str(qty_val)))),
                        'payment_method': 'full_payment',
                        'payment_object': 'commodity',
                        'tax': 'none',
                    }
                )
            ship_amt = _quantize(getattr(part, 'shipping_amount', Decimal('0.00')))
            if ship_amt > Decimal('0.00'):
                part_receipt_items.append(
                    {
                        'name': 'Доставка',
                        'quantity': 1,
                        'amount': str(ship_amt),
                        'sum': str(ship_amt),
                        'payment_method': 'full_payment',
                        'payment_object': 'service',
                        'tax': 'none',
                    }
                )

            resolved_include_receipt = (
                True
                if receipt_data is not None
                else (None if getattr(provider, 'name', '') == 'robokassa' else False)
            )
            created = provider.create_payment(
                amount=part.total_amount,
                currency=part.currency,
                description=description[:128],
                return_url=return_url,
                metadata=part_meta,
                customer_email=part.customer_email or None,
                customer_phone=part.customer_phone or None,
                receipt_items=part_receipt_items or None,
                idempotency_key=idem_key,
                receipt=receipt_data,
                include_receipt=resolved_include_receipt,
            )

            part.payment_id = created.payment_id
            part.payment_url = created.confirmation_url
            part.idempotency_key = created.idempotency_key or idem_key
            part.attempt = attempt
            part.receipt_status = 'pending' if receipt_data is not None else 'not_required'
            resolved_provider = str(getattr(created, 'provider', '') or getattr(provider, 'name', '') or '')

            links.append(
                PaymentLinkStep(
                    step_number=step_number,
                    total_steps=total_steps,
                    part_id=str(part.part_id),
                    seller_id=str(part.seller_id),
                    seller_name=part.seller_name,
                    amount=part.total_amount,
                    currency=part.currency,
                    payment_id=created.payment_id,
                    confirmation_url=created.confirmation_url,
                    idempotency_key=part.idempotency_key,
                    tax_regime=part.tax_regime.value,
                    receipt_required=receipt_data is not None,
                    button_text=button_text,
                    provider=resolved_provider,
                )
            )

        return PaymentRoutingResult(
            mode='separate',
            order_id=order_id,
            payment_links=links,
            is_sequential=total_steps > 1,
        )


class SplitPaymentsRouting:
    """Variant B (DISABLED BY DEFAULT): YooKassa split payments (``transfers`` + ``POST /v3/receipts``).

    IMPORTANT — Legal & Contract Requirements:
    - Requires the marketplace platform to operate as a **legal entity (ООО) or sole proprietor (ИП)**
      with a separate YooKassa split-payments agreement.
    - A self-employed platform owner (НПД, 422-FZ) CANNOT use split payments because self-employed
      individuals are legally prohibited from acting as payment agents or reselling others' goods.
    - Before switching production traffic to ``SplitPaymentsRouting``, confirm exact contract
      terms with your YooKassa manager (including whether self-employed sellers are eligible as
      transfer recipients).
    - Future migration path: once upgraded to ИП/ООО with a YooKassa split contract, enable
      ``YOOKASSA_SPLIT_PAYMENTS_ENABLED=true`` and set ``PAYMENT_ROUTING_MODE=split``, keeping
      ``SeparatePaymentsRouting`` available as a fallback.

    Technical flow per YooKassa documentation:
    1. ``create_payments()`` calls ``POST /v3/payments`` with a ``transfers`` array containing
       ``account_id``, ``amount``, optional ``platform_fee_amount``, and ``description`` per seller.
    2. ``create_receipts_for_payment()`` implements YooKassa's "Payment first, receipt second"
       scenario via ``POST /v3/receipts`` with ``payment_id`` (or ``refund_id``), ``on_behalf_of``
       (seller's ``account_id``), ``type='payment'``/``'refund'``, ``send=True``, ``customer``,
       ``items``, and ``tax_system_code`` (max 50 receipts per payment).
    """

    def __init__(
        self,
        *,
        platform_provider: Optional[Any] = None,
        enabled: Optional[bool] = None,
        platform_fee_resolver: Optional[Callable[[OrderSellerPart], Optional[Decimal]]] = None,
        npd_registrar: Optional[NpdIncomeRegistrar] = None,
        vat_code_map: Optional[Mapping[str, int]] = None,
        agency_mode: bool = False,
        agent_type: str = 'commissioner',
        platform_tax_regime: Optional[TaxRegime | str] = None,
        payment_method_hint: Optional[str] = None,
    ) -> None:
        self._platform_provider = platform_provider
        self._enabled = enabled
        self._platform_fee_resolver = platform_fee_resolver
        self._npd_registrar = npd_registrar
        self._vat_code_map = vat_code_map
        self._agency_mode = bool(agency_mode)
        self._agent_type = str(agent_type or 'commissioner').strip().lower()
        self._platform_tax_regime = platform_tax_regime
        self._payment_method_hint = payment_method_hint

    @property
    def enabled(self) -> bool:
        if self._enabled is not None:
            return self._enabled
        prov = self._platform_provider
        if prov is not None and getattr(prov, 'name', '') == 'tbank':
            return is_tbank_multicalc_enabled()
        return _is_split_payments_enabled()

    @property
    def platform_provider(self) -> Any:
        return self._platform_provider or get_payment_provider()

    def _ensure_enabled(self) -> None:
        if not self.enabled:
            raise SplitPaymentsDisabledError(
                'SplitPaymentsRouting выключена по умолчанию. Для сплитования ЮKassa/Т-Кассы требуется '
                'договор площадки-юрлица (ООО) или ИП и включение флага '
                'YOOKASSA_SPLIT_PAYMENTS_ENABLED=true или TBANK_MULTICALC_ENABLED=true.'
            )

    def _seller_account_id(self, part: OrderSellerPart) -> str:
        seller = part.seller
        prov_name = str(getattr(self._platform_provider, 'name', '') or '').strip().lower()
        account_id = ''
        if prov_name == 'tbank':
            account_id = str(getattr(part, 'tbank_shop_code', '') or '').strip()
            if not account_id and seller is not None:
                account_id = str(getattr(seller, 'tbank_shop_code', '') or '').strip()
                if not account_id and hasattr(seller, 'get_payment_account'):
                    acct = seller.get_payment_account('tbank')
                    if acct is not None:
                        account_id = str(getattr(acct, 'merchant_id', '') or '').strip()
        if not account_id and seller is not None:
            if hasattr(seller, 'get_yookassa_account_id'):
                account_id = seller.get_yookassa_account_id()
            else:
                account_id = str(
                    getattr(seller, 'yookassa_account_id', '')
                    or getattr(seller, 'yookassa_shop_id', '')
                ).strip()
        if not account_id:
            raise ValueError(
                f'Для сплитования у продавца {part.seller_name!r} (id={part.seller_id}) '
                'должен быть задан account_id (tbank_shop_code / yookassa_account_id / yookassa_shop_id).'
            )
        return account_id

    def _build_agency_receipt(self, parts: Sequence[OrderSellerPart]) -> Optional[ReceiptData]:
        fz54_strategy = Fz54ReceiptStrategy(vat_code_map=self._vat_code_map)
        all_items: list[ReceiptItemData] = []
        customer: Optional[dict[str, str]] = None
        currency = parts[0].currency
        platform_tsc: Optional[int] = None
        if self._platform_tax_regime is not None:
            platform_tsc = TaxRegime.from_value(self._platform_tax_regime).tax_system_code

        for part in parts:
            part_supplier = SupplierInfo(
                name=part.seller_name,
                phone=part.seller_phone or (
                    str(getattr(part.seller, 'contact_phone', '') or '') if part.seller is not None else ''
                ),
                inn=part.seller_inn,
            )
            if part.tax_regime.requires_fz54_receipt:
                part_receipt = fz54_strategy.build(
                    part,
                    agent_type=part.agent_type or self._agent_type,
                    supplier_info=part_supplier if part_supplier.has_data else None,
                )
                if customer is None:
                    customer = part_receipt.customer
                if platform_tsc is None:
                    platform_tsc = part_receipt.tax_system_code
                all_items.extend(part_receipt.items)
            else:
                if customer is None:
                    from market_base.payments.receipts import validate_real_customer_contact

                    customer = validate_real_customer_contact(
                        part.customer_email or None,
                        part.customer_phone or None,
                    )
                for it in part.items:
                    all_items.append(
                        ReceiptItemData(
                            description=it.description[:128],
                            quantity=Decimal(str(it.quantity)),
                            unit_price=_quantize(it.unit_price),
                            currency=part.currency,
                            vat_code=1,
                            payment_subject=it.payment_subject,
                            payment_mode='full_payment',
                            agent_type=part.agent_type or self._agent_type,
                            supplier_info=part_supplier if part_supplier.has_data else None,
                        )
                    )
                if _quantize(part.shipping_amount) > Decimal('0.00'):
                    all_items.append(
                        ReceiptItemData(
                            description=(part.shipping_description or 'Доставка')[:128],
                            quantity=Decimal('1'),
                            unit_price=_quantize(part.shipping_amount),
                            currency=part.currency,
                            vat_code=1,
                            payment_subject='service',
                            payment_mode='full_payment',
                            agent_type=part.agent_type or self._agent_type,
                            supplier_info=part_supplier if part_supplier.has_data else None,
                        )
                    )

        if not all_items or customer is None:
            return None
        return ReceiptData(
            customer=customer,
            items=all_items,
            tax_system_code=platform_tsc if platform_tsc is not None else 2,
            currency=currency,
        )

    def create_payments(
        self,
        order: Any,
        parts: Sequence[OrderSellerPart],
        *,
        return_url: str,
        attempt: int = 1,
        metadata: Optional[Mapping[str, str]] = None,
    ) -> PaymentRoutingResult:
        self._ensure_enabled()
        if not parts:
            raise ValueError('Список частей заказа по продавцам не может быть пустым.')

        order_id = str(getattr(order, 'pk', None) or getattr(order, 'id', '') or parts[0].order_id)
        currency = parts[0].currency
        prov_name = str(getattr(self.platform_provider, 'name', '') or '').strip().lower()

        # Validate all receipts & transfers BEFORE calling payment provider API
        fz54_count = 0
        transfers: list[dict[str, Any]] = []
        total_amount = Decimal('0.00')

        for part in parts:
            validate_buyer_for_tax_regime(part.buyer_type, part.tax_regime)
            if part.tax_regime.requires_fz54_receipt:
                Fz54ReceiptStrategy(vat_code_map=self._vat_code_map).build(
                    part,
                    agent_type=(part.agent_type or self._agent_type) if self._agency_mode else None,
                )
                fz54_count += 1

            account_id = self._seller_account_id(part)
            transfer: dict[str, Any] = {
                'account_id': account_id,
                'amount': {
                    'value': str(_quantize(part.total_amount)),
                    'currency': part.currency,
                },
                'description': f'Заказ #{order_id} — {part.seller_name}'[:128],
            }
            if self._platform_fee_resolver is not None:
                fee = self._platform_fee_resolver(part)
                if fee is not None and _quantize(fee) > Decimal('0.00'):
                    transfer['platform_fee_amount'] = {
                        'value': str(_quantize(fee)),
                        'currency': part.currency,
                    }
            transfers.append(transfer)
            total_amount = _quantize(total_amount + part.total_amount)

        if fz54_count > YOOKASSA_MAX_RECEIPTS_PER_PAYMENT:
            raise ValueError(
                f'ЮKassa поддерживает не более {YOOKASSA_MAX_RECEIPTS_PER_PAYMENT} чеков на один платёж '
                f'(запрошено: {fz54_count}).'
            )

        agency_receipt = self._build_agency_receipt(parts) if self._agency_mode else None
        idem_key = build_idempotency_key(order_id, 'split', attempt)
        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        meta.update({'order_id': order_id, 'routing_mode': 'split'})

        split_kwargs: dict[str, Any] = {
            'amount': total_amount,
            'currency': currency,
            'description': f'Заказ #{order_id}',
            'return_url': return_url,
            'transfers': transfers,
            'metadata': meta,
            'idempotency_key': idem_key,
            'order_id': order_id,
            'attempt': attempt,
        }
        if agency_receipt is not None:
            split_kwargs['receipt'] = agency_receipt
        if self._payment_method_hint:
            split_kwargs['payment_method_hint'] = self._payment_method_hint

        created = self.platform_provider.create_split_payment(**split_kwargs)

        for part in parts:
            part.payment_id = created.payment_id
            part.payment_url = created.confirmation_url
            part.idempotency_key = created.idempotency_key or idem_key
            part.attempt = attempt
            part.receipt_status = (
                'pending'
                if (part.tax_regime.requires_fz54_receipt or agency_receipt is not None)
                else 'not_required'
            )

        step = PaymentLinkStep(
            step_number=1,
            total_steps=1,
            part_id='split',
            seller_id=','.join(str(p.seller_id) for p in parts),
            seller_name='Единый платёж (сплитование)',
            amount=total_amount,
            currency=currency,
            payment_id=created.payment_id,
            confirmation_url=created.confirmation_url,
            idempotency_key=created.idempotency_key or idem_key,
            tax_regime='mixed' if len({p.tax_regime for p in parts}) > 1 else parts[0].tax_regime.value,
            receipt_required=fz54_count > 0 or agency_receipt is not None,
            button_text=f'Оплатить заказ ({total_amount} ₽)',
            provider=str(getattr(created, 'provider', '') or prov_name),
        )

        return PaymentRoutingResult(
            mode='split',
            order_id=order_id,
            payment_links=[step],
            is_sequential=False,
            split_payment_id=created.payment_id,
            transfers=transfers,
        )

    def create_receipts_for_payment(
        self,
        *,
        payment_id: str,
        parts: Sequence[OrderSellerPart],
        receipt_type: str = 'payment',
        refund_id: Optional[str] = None,
        attempt: int = 1,
    ) -> list[ReceiptCreateResult]:
        """Issue per-seller receipts via ``POST /v3/receipts`` with ``on_behalf_of`` (YooKassa split flow)."""
        self._ensure_enabled()
        fz54_parts = [p for p in parts if p.tax_regime.requires_fz54_receipt]
        if len(fz54_parts) > YOOKASSA_MAX_RECEIPTS_PER_PAYMENT:
            raise ValueError(
                f'ЮKassa поддерживает не более {YOOKASSA_MAX_RECEIPTS_PER_PAYMENT} чеков на один платёж.'
            )

        results: list[ReceiptCreateResult] = []
        fz54_strategy = Fz54ReceiptStrategy(vat_code_map=self._vat_code_map)

        for part in parts:
            if not part.tax_regime.requires_fz54_receipt:
                # NPD seller: no 54-FZ receipt; record income / annulment via NpdReceiptStrategy
                if self._npd_registrar is not None:
                    npd_strategy = NpdReceiptStrategy(registrar=self._npd_registrar)
                    if receipt_type == 'refund':
                        npd_strategy.on_refund(part, payment_id=payment_id, receipt_id=part.receipt_id)
                        part.receipt_status = 'annulled'
                    else:
                        npd_strategy.on_payment_succeeded(part, payment_id=payment_id)
                        part.receipt_status = 'not_required'
                continue

            account_id = self._seller_account_id(part)
            receipt_data = fz54_strategy.build(
                part,
                agent_type=(part.agent_type or self._agent_type) if self._agency_mode else None,
            )
            idem_key = f'receipt:{payment_id}:{part.part_id}:{receipt_type}:{attempt}'
            created = self.platform_provider.create_receipt(
                receipt_data,
                payment_id=payment_id,
                refund_id=refund_id,
                on_behalf_of=account_id,
                receipt_type=receipt_type,
                idempotency_key=idem_key,
            )
            part.receipt_id = created.receipt_id
            part.receipt_status = 'registered' if created.status == 'succeeded' else 'pending'
            results.append(created)

        return results


def get_payment_routing(
    mode: Optional[str] = None,
    **kwargs: Any,
) -> PaymentRouting:
    """Return configured PaymentRouting strategy (defaults to ``SeparatePaymentsRouting``)."""
    resolved_mode = (mode or os.getenv('PAYMENT_ROUTING_MODE', 'separate')).strip().lower()
    if resolved_mode == 'split':
        return SplitPaymentsRouting(**kwargs)
    if resolved_mode == 'separate':
        return SeparatePaymentsRouting(**kwargs)
    raise ValueError(f'Unknown PAYMENT_ROUTING_MODE: {resolved_mode!r}')
