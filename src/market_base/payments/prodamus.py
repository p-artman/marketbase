"""Optional Prodamus payment adapter for foreign Visa/Mastercard cards (BY / abroad).

Disabled by default behind ``PRODAMUS_ENABLED=false``. Uses canonical Prodamus
HMAC-SHA256 signing (recursive stringification, recursive sorted keys, compact JSON
with escaped forward slashes ``\\/``) and constant-time ``Sign`` verification.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from urllib.parse import urlencode

from market_base.payments.protocol import (
    PaymentCreateResult,
    PaymentError,
    PaymentStatus,
    WebhookEvent,
    WebhookVerificationError,
    build_idempotency_key,
)


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def is_prodamus_enabled() -> bool:
    """Return True when the optional Prodamus adapter is enabled in settings or env."""
    try:
        from django.conf import settings

        if settings.configured and hasattr(settings, 'PRODAMUS_ENABLED'):
            return bool(getattr(settings, 'PRODAMUS_ENABLED'))
    except Exception:
        pass
    return os.getenv('PRODAMUS_ENABLED', 'false').strip().lower() in ('1', 'true', 'yes', 'on')


def _canonicalize_for_sign(value: Any) -> Any:
    """Recursively stringify scalar values and sort mapping keys (Prodamus spec)."""
    if isinstance(value, Mapping):
        return {
            str(k): _canonicalize_for_sign(v)
            for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonicalize_for_sign(item) for item in value]
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def _serialize_prodamus_payload(data: Mapping[str, Any]) -> str:
    canonical = _canonicalize_for_sign(data)
    dumped = json.dumps(canonical, ensure_ascii=False, separators=(',', ':'))
    return dumped.replace('/', '\\/')


class ProdamusProvider:
    """Protocol-compliant Prodamus payment provider adapter (disabled by default)."""

    name = 'prodamus'

    def __init__(
        self,
        shop_url: Optional[str] = None,
        secret_key: Optional[str] = None,
        *,
        enabled: Optional[bool] = None,
        sys_code: Optional[str] = None,
        timeout: int = 15,
    ) -> None:
        self.shop_url = (
            shop_url if shop_url is not None else os.getenv('PRODAMUS_SHOP_URL', '')
        ).strip().rstrip('/')
        self.secret_key = (
            secret_key if secret_key is not None else os.getenv('PRODAMUS_SECRET_KEY', '')
        ).strip()
        self.enabled = is_prodamus_enabled() if enabled is None else bool(enabled)
        self.sys_code = (
            sys_code if sys_code is not None else os.getenv('PRODAMUS_SYS_CODE', '')
        ).strip()
        self.timeout = int(timeout)
        if self.enabled and (not self.shop_url or not self.secret_key):
            raise ValueError('PRODAMUS_SHOP_URL and PRODAMUS_SECRET_KEY are required when Prodamus is enabled.')

    def compute_signature(self, data: Mapping[str, Any]) -> str:
        """Compute canonical Prodamus HMAC-SHA256 hex signature."""
        if not self.secret_key:
            raise PaymentError('PRODAMUS_SECRET_KEY is required to compute Prodamus signature.')
        serialized = _serialize_prodamus_payload(data)
        return hmac.new(
            self.secret_key.encode('utf-8'),
            serialized.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()

    def create_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str = '',
        metadata: Optional[Mapping[str, str]] = None,
        customer_email: Optional[str] = None,
        customer_phone: Optional[str] = None,
        receipt_items: Optional[list[dict[str, Any]]] = None,
        idempotency_key: Optional[str] = None,
        transfers: Optional[list[Any]] = None,
        payment_method_hint: Optional[str] = None,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del transfers, payment_method_hint, kwargs
        if not self.enabled:
            raise PaymentError(
                'ProdamusProvider is disabled by default. Set PRODAMUS_ENABLED=true to activate.'
            )
        if not self.shop_url or not self.secret_key:
            raise PaymentError('PRODAMUS_SHOP_URL and PRODAMUS_SECRET_KEY are required.')

        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        order_id = str(meta.get('order_id') or idempotency_key or 'order').strip()
        part_id = str(meta.get('part_id') or '1').strip()
        quantized_amount = _quantize(amount)

        products: list[dict[str, str]] = []
        if receipt_items:
            for item in receipt_items:
                qty = item.get('quantity', 1)
                price_val = item.get('price') if item.get('price') is not None else item.get('amount')
                if isinstance(price_val, Mapping):
                    price_val = price_val.get('value', quantized_amount)
                if price_val is None:
                    price_val = item.get('sum', quantized_amount)
                products.append(
                    {
                        'name': str(item.get('name') or item.get('description') or description)[:128],
                        'price': str(_quantize(price_val)),
                        'quantity': str(qty),
                    }
                )
        else:
            products.append(
                {
                    'name': (description or f'Заказ #{order_id}')[:128],
                    'price': str(quantized_amount),
                    'quantity': '1',
                }
            )

        sign_payload: dict[str, Any] = {
            'do': 'link',
            'order_id': order_id,
            'currency': (currency or 'RUB').lower(),
            'products': products,
        }
        if customer_email:
            sign_payload['customer_email'] = customer_email.strip()
        if customer_phone:
            sign_payload['customer_phone'] = customer_phone.strip()
        if return_url:
            sign_payload['urlReturn'] = return_url.strip()
        if self.sys_code:
            sign_payload['sys'] = self.sys_code

        signature = self.compute_signature(sign_payload)
        query_pairs: list[tuple[str, str]] = [
            ('do', 'link'),
            ('order_id', order_id),
            ('currency', (currency or 'RUB').lower()),
        ]
        if customer_email:
            query_pairs.append(('customer_email', customer_email.strip()))
        if customer_phone:
            query_pairs.append(('customer_phone', customer_phone.strip()))
        if return_url:
            query_pairs.append(('urlReturn', return_url.strip()))
        if self.sys_code:
            query_pairs.append(('sys', self.sys_code))
        for idx, prod in enumerate(products):
            query_pairs.append((f'products[{idx}][name]', prod['name']))
            query_pairs.append((f'products[{idx}][price]', prod['price']))
            query_pairs.append((f'products[{idx}][quantity]', prod['quantity']))
        query_pairs.append(('signature', signature))

        payment_id = f'prd-{order_id}-{part_id}'
        resolved_idem = idempotency_key or build_idempotency_key(order_id, part_id, 1)
        return PaymentCreateResult(
            payment_id=payment_id,
            confirmation_url=f'{self.shop_url}/?{urlencode(query_pairs)}',
            idempotency_key=resolved_idem,
            provider=self.name,
        )

    @staticmethod
    def _extract_sign_header(headers: Optional[Mapping[str, str]]) -> str:
        if not headers:
            return ''
        for k, v in headers.items():
            if str(k).lower() == 'sign' and v is not None:
                return str(v).strip()
        return ''

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> bool:
        del raw_body, remote_ip
        if not self.secret_key:
            return False
        received = self._extract_sign_header(headers)
        if not received:
            return False
        expected = self.compute_signature(payload)
        return hmac.compare_digest(expected.lower(), received.lower())

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> WebhookEvent:
        del raw_body, remote_ip
        received = self._extract_sign_header(headers)
        if not received:
            raise WebhookVerificationError('Prodamus webhook missing Sign header.')
        if not self.secret_key:
            raise WebhookVerificationError('PRODAMUS_SECRET_KEY is not configured.')
        expected = self.compute_signature(payload)
        if not hmac.compare_digest(expected.lower(), received.lower()):
            raise WebhookVerificationError('Prodamus webhook Sign HMAC mismatch.')

        raw_status = str(payload.get('payment_status') or payload.get('status') or '').strip().lower()
        if raw_status in ('success', 'paid', 'succeeded'):
            status = 'success'
            event_name = 'payment.succeeded'
        elif raw_status in ('refund', 'refunded'):
            status = 'refunded'
            event_name = 'refund.succeeded'
        elif raw_status in ('cancel', 'canceled', 'cancelled', 'failed', 'error'):
            status = 'canceled'
            event_name = 'payment.canceled'
        else:
            status = 'unknown'
            event_name = f'prodamus.{raw_status or "unknown"}'

        order_id = str(payload.get('order_num') or payload.get('order_id') or '').strip()
        part_id = str(payload.get('part_id') or '1').strip()
        payment_id = str(
            payload.get('payment_id')
            or payload.get('order_id')
            or (f'prd-{order_id}-{part_id}' if order_id else '')
        ).strip()
        raw_sum = payload.get('sum') or payload.get('amount') or '0.00'
        quantized = str(_quantize(raw_sum))
        currency = str(payload.get('currency') or 'RUB').upper()
        event_id = str(payload.get('event_id') or f'prodamus:{payment_id}:{raw_status}:{quantized}')

        return WebhookEvent(
            event=event_name,
            status=status,
            payment_id=payment_id,
            order_id=order_id,
            part_id=part_id,
            amount=quantized,
            currency=currency,
            raw=dict(payload),
            provider=self.name,
            event_id=event_id,
            signature_verified=True,
            ack_body='OK',
            ack_content_type='text/plain',
        )

    def get_status(self, payment_id: str) -> PaymentStatus:
        """Return pending status placeholder (Prodamus notifies authoritatively via webhooks)."""
        return PaymentStatus(
            payment_id=str(payment_id),
            status='pending',
            amount=Decimal('0.00'),
            currency='RUB',
            description='Prodamus relies on signed webhook notifications for status updates.',
            paid=False,
        )

    def refund(
        self,
        payment_id: str,
        *,
        amount: Optional[Decimal] = None,
        reason: str = '',
    ) -> dict[str, Any]:
        del reason
        raise PaymentError(
            f'Automated Prodamus refund for {payment_id} (amount={amount}) '
            'must be initiated from the Prodamus merchant dashboard.'
        )
