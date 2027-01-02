"""Reusable generic views and API endpoints for delivery, payments and messengers."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any, Optional, Type

from django.conf import settings
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from market_base.core.types import Address, Parcel
from market_base.delivery import get_delivery_provider
from market_base.messengers import (
    MaxAuthError,
    TelegramAuthError,
    get_messenger_platform,
)
from market_base.notifications import OrderEmailPayload, get_email_notifier
from market_base.payments import (
    NpdIncomeRegistrar,
    NpdReceiptStrategy,
    WebhookVerificationError,
    get_payment_provider,
    update_order_status_from_parts,
)
from market_base.core.tax import TaxRegime

logger = logging.getLogger(__name__)


def sender_address() -> Address:
    return Address(
        city=getattr(settings, 'DELIVERY_FROM_CITY', 'Москва'),
        address_line=getattr(settings, 'DELIVERY_FROM_ADDRESS', 'Склад'),
        postal_code=getattr(settings, 'DELIVERY_FROM_POSTAL', '101000'),
    )


@require_POST
def quote_delivery(request: HttpRequest) -> JsonResponse:
    """Calculate shipping tariffs via the active DeliveryProvider."""
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    city = (data.get('city') or '').strip()
    address_line = (data.get('address') or '').strip()
    postal_code = (data.get('postal_code') or '').strip()
    country_code = (data.get('country_code') or data.get('country') or 'RU').strip().upper()
    pvz_code = (data.get('pvz_code') or '').strip()
    is_pvz = bool(data.get('is_pvz') or pvz_code)
    if not city and not address_line:
        return JsonResponse({'error': 'city or address is required'}, status=400)

    try:
        raw_weight = data.get('weight_grams')
        weight_grams = 500 if raw_weight in (None, '') else int(raw_weight)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'weight_grams must be an integer'}, status=400)
    if not (1 <= weight_grams <= 500_000):
        return JsonResponse({'error': 'weight_grams must be between 1 and 500000'}, status=400)
    declared_value = None
    if data.get('declared_value') not in (None, ''):
        try:
            declared_value = Decimal(str(data.get('declared_value')))
        except Exception:
            return JsonResponse({'error': 'declared_value must be numeric'}, status=400)
    is_fragile = bool(data.get('is_fragile'))
    to_addr = Address(
        city=city,
        address_line=address_line,
        postal_code=postal_code,
        country_code=country_code,
        pvz_code=pvz_code,
        is_pvz=is_pvz,
    )
    provider = get_delivery_provider()
    try:
        rates = provider.calculate_rates(
            from_address=sender_address(),
            to_address=to_addr,
            parcels=[
                Parcel(
                    weight_grams=weight_grams,
                    declared_value=declared_value,
                    is_fragile=is_fragile,
                )
            ],
        )
    except Exception:
        logger.exception('Delivery calculation failed')
        return JsonResponse({'error': 'Delivery calculation unavailable'}, status=502)

    return JsonResponse(
        {
            'rates': [
                {
                    'rate_id': r.rate_id,
                    'provider': r.provider,
                    'service_name': r.service_name,
                    'price': str(r.price),
                    'currency': r.currency,
                    'min_days': r.min_days,
                    'max_days': r.max_days,
                }
                for r in rates
            ]
        }
    )


@require_GET
def autocomplete_delivery_city(request: HttpRequest) -> JsonResponse:
    """Autocomplete cities via the active DeliveryProvider."""
    q = (request.GET.get('q') or '').strip()
    country_code = (request.GET.get('country_code') or request.GET.get('country') or 'RU').strip().upper()
    provider = get_delivery_provider()
    cities = provider.autocomplete_cities(q, country_code=country_code)
    return JsonResponse({'cities': cities})


@require_GET
def delivery_pickup_points(request: HttpRequest) -> JsonResponse:
    """Return pickup points (ПВЗ) for a city via active DeliveryProvider."""
    city = (request.GET.get('city') or '').strip()
    country_code = (request.GET.get('country_code') or request.GET.get('country') or 'RU').strip().upper()
    provider = get_delivery_provider()
    points = provider.get_pickup_points(city, country_code=country_code)
    return JsonResponse({'pickup_points': points})


@csrf_exempt
@require_POST
def bind_messenger(request: HttpRequest) -> JsonResponse:
    """Bind WebApp initData (Telegram or MAX) to Django session."""
    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        data = {}

    max_init = (
        request.headers.get('X-Max-Init-Data')
        or data.get('max_init_data')
        or ''
    )
    tg_init = (
        request.headers.get('X-Telegram-Init-Data')
        or data.get('init_data')
        or data.get('telegram_init_data')
        or ''
    )
    raw_platform = (
        data.get('messenger_platform')
        or request.headers.get('X-Messenger-Platform')
        or ''
    ).strip().lower()

    if max_init or raw_platform == 'max' or 'WebAppData=' in tg_init:
        platform_name = 'max'
        init_data = max_init or tg_init
    elif raw_platform == 'telegram' or tg_init:
        platform_name = 'telegram'
        init_data = tg_init
    else:
        platform_name = 'telegram'
        init_data = ''

    if not init_data:
        return JsonResponse({'status': 'error', 'detail': 'Missing init_data'}, status=400)

    try:
        platform = get_messenger_platform(platform_name)
        user = platform.validate_init_data(init_data)
        previous = request.session.get('bsl_messenger_user') or {}
        same_user = (
            previous.get('messenger_platform') == user.platform
            and str(previous.get('telegram_user_id') or '') == str(user.user_id)
        )
        if not same_user:
            if hasattr(request.session, 'cycle_key'):
                request.session.cycle_key()
            request.session.pop('bsl_messenger_cart_loaded', None)
        request.session['bsl_messenger_user'] = {
            'messenger_platform': user.platform,
            'telegram_user_id': user.user_id,
            'telegram_username': user.username,
            'telegram_first_name': user.first_name,
            'telegram_last_name': user.last_name,
            'language_code': user.language_code,
        }
        request.session.modified = True
        return JsonResponse({'status': 'ok', 'user_id': user.user_id, 'platform': user.platform})
    except (TelegramAuthError, MaxAuthError):
        return JsonResponse({'status': 'error', 'detail': 'Invalid init_data'}, status=401)
    except ValueError:
        return JsonResponse({'status': 'error', 'detail': 'Invalid messenger request'}, status=400)


@csrf_exempt
@require_POST
def yookassa_webhook_handler(
    request: HttpRequest,
    order_model: Type[Any],
    *,
    order_payment_model: Optional[Type[Any]] = None,
    seller: Optional[Any] = None,
    npd_registrar: Optional[NpdIncomeRegistrar] = None,
) -> JsonResponse:
    """Process incoming YooKassa payment notifications and update order / sub-order status."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'invalid json'}, status=400)

    # Resolve per-seller provider when seller is not explicitly passed
    raw_obj = payload.get('object') if isinstance(payload, dict) else {}
    raw_pid = ''
    if isinstance(raw_obj, dict):
        raw_pid = str(raw_obj.get('payment_id') or raw_obj.get('id') or '').strip()

    part = None
    if order_payment_model is not None and raw_pid:
        part = order_payment_model.objects.filter(payment_id=raw_pid).first()

    resolved_seller = seller
    if resolved_seller is None and part is not None:
        candidate = getattr(part, 'seller', None) or getattr(part, 'legal_seller', None)
        if candidate is not None and str(getattr(candidate, 'yookassa_shop_id', '') or '').strip():
            resolved_seller = candidate

    provider = get_payment_provider(seller=resolved_seller)
    headers = dict(request.headers)
    remote_addr = request.META.get('REMOTE_ADDR', '')
    try:
        if hasattr(provider, 'verify_sender_ip'):
            event = provider.parse_webhook(payload, headers=headers, remote_addr=remote_addr)
        else:
            event = provider.parse_webhook(payload, headers=headers)
    except WebhookVerificationError as exc:
        logger.warning('Rejected YooKassa webhook: %s', exc)
        return JsonResponse({'status': 'rejected'}, status=403)

    if order_payment_model is not None and event.payment_id:
        with transaction.atomic():
            locked_part = (
                order_payment_model.objects.select_for_update()
                .filter(payment_id=event.payment_id)
                .first()
            )
            if locked_part is not None:
                order_to_notify = _apply_webhook_to_order_part(
                    locked_part,
                    event,
                    npd_registrar=npd_registrar,
                    defer_notify=True,
                )
            else:
                order_to_notify = None
        if locked_part is not None:
            if order_to_notify is not None:
                notify_order_paid(order_to_notify)
            return JsonResponse({'status': 'ok'})

    if event.payment_id:
        order_to_notify = None
        with transaction.atomic():
            order = order_model.objects.select_for_update().filter(payment_id=event.payment_id).first()
            if order:
                prev_status = order.payment_status
                if event.status == 'success':
                    order.payment_status = 'succeeded'
                    if order.status in ('pending', 'partially_paid'):
                        order.status = 'paid'
                    order.save()
                    if prev_status != 'succeeded':
                        order_to_notify = order
                elif event.status == 'waiting_for_capture':
                    order.payment_status = 'waiting_for_capture'
                    order.save()
                elif event.status == 'canceled':
                    order.payment_status = 'canceled'
                    order.status = 'cancelled'
                    order.save()
                elif event.status == 'refunded':
                    order.payment_status = 'refunded'
                    order.status = 'refunded'
                    order.save()
        if order_to_notify is not None:
            notify_order_paid(order_to_notify)

    return JsonResponse({'status': 'ok'})


def _apply_webhook_to_order_part(
    part: Any,
    event: Any,
    *,
    npd_registrar: Optional[NpdIncomeRegistrar] = None,
    defer_notify: bool = False,
) -> Optional[Any]:
    """Apply verified webhook event to a per-seller OrderPayment part and parent order."""
    order = getattr(part, 'order', None)
    if order is not None and hasattr(order.__class__, 'objects') and getattr(order, 'pk', None) is not None:
        order = order.__class__.objects.select_for_update().filter(pk=order.pk).first() or order
    prev_part_status = getattr(part, 'payment_status', '')
    prev_order_status = getattr(order, 'status', '') if order is not None else ''
    regime = TaxRegime.from_value(getattr(part, 'tax_regime', TaxRegime.NPD.value))

    if event.status == 'success':
        part.payment_status = 'succeeded'
        if regime == TaxRegime.NPD and npd_registrar is not None and prev_part_status != 'succeeded':
            NpdReceiptStrategy(registrar=npd_registrar).on_payment_succeeded(
                part,
                payment_id=event.payment_id,
            )
            part.receipt_status = 'not_required'
        elif regime.requires_fz54_receipt:
            part.receipt_status = 'registered'
        part.save()
    elif event.status == 'waiting_for_capture':
        part.payment_status = 'waiting_for_capture'
        part.save()
    elif event.status == 'canceled':
        part.payment_status = 'canceled'
        part.cancellation_reason = event.cancellation_reason
        part.save()
    elif event.status == 'refunded':
        part.payment_status = 'refunded'
        part.refund_id = event.refund_id
        if event.amount:
            part.refunded_amount = Decimal(str(event.amount))
        if regime == TaxRegime.NPD and npd_registrar is not None and prev_part_status != 'refunded':
            NpdReceiptStrategy(registrar=npd_registrar).on_refund(
                part,
                payment_id=event.payment_id,
                receipt_id=getattr(part, 'receipt_id', ''),
            )
            part.receipt_status = 'annulled'
        part.save()

    notify_target = None
    if order is not None:
        rel = getattr(order, 'payments', None) or getattr(order, 'order_payments', None)
        if rel is not None:
            new_status = update_order_status_from_parts(order, list(rel.all()), save=True)
            if new_status == 'paid' and prev_order_status != 'paid':
                if defer_notify:
                    notify_target = order
                else:
                    notify_order_paid(order)
    return notify_target


def notify_order_paid(order: Any) -> None:
    """Send notifications via messenger bot and customer email."""
    # Email confirmation
    if getattr(order, 'customer_email', None):
        try:
            notifier = get_email_notifier()
            notifier.send_payment_receipt(
                OrderEmailPayload(
                    to_email=order.customer_email,
                    order_id=str(order.id),
                    customer_name=order.customer_name,
                    total_amount=order.total_amount,
                    payment_status='succeeded',
                    shipping_address=order.shipping_address,
                    tracking_number=getattr(order, 'tracking_number', ''),
                ),
                payment_id=getattr(order, 'payment_id', ''),
            )
        except Exception as e:
            logger.warning('Failed to send order email: %s', e)

    # Messenger message (skip for plain web checkouts)
    user_id = getattr(order, 'telegram_user_id', None)
    platform_name = str(getattr(order, 'messenger_platform', '') or '').strip().lower()
    if user_id and platform_name != 'web':
        try:
            platform = get_messenger_platform(platform_name or None)
            text = (
                f'✅ Оплата по заказу #{order.id} успешно получена!\n'
                f'Сумма: {order.total_amount} RUB\n\n'
                f'Детали доставки и статус доступны на странице заказа. '
                f'Мы начинаем сборку вашего заказа.'
            )
            platform.notify_user(str(user_id), text)
        except Exception as e:
            logger.warning('Failed to send messenger notification: %s', e)
