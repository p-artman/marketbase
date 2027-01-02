"""Multi-seller order splitting, shipping distribution, and aggregate order lifecycle helpers."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Any, Mapping, Optional, Sequence

from market_base.core.tax import (
    BuyerType,
    PaymentSubjectType,
    TaxRegime,
    VatRate,
    validate_buyer_for_tax_regime,
)
from market_base.core.types import Address, Parcel
from market_base.delivery import get_delivery_provider
from market_base.payments.receipts import NpdIncomeRegistrar, NpdReceiptStrategy

logger = logging.getLogger(__name__)


class ShippingAllocationRule(str, Enum):
    """Rule for distributing a single order shipping fee across seller parts."""

    PROPORTIONAL = 'proportional'
    WAREHOUSE_SELLER = 'warehouse_seller'


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _resolve_default_shipping_rule() -> ShippingAllocationRule:
    raw = ''
    try:
        from django.conf import settings

        if settings.configured:
            raw = str(getattr(settings, 'MARKET_BASE_SHIPPING_ALLOCATION_RULE', '') or '')
    except Exception:
        pass
    if not raw:
        raw = os.getenv('MARKET_BASE_SHIPPING_ALLOCATION_RULE', ShippingAllocationRule.PROPORTIONAL.value)
    normalized = raw.strip().lower()
    if normalized == ShippingAllocationRule.WAREHOUSE_SELLER.value:
        return ShippingAllocationRule.WAREHOUSE_SELLER
    return ShippingAllocationRule.PROPORTIONAL


@dataclass
class OrderPartItem:
    """Line item belonging to a single seller part of an order."""

    description: str
    quantity: int
    unit_price: Decimal
    vat_rate: str = VatRate.NONE.value
    payment_subject: str = PaymentSubjectType.COMMODITY.value
    weight_grams: int = 500
    product: Optional[Any] = None
    order_item: Optional[Any] = None

    @property
    def total_price(self) -> Decimal:
        return _quantize(Decimal(str(self.unit_price)) * self.quantity)


@dataclass
class OrderSellerPart:
    """Per-seller slice of an order with items, shipping share, tax metadata, and payment state."""

    order_id: str
    part_id: str
    part_index: int
    seller_id: str
    seller_name: str
    seller_inn: str
    tax_regime: TaxRegime
    default_vat_rate: str = VatRate.NONE.value
    seller: Optional[Any] = None
    seller_email: str = ''
    seller_phone: str = ''
    agent_type: str = ''
    supplier_info: Optional[Any] = None
    tbank_shop_code: str = ''
    items: list[OrderPartItem] = field(default_factory=list)
    items_amount: Decimal = Decimal('0.00')
    shipping_amount: Decimal = Decimal('0.00')
    shipping_description: str = 'Доставка'
    currency: str = 'RUB'
    warehouse: Optional[Any] = None
    warehouse_id: str = ''
    buyer_type: str = BuyerType.INDIVIDUAL.value
    customer_email: str = ''
    customer_phone: str = ''
    customer_name: str = ''
    delivery_provider: str = ''
    delivery_service_name: str = ''
    payment_id: str = ''
    payment_status: str = 'pending'
    payment_url: str = ''
    idempotency_key: str = ''
    attempt: int = 1
    receipt_status: str = 'not_required'
    receipt_id: str = ''
    cancellation_reason: str = ''
    refund_id: str = ''
    refunded_amount: Decimal = Decimal('0.00')

    @property
    def total_amount(self) -> Decimal:
        return _quantize(Decimal(str(self.items_amount)) + Decimal(str(self.shipping_amount)))

    @property
    def total_weight_grams(self) -> int:
        return sum(max(1, int(it.weight_grams)) * int(it.quantity) for it in self.items) or 500


def _extract_order_items(order: Any, items: Optional[Sequence[Any]] = None) -> list[Any]:
    if items is not None:
        return list(items)
    rel = getattr(order, 'items', None)
    if rel is None:
        return []
    if hasattr(rel, 'all'):
        return list(rel.all())
    return list(rel)


def _warehouse_key(warehouse: Any) -> Optional[str]:
    if warehouse is None:
        return None
    pk = getattr(warehouse, 'pk', None)
    if pk is not None:
        return f'pk:{pk}'
    wid = getattr(warehouse, 'id', None)
    if wid is not None:
        return f'id:{wid}'
    city = str(getattr(warehouse, 'city', '') or '').strip().lower()
    address = str(getattr(warehouse, 'address', '') or '').strip().lower()
    pvz = str(getattr(warehouse, 'pvz_code', '') or '').strip().lower()
    if city or address or pvz:
        return f'loc:{city}|{address}|{pvz}'
    return None


def _distribute_shipping_proportional(
    total_shipping: Decimal,
    parts: list[OrderSellerPart],
) -> None:
    """Distribute shipping proportionally using exact Decimal rounding with zero lost kopecks."""
    shipping = _quantize(total_shipping)
    if shipping <= Decimal('0.00') or not parts:
        for part in parts:
            part.shipping_amount = Decimal('0.00')
        return

    total_items = sum((part.items_amount for part in parts), Decimal('0.00'))
    if total_items <= Decimal('0.00'):
        parts[0].shipping_amount = shipping
        for part in parts[1:]:
            part.shipping_amount = Decimal('0.00')
        return

    allocated = Decimal('0.00')
    for part in parts:
        share = _quantize(shipping * part.items_amount / total_items)
        part.shipping_amount = share
        allocated += share

    diff = _quantize(shipping - allocated)
    if diff != Decimal('0.00'):
        # Apply rounding remainder (usually +-0.01) to the part with the largest items_amount
        target = max(parts, key=lambda p: (p.items_amount, p.part_index))
        target.shipping_amount = _quantize(target.shipping_amount + diff)


def _quote_separate_warehouse_shipping(
    order: Any,
    parts: list[OrderSellerPart],
    *,
    delivery_provider: Optional[Any] = None,
    per_seller_shipping: Optional[Mapping[str, Decimal | str | int | float]] = None,
) -> bool:
    """Quote independent shipping for each seller part when warehouses differ across sellers."""
    per_seller = per_seller_shipping or {}
    to_city = str(getattr(order, 'shipping_city', '') or '').strip()
    to_address_line = str(getattr(order, 'shipping_address', '') or '').strip()
    to_postal = str(getattr(order, 'shipping_postal_code', '') or '').strip()
    preferred_rate_id = str(getattr(order, 'delivery_rate_id', '') or '').strip()
    provider_name = str(getattr(order, 'delivery_provider', '') or '').strip() or None

    provider = delivery_provider
    quoted_all = True

    for part in parts:
        if part.seller_id in per_seller:
            part.shipping_amount = _quantize(per_seller[part.seller_id])
            continue

        wh = part.warehouse
        if wh is None or (not to_city and not to_address_line):
            quoted_all = False
            continue

        if provider is None:
            try:
                provider = get_delivery_provider(provider_name)
            except Exception as exc:
                logger.warning('Cannot resolve delivery provider for multi-warehouse split: %s', exc)
                quoted_all = False
                continue

        from_addr = Address(
            city=str(getattr(wh, 'city', '') or 'Москва'),
            address_line=str(getattr(wh, 'address', '') or getattr(wh, 'name', 'Склад')),
            postal_code=str(getattr(wh, 'postal_code', '') or ''),
        )
        to_addr = Address(
            city=to_city or to_address_line,
            address_line=to_address_line or to_city,
            postal_code=to_postal,
        )
        rates = provider.calculate_rates(
            from_address=from_addr,
            to_address=to_addr,
            parcels=[Parcel(weight_grams=part.total_weight_grams)],
        )
        if not rates:
            quoted_all = False
            continue

        chosen = next((r for r in rates if r.rate_id == preferred_rate_id), None)
        if chosen is None:
            chosen = min(rates, key=lambda r: Decimal(str(r.price)))

        part.shipping_amount = _quantize(chosen.price)
        part.delivery_provider = chosen.provider
        part.delivery_service_name = chosen.service_name
        part.shipping_description = f'Доставка ({chosen.service_name})'[:128]

    return quoted_all


def split_order_by_seller(
    order: Any,
    *,
    items: Optional[Sequence[Any]] = None,
    shipping_rule: Optional[ShippingAllocationRule | str] = None,
    shipping_warehouse: Optional[Any] = None,
    shipping_warehouse_seller_id: Optional[str] = None,
    delivery_provider: Optional[Any] = None,
    per_seller_shipping: Optional[Mapping[str, Decimal | str | int | float]] = None,
    sellers_by_id: Optional[Mapping[str, Any]] = None,
    default_tax_regime: TaxRegime = TaxRegime.NPD,
) -> list[OrderSellerPart]:
    """Split an order into per-seller payment parts with items, tax snapshots, and shipping.

    Works seamlessly for Stage 1 (single self-employed NPD seller — returns a 1-element list
    with 100% of items and shipping) as well as multi-seller carts mixing NPD, IE, and LLC.

    Shipping distribution rules:
    - If different sellers ship from different warehouses, each part receives its own shipping
      cost (from ``per_seller_shipping`` or quoted via ``DeliveryProvider`` using each seller's
      ``AbstractWarehouse``).
    - If a single shipping charge applies:
      - ``warehouse_seller``: allocates the full shipping cost to the seller owning the shipping
        warehouse.
      - ``proportional``: splits shipping proportionally to each part's items subtotal using
        exact ``Decimal`` rounding so the sum equals ``order.shipping_cost`` to the kopeck.
    """
    raw_items = _extract_order_items(order, items=items)
    if not raw_items:
        return []

    order_id = str(getattr(order, 'pk', None) or getattr(order, 'id', '') or '0')
    buyer_type = str(getattr(order, 'buyer_type', BuyerType.INDIVIDUAL.value) or BuyerType.INDIVIDUAL.value)
    customer_email = str(getattr(order, 'customer_email', '') or '').strip()
    customer_phone = str(getattr(order, 'customer_phone', '') or '').strip()
    customer_name = str(getattr(order, 'customer_name', '') or '').strip()
    shipping_service_name = str(getattr(order, 'delivery_service_name', '') or '').strip()
    default_shipping_desc = f'Доставка ({shipping_service_name})' if shipping_service_name else 'Доставка'
    sellers_lookup = dict(sellers_by_id or {})

    grouped: dict[str, OrderSellerPart] = {}

    for idx, order_item in enumerate(raw_items, start=1):
        product = getattr(order_item, 'product', None)
        seller = None
        if product is not None:
            seller = product.get_seller() if hasattr(product, 'get_seller') else getattr(product, 'seller', None)

        snap_seller_id = str(getattr(order_item, 'seller_id', '') or '').strip()
        if not snap_seller_id and seller is not None:
            spk = getattr(seller, 'pk', None)
            snap_seller_id = str(spk) if spk is not None else str(getattr(seller, 'id', '') or '')
        if not snap_seller_id:
            snap_seller_id = 'default'

        if seller is None and snap_seller_id in sellers_lookup:
            seller = sellers_lookup[snap_seller_id]

        snap_tax_regime = str(getattr(order_item, 'tax_regime', '') or '').strip()
        if not snap_tax_regime and seller is not None:
            snap_tax_regime = str(getattr(seller, 'tax_regime', '') or '').strip()
        regime = TaxRegime.from_value(snap_tax_regime) if snap_tax_regime else default_tax_regime

        validate_buyer_for_tax_regime(buyer_type, regime)

        snap_inn = str(getattr(order_item, 'seller_inn', '') or '').strip()
        if not snap_inn and seller is not None:
            snap_inn = str(getattr(seller, 'inn', '') or '').strip()

        snap_seller_name = str(getattr(order_item, 'seller_name', '') or '').strip()
        if not snap_seller_name and seller is not None:
            snap_seller_name = str(getattr(seller, 'name', '') or '').strip()

        default_vat = (
            str(getattr(seller, 'default_vat_rate', '') or '').strip()
            if seller is not None
            else VatRate.NONE.value
        ) or VatRate.NONE.value

        item_vat = str(getattr(order_item, 'vat_rate', '') or '').strip()
        if not item_vat and product is not None and hasattr(product, 'get_effective_vat_rate'):
            item_vat = product.get_effective_vat_rate()
        if not item_vat:
            item_vat = default_vat

        item_subject = str(
            getattr(order_item, 'payment_subject', '')
            or (getattr(product, 'payment_subject', '') if product is not None else '')
            or PaymentSubjectType.COMMODITY.value
        ).strip()

        item_desc = (
            str(getattr(order_item, 'description', '') or '').strip()
            or (str(getattr(product, 'name', '') or '').strip() if product is not None else '')
            or f'Товар #{idx}'
        )
        quantity = int(getattr(order_item, 'quantity', 1))
        unit_price = _quantize(getattr(order_item, 'price', Decimal('0.00')))
        weight_grams = int(getattr(product, 'weight_grams', 500) if product is not None else 500)

        warehouse = (
            getattr(product, 'warehouse', None)
            if product is not None
            else None
        ) or (getattr(seller, 'warehouse', None) if seller is not None else None)

        if snap_seller_id not in grouped:
            part_index = len(grouped) + 1
            grouped[snap_seller_id] = OrderSellerPart(
                order_id=order_id,
                part_id=snap_seller_id if snap_seller_id != 'default' else str(part_index),
                part_index=part_index,
                seller_id=snap_seller_id,
                seller_name=snap_seller_name or f'Продавец #{part_index}',
                seller_inn=snap_inn,
                tax_regime=regime,
                default_vat_rate=default_vat,
                seller=seller,
                seller_email=str(getattr(seller, 'email', '') or '') if seller is not None else '',
                seller_phone=str(getattr(seller, 'contact_phone', '') or getattr(seller, 'phone', '') or '') if seller is not None else '',
                tbank_shop_code=str(getattr(seller, 'tbank_shop_code', '') or '') if seller is not None else '',
                shipping_description=default_shipping_desc,
                warehouse=warehouse,
                warehouse_id=str(getattr(warehouse, 'pk', '') or getattr(warehouse, 'id', '') or '') if warehouse is not None else '',
                buyer_type=buyer_type,
                customer_email=customer_email,
                customer_phone=customer_phone,
                customer_name=customer_name,
                delivery_provider=str(getattr(order, 'delivery_provider', '') or ''),
                delivery_service_name=shipping_service_name,
                receipt_status='pending' if regime.requires_fz54_receipt else 'not_required',
            )

        part = grouped[snap_seller_id]
        if part.warehouse is None and warehouse is not None:
            part.warehouse = warehouse
            part.warehouse_id = str(getattr(warehouse, 'pk', '') or getattr(warehouse, 'id', '') or '')

        part_item = OrderPartItem(
            description=item_desc,
            quantity=quantity,
            unit_price=unit_price,
            vat_rate=item_vat,
            payment_subject=item_subject,
            weight_grams=weight_grams,
            product=product,
            order_item=order_item,
        )
        part.items.append(part_item)
        part.items_amount = _quantize(part.items_amount + part_item.total_price)

    parts = list(grouped.values())

    # Shipping allocation
    shipping_cost = _quantize(getattr(order, 'shipping_cost', Decimal('0.00')))
    distinct_wh_keys = {k for k in (_warehouse_key(p.warehouse) for p in parts) if k is not None}

    if len(parts) > 1 and (len(distinct_wh_keys) > 1 or (per_seller_shipping and len(per_seller_shipping) > 1)):
        quoted = _quote_separate_warehouse_shipping(
            order,
            parts,
            delivery_provider=delivery_provider,
            per_seller_shipping=per_seller_shipping,
        )
        if not quoted and shipping_cost > Decimal('0.00'):
            # Fallback if some parts lacked warehouse or address for live quote
            unquoted = [p for p in parts if p.shipping_amount == Decimal('0.00')]
            if len(unquoted) == len(parts):
                _distribute_shipping_proportional(shipping_cost, parts)
    elif len(parts) == 1:
        parts[0].shipping_amount = shipping_cost
    else:
        rule = (
            ShippingAllocationRule(shipping_rule)
            if shipping_rule is not None
            else _resolve_default_shipping_rule()
        )
        if rule == ShippingAllocationRule.WAREHOUSE_SELLER:
            target_part = _resolve_warehouse_owner_part(
                parts,
                shipping_warehouse=shipping_warehouse,
                shipping_warehouse_seller_id=shipping_warehouse_seller_id,
            )
            for part in parts:
                part.shipping_amount = shipping_cost if part is target_part else Decimal('0.00')
        else:
            _distribute_shipping_proportional(shipping_cost, parts)

    return parts


def _resolve_warehouse_owner_part(
    parts: list[OrderSellerPart],
    *,
    shipping_warehouse: Optional[Any] = None,
    shipping_warehouse_seller_id: Optional[str] = None,
) -> OrderSellerPart:
    if shipping_warehouse_seller_id is not None:
        target_id = str(shipping_warehouse_seller_id)
        for part in parts:
            if part.seller_id == target_id:
                return part

    if shipping_warehouse is not None:
        wh_seller = getattr(shipping_warehouse, 'seller', None)
        wh_seller_id = getattr(shipping_warehouse, 'seller_id', None)
        if wh_seller is not None and wh_seller_id is None:
            wh_seller_id = getattr(wh_seller, 'pk', None) or getattr(wh_seller, 'id', None)
        if wh_seller_id is not None:
            for part in parts:
                if part.seller_id == str(wh_seller_id):
                    return part

        target_key = _warehouse_key(shipping_warehouse)
        if target_key is not None:
            for part in parts:
                if _warehouse_key(part.warehouse) == target_key:
                    return part

    return parts[0]


def compute_order_status_from_parts(parts: Sequence[Any]) -> tuple[str, str]:
    """Compute aggregate ``(order_status, payment_status)`` from seller payment parts.

    Rules:
    - ``paid`` ONLY when ALL parts are ``succeeded``.
    - ``partially_paid`` when at least one part is ``succeeded`` and others are not yet paid.
    - ``refunded`` when ALL parts are ``refunded``; ``partially_refunded`` when some are refunded.
    - ``cancelled`` when ALL parts are ``canceled``/``cancelled``.
    - ``pending`` otherwise.
    """
    if not parts:
        return ('pending', 'pending')

    statuses = [str(getattr(part, 'payment_status', 'pending') or 'pending').lower() for part in parts]
    normalized = ['canceled' if s == 'cancelled' else s for s in statuses]

    if all(s == 'succeeded' for s in normalized):
        return ('paid', 'succeeded')
    if all(s == 'refunded' for s in normalized):
        return ('refunded', 'refunded')
    if all(s == 'canceled' for s in normalized):
        return ('cancelled', 'canceled')
    if any(s == 'refunded' for s in normalized):
        return ('partially_refunded', 'partially_refunded')
    if any(s == 'succeeded' for s in normalized):
        return ('partially_paid', 'partially_paid')
    if any(s == 'waiting_for_capture' for s in normalized):
        return ('pending', 'waiting_for_capture')
    return ('pending', 'pending')


def update_order_status_from_parts(order: Any, parts: Sequence[Any], *, save: bool = True) -> str:
    """Apply aggregated part statuses onto ``order`` and optionally persist."""
    order_status, payment_status = compute_order_status_from_parts(parts)
    order.status = order_status
    order.payment_status = payment_status
    if save and hasattr(order, 'save') and getattr(order, 'pk', None) is not None:
        order.save(update_fields=['status', 'payment_status', 'updated_at'])
    return order_status


def cancel_order_part(
    order: Any,
    part: Any,
    parts: Sequence[Any],
    *,
    provider: Optional[Any] = None,
    reason: str = '',
    save: bool = True,
) -> str:
    """Cancel a single seller payment part and recalculate aggregate order status."""
    if provider is not None and getattr(part, 'payment_id', '') and hasattr(provider, 'cancel_payment'):
        provider.cancel_payment(part.payment_id, reason=reason)
    part.payment_status = 'canceled'
    if hasattr(part, 'cancellation_reason'):
        part.cancellation_reason = reason
    if save and hasattr(part, 'save') and getattr(part, 'pk', None) is not None:
        part.save()
    return update_order_status_from_parts(order, parts, save=save)


def refund_order_part(
    order: Any,
    part: Any,
    parts: Sequence[Any],
    *,
    provider: Optional[Any] = None,
    amount: Optional[Decimal | str] = None,
    reason: str = '',
    npd_registrar: Optional[NpdIncomeRegistrar] = None,
    save: bool = True,
) -> str:
    """Refund a single seller payment part, annul NPD income record if applicable, and update order status."""
    refund_amount = _quantize(
        amount if amount is not None else getattr(part, 'total_amount', getattr(part, 'amount', Decimal('0.00')))
    )
    payment_id = str(getattr(part, 'payment_id', '') or '')

    if provider is not None and payment_id and hasattr(provider, 'create_refund'):
        res = provider.create_refund(
            payment_id=payment_id,
            amount=refund_amount,
            currency=str(getattr(part, 'currency', 'RUB') or 'RUB'),
            description=reason or f'Возврат по заказу #{getattr(order, "id", "")}',
        )
        if hasattr(part, 'refund_id'):
            part.refund_id = res.refund_id

    part.payment_status = 'refunded'
    if hasattr(part, 'refunded_amount'):
        part.refunded_amount = refund_amount

    regime = TaxRegime.from_value(getattr(part, 'tax_regime', TaxRegime.NPD.value))
    if regime == TaxRegime.NPD and npd_registrar is not None and payment_id:
        strategy = NpdReceiptStrategy(registrar=npd_registrar)
        strategy.on_refund(
            part,
            payment_id=payment_id,
            receipt_id=str(getattr(part, 'receipt_id', '') or ''),
            reason=reason or 'Возврат платежа покупателю',
        )
        if hasattr(part, 'receipt_status'):
            part.receipt_status = 'annulled'

    if save and hasattr(part, 'save') and getattr(part, 'pk', None) is not None:
        part.save()

    return update_order_status_from_parts(order, parts, save=save)
