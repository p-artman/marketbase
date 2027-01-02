"""YooKassa (YooMoney) payment provider adapter with multi-shop isolation and 54-FZ/NPD support."""

from __future__ import annotations

import ipaddress
import logging
import os
import threading
import uuid
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterator, Mapping, Optional, Sequence

from yookassa import Configuration, Payment, Receipt as YooKassaReceiptAPI, Refund
from yookassa.domain.models.amount import Amount
from yookassa.domain.models.receipt import Receipt
from yookassa.domain.models.receipt_data.receipt_customer import ReceiptCustomer
from yookassa.domain.models.receipt_data.receipt_item import (
    PaymentMode,
    PaymentSubject,
    ReceiptItem,
)
from yookassa.domain.request import PaymentRequest, ReceiptRequest, RefundRequest

from market_base.core.tax import resolve_yookassa_vat_code
from market_base.payments.protocol import (
    PaymentCreateResult,
    PaymentStatus,
    ReceiptAmountMismatchError,
    ReceiptCreateResult,
    ReceiptValidationError,
    RefundResult,
    SplitTransfer,
    WebhookEvent,
    WebhookVerificationError,
    build_idempotency_key,
)
from market_base.payments.receipts import ReceiptData, SupplierInfo, validate_real_customer_contact

logger = logging.getLogger(__name__)

VALID_TAX_MODES: tuple[str, ...] = ('npd_manual', 'yookassa_checks', 'fz54')

# Official YooKassa webhook sender IP networks (verified against yookassa.ru documentation)
YOOKASSA_WEBHOOK_IP_NETWORKS: tuple[str, ...] = (
    '185.71.76.0/27',
    '185.71.77.0/27',
    '77.75.153.0/25',
    '77.75.156.11/32',
    '77.75.156.35/32',
    '77.75.154.128/25',
    '2a02:5180::/32',
)

# Global lock protecting YooKassa SDK class-level Configuration during API calls
_SDK_CONFIG_LOCK = threading.RLock()


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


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
    except Exception:
        pass
    return default


def _parse_ip_networks(
    raw_networks: Optional[Sequence[str] | str],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    if raw_networks is None:
        items: Sequence[str] = YOOKASSA_WEBHOOK_IP_NETWORKS
    elif isinstance(raw_networks, str):
        items = [part.strip() for part in raw_networks.split(',') if part.strip()]
    else:
        items = list(raw_networks)
    return tuple(ipaddress.ip_network(entry, strict=False) for entry in items)


def _is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    return not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved)


def _extract_client_ip(
    headers: Optional[Mapping[str, str]],
    remote_addr: Optional[str] = None,
) -> str:
    remote = str(remote_addr or '').strip()
    if remote and _is_public_ip(remote):
        # Direct public peer: ignore spoofable forwarding headers
        return remote

    # Behind reverse proxy (empty or private/loopback remote_addr): inspect forwarded headers
    if headers:
        lowered = {str(k).lower(): str(v) for k, v in headers.items() if v is not None}
        forwarded = lowered.get('x-forwarded-for', '').strip()
        if forwarded:
            candidates = [part.strip() for part in forwarded.split(',') if part.strip()]
            for ip in reversed(candidates):
                if _is_public_ip(ip):
                    return ip
            if candidates:
                return candidates[0]
        for header_name in ('x-real-ip', 'remote-addr', 'remote_addr'):
            val = lowered.get(header_name, '').strip()
            if val:
                return val

    return remote


class YooKassaProvider:
    """Concrete PaymentProvider using the official YooKassa SDK.

    Multi-shop safety:
    Credentials are stored per-instance and applied to ``yookassa.Configuration`` ONLY inside
    a lock-protected context manager during actual SDK requests, restoring previous state
    afterward. Instantiating multiple ``YooKassaProvider`` objects for different sellers does
    not leak or overwrite credentials between shops.
    """

    name = 'yookassa'

    def __init__(
        self,
        shop_id: Optional[str] = None,
        secret_key: Optional[str] = None,
        default_return_url: Optional[str] = None,
        *,
        verify_webhook_ip: Optional[bool] = None,
        webhook_allowed_ips: Optional[Sequence[str] | str] = None,
        tax_mode: Optional[str] = None,
        tax_system_code: Optional[int] = None,
    ) -> None:
        self.shop_id = (shop_id if shop_id is not None else os.getenv('YOOMONEY_SHOP_ID', '')).strip()
        self.secret_key = (
            secret_key if secret_key is not None else os.getenv('YOOMONEY_SECRET_KEY', '')
        ).strip()
        self.default_return_url = (
            default_return_url
            if default_return_url is not None
            else os.getenv('PAYMENT_RETURN_URL', '')
        ).strip()

        if not self.shop_id or not self.secret_key:
            raise ValueError('YOOMONEY_SHOP_ID and YOOMONEY_SECRET_KEY are required')
        if not self.default_return_url:
            raise ValueError(
                'PAYMENT_RETURN_URL (default_return_url) is required for YooKassaProvider initialization'
            )

        if tax_mode is None:
            resolved_mode = (
                _load_django_setting('YOOKASSA_TAX_MODE', None)
                or os.getenv('YOOKASSA_TAX_MODE')
                or os.getenv('PAYMENT_TAX_MODE')
                or 'npd_manual'
            )
        else:
            resolved_mode = tax_mode
        resolved_mode = str(resolved_mode).strip().lower()
        if resolved_mode not in VALID_TAX_MODES:
            raise ValueError(
                f'Unsupported payment tax_mode: {resolved_mode!r}. '
                f'Expected one of: {", ".join(VALID_TAX_MODES)}'
            )
        self.tax_mode = resolved_mode

        if tax_system_code is None:
            raw_tsc = os.getenv('YOOKASSA_TAX_SYSTEM_CODE', '').strip()
            self.tax_system_code: Optional[int] = int(raw_tsc) if raw_tsc.isdigit() else None
        else:
            self.tax_system_code = int(tax_system_code)

        if verify_webhook_ip is None:
            django_verify = _load_django_setting('YOOKASSA_VERIFY_WEBHOOK_IP', None)
            if django_verify is None:
                django_verify = _load_django_setting('YOOKASSA_WEBHOOK_CHECK_IP', None)
            if django_verify is not None:
                self.verify_webhook_ip = bool(django_verify)
            elif os.getenv('YOOKASSA_VERIFY_WEBHOOK_IP') is not None:
                self.verify_webhook_ip = _env_bool('YOOKASSA_VERIFY_WEBHOOK_IP', False)
            elif os.getenv('YOOKASSA_WEBHOOK_CHECK_IP') is not None:
                self.verify_webhook_ip = _env_bool('YOOKASSA_WEBHOOK_CHECK_IP', False)
            else:
                django_debug = _load_django_setting('DEBUG', True)
                self.verify_webhook_ip = not bool(django_debug)
        else:
            self.verify_webhook_ip = bool(verify_webhook_ip)

        if webhook_allowed_ips is None:
            configured_ips = _load_django_setting('YOOKASSA_WEBHOOK_ALLOWED_IPS', None)
            if configured_ips is None:
                configured_ips = os.getenv('YOOKASSA_WEBHOOK_ALLOWED_IPS') or None
            webhook_allowed_ips = configured_ips

        self.webhook_allowed_networks = _parse_ip_networks(webhook_allowed_ips)

    @contextmanager
    def _sdk_context(self) -> Iterator[None]:
        """Bind this shop's credentials to YooKassa SDK Configuration under a lock."""
        with _SDK_CONFIG_LOCK:
            prev_account_id = getattr(Configuration, 'account_id', None)
            prev_secret_key = getattr(Configuration, 'secret_key', None)
            Configuration.account_id = self.shop_id
            Configuration.secret_key = self.secret_key
            try:
                yield
            finally:
                Configuration.account_id = prev_account_id
                Configuration.secret_key = prev_secret_key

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
        order_id: Optional[str] = None,
        part_id: Optional[str] = None,
        attempt: int = 1,
        receipt: Optional[ReceiptData | Mapping[str, Any]] = None,
        include_receipt: Optional[bool] = None,
        tax_system_code: Optional[int] = None,
        transfers: Optional[list[dict[str, Any] | SplitTransfer]] = None,
        payment_method_hint: Optional[str] = None,
        capture: bool = True,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del kwargs
        quantized_amount = _quantize(amount)
        amount_value = str(quantized_amount)

        resolved_return_url = (return_url or '').strip() or self.default_return_url
        if not resolved_return_url:
            raise ValueError('return_url is required to create a YooKassa payment')

        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        resolved_order_id = str(order_id or meta.get('order_id') or '').strip()
        resolved_part_id = str(part_id or meta.get('part_id') or '1').strip()

        if idempotency_key:
            resolved_idempotency_key = str(idempotency_key)
        elif resolved_order_id:
            resolved_idempotency_key = build_idempotency_key(
                resolved_order_id,
                resolved_part_id,
                attempt,
            )
        else:
            resolved_idempotency_key = str(uuid.uuid4())

        payload: dict[str, Any] = {
            'amount': Amount({'value': amount_value, 'currency': currency}),
            'description': description[:128],
            'confirmation': {
                'type': 'redirect',
                'return_url': resolved_return_url,
            },
            'capture': capture,
            'metadata': meta,
        }

        if transfers:
            normalized_transfers: list[dict[str, Any]] = []
            for t in transfers:
                if isinstance(t, SplitTransfer):
                    entry: dict[str, Any] = {
                        'account_id': t.recipient_account_id,
                        'amount': {'value': str(_quantize(t.amount)), 'currency': currency},
                    }
                    if _quantize(t.platform_fee) > Decimal('0.00'):
                        entry['platform_fee_amount'] = {
                            'value': str(_quantize(t.platform_fee)),
                            'currency': currency,
                        }
                    normalized_transfers.append(entry)
                else:
                    normalized_transfers.append(dict(t))
            payload['transfers'] = normalized_transfers

        if payment_method_hint == 'sbp':
            payload['payment_method_data'] = {'type': 'sbp'}

        # Receipt handling parameterized by ``self.tax_mode`` (no hardcoded OSNO tax_system_code=1):
        # - npd_manual: omit 54-FZ receipt unless explicit ReceiptData/Mapping or include_receipt=True.
        # - yookassa_checks: include receipt items without forcing OSNO=1.
        # - fz54: require an explicit tax_system_code (argument or YOOKASSA_TAX_SYSTEM_CODE).
        if include_receipt is not False:
            if isinstance(receipt, ReceiptData):
                if _quantize(receipt.total_amount) != quantized_amount:
                    raise ReceiptAmountMismatchError(
                        f'Сумма позиций чека ({receipt.total_amount} {currency}) не совпадает '
                        f'с суммой платежа ({quantized_amount} {currency}).'
                    )
                payload['receipt'] = self._receipt_from_dict(receipt.to_payment_receipt_dict())
            elif isinstance(receipt, Mapping):
                payload['receipt'] = self._receipt_from_dict(receipt)
            elif self.tax_mode == 'npd_manual' and include_receipt is not True and tax_system_code is None:
                pass
            elif self.tax_mode == 'yookassa_checks' and (receipt_items or include_receipt is True):
                payload['receipt'] = self._build_receipt(
                    amount=quantized_amount,
                    currency=currency,
                    description=description,
                    customer_email=customer_email or meta.get('customer_email'),
                    customer_phone=customer_phone or meta.get('customer_phone'),
                    receipt_items=receipt_items,
                    tax_system_code=tax_system_code if tax_system_code is not None else self.tax_system_code,
                )
            elif self.tax_mode == 'fz54' or include_receipt is True or tax_system_code is not None:
                resolved_tsc = tax_system_code if tax_system_code is not None else self.tax_system_code
                if resolved_tsc is None:
                    raise ReceiptValidationError(
                        'Для режима фискализации ЮKassa 54-ФЗ требуется явно задать tax_system_code '
                        '(YOOKASSA_TAX_SYSTEM_CODE).'
                    )
                payload['receipt'] = self._build_receipt(
                    amount=quantized_amount,
                    currency=currency,
                    description=description,
                    customer_email=customer_email or meta.get('customer_email'),
                    customer_phone=customer_phone or meta.get('customer_phone'),
                    receipt_items=receipt_items,
                    tax_system_code=resolved_tsc,
                )

        payment_request = PaymentRequest(payload)

        with self._sdk_context():
            response = Payment.create(payment_request, resolved_idempotency_key)

        logger.info('YooKassa payment created: %s (shop=%s)', response.id, self.shop_id)
        return PaymentCreateResult(
            payment_id=response.id,
            confirmation_url=response.confirmation.confirmation_url,
            idempotency_key=resolved_idempotency_key,
            provider=self.name,
        )

    def create_split_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str = '',
        transfers: list[dict[str, Any] | SplitTransfer],
        receipt: Optional[ReceiptData | Mapping[str, Any]] = None,
        metadata: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        order_id: Optional[str] = None,
        attempt: int = 1,
        capture: bool = True,
        payment_method_hint: Optional[str] = None,
    ) -> PaymentCreateResult:
        """Create a YooKassa split payment (POST /v3/payments with ``transfers`` and optional agency receipt)."""
        if not transfers:
            raise ValueError('transfers list must not be empty for a split payment')
        normalized_transfers: list[dict[str, Any]] = []
        for t in transfers:
            if isinstance(t, SplitTransfer):
                entry: dict[str, Any] = {
                    'account_id': t.recipient_account_id,
                    'amount': {'value': str(_quantize(t.amount)), 'currency': currency},
                }
                if _quantize(t.platform_fee) > Decimal('0.00'):
                    entry['platform_fee_amount'] = {
                        'value': str(_quantize(t.platform_fee)),
                        'currency': currency,
                    }
                normalized_transfers.append(entry)
            else:
                normalized_transfers.append(dict(t))

        transfers_sum = _quantize(
            sum((Decimal(str(t['amount']['value'])) for t in normalized_transfers), Decimal('0.00'))
        )
        expected_amount = _quantize(amount)
        if transfers_sum != expected_amount:
            raise ValueError(
                f'Сумма transfers ({transfers_sum} {currency}) не совпадает '
                f'с общей суммой платежа ({expected_amount} {currency}).'
            )

        return self.create_payment(
            amount=expected_amount,
            currency=currency,
            description=description,
            return_url=return_url,
            metadata=metadata,
            idempotency_key=idempotency_key,
            order_id=order_id,
            part_id='split',
            attempt=attempt,
            receipt=receipt,
            include_receipt=True if receipt is not None else False,
            transfers=normalized_transfers,
            capture=capture,
            payment_method_hint=payment_method_hint,
        )

    def create_receipt(
        self,
        receipt_data: ReceiptData,
        *,
        payment_id: Optional[str] = None,
        refund_id: Optional[str] = None,
        on_behalf_of: Optional[str] = None,
        receipt_type: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> ReceiptCreateResult:
        """Create a standalone 54-FZ receipt via ``POST /v3/receipts`` (used in split payments)."""
        payload = receipt_data.to_standalone_receipt_dict(
            payment_id=payment_id,
            refund_id=refund_id,
            on_behalf_of=on_behalf_of,
            receipt_type=receipt_type,
        )
        request = ReceiptRequest(payload)
        idem_key = idempotency_key or str(uuid.uuid4())

        with self._sdk_context():
            response = YooKassaReceiptAPI.create(request, idem_key)

        return ReceiptCreateResult(
            receipt_id=str(getattr(response, 'id', '')),
            status=str(getattr(response, 'status', 'pending')),
            payment_id=str(payload.get('payment_id', '')),
            refund_id=str(payload.get('refund_id', '')),
            on_behalf_of=str(payload.get('on_behalf_of', '')),
        )

    def get_status(self, payment_id: str) -> PaymentStatus:
        with self._sdk_context():
            payment = Payment.find_one(payment_id)

        cancellation = getattr(payment, 'cancellation_details', None)
        cancellation_party = ''
        cancellation_reason = ''
        if isinstance(cancellation, Mapping):
            cancellation_party = str(cancellation.get('party', '') or '')
            cancellation_reason = str(cancellation.get('reason', '') or '')
        elif cancellation is not None:
            cancellation_party = str(getattr(cancellation, 'party', '') or '')
            cancellation_reason = str(getattr(cancellation, 'reason', '') or '')

        return PaymentStatus(
            payment_id=payment.id,
            status=payment.status,
            amount=Decimal(str(payment.amount.value)),
            currency=payment.amount.currency,
            description=payment.description or '',
            paid=bool(getattr(payment, 'paid', False)),
            metadata=dict(payment.metadata or {}),
            cancellation_party=cancellation_party,
            cancellation_reason=cancellation_reason,
        )

    def cancel_payment(
        self,
        payment_id: str,
        *,
        idempotency_key: Optional[str] = None,
        reason: str = '',
    ) -> PaymentStatus:
        del reason
        idem_key = idempotency_key or f'cancel:{payment_id}'
        with self._sdk_context():
            payment = Payment.cancel(payment_id, idem_key)
        return PaymentStatus(
            payment_id=payment.id,
            status=payment.status,
            amount=Decimal(str(payment.amount.value)),
            currency=payment.amount.currency,
            description=payment.description or '',
            paid=bool(getattr(payment, 'paid', False)),
            metadata=dict(payment.metadata or {}),
        )

    def create_refund(
        self,
        *,
        payment_id: str,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str = '',
        idempotency_key: Optional[str] = None,
        receipt: Optional[ReceiptData] = None,
    ) -> RefundResult:
        amount_value = str(_quantize(amount))
        payload: dict[str, Any] = {
            'payment_id': payment_id,
            'amount': {'value': amount_value, 'currency': currency},
        }
        if description:
            payload['description'] = description[:250]
        if receipt is not None:
            payload['receipt'] = receipt.to_payment_receipt_dict()

        request = RefundRequest(payload)
        idem_key = idempotency_key or f'refund:{payment_id}:{amount_value}'

        with self._sdk_context():
            response = Refund.create(request, idem_key)

        return RefundResult(
            refund_id=str(response.id),
            payment_id=str(getattr(response, 'payment_id', payment_id)),
            status=str(getattr(response, 'status', 'pending')),
            amount=_quantize(response.amount.value),
            currency=str(response.amount.currency),
            description=str(getattr(response, 'description', '') or ''),
        )

    def get_refund_status(self, refund_id: str) -> RefundResult:
        with self._sdk_context():
            refund = Refund.find_one(refund_id)
        return RefundResult(
            refund_id=str(refund.id),
            payment_id=str(getattr(refund, 'payment_id', '')),
            status=str(getattr(refund, 'status', '')),
            amount=_quantize(refund.amount.value),
            currency=str(refund.amount.currency),
            description=str(getattr(refund, 'description', '') or ''),
        )

    def verify_sender_ip(
        self,
        headers: Optional[Mapping[str, str]] = None,
        remote_addr: Optional[str] = None,
    ) -> None:
        """Verify that webhook request originates from an allowed YooKassa IP range."""
        if not self.verify_webhook_ip:
            return
        client_ip = _extract_client_ip(headers, remote_addr=remote_addr)
        if not client_ip:
            raise WebhookVerificationError(
                'Не удалось определить IP-адрес отправителя вебхука ЮKassa.'
            )
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError as exc:
            raise WebhookVerificationError(
                f'Некорректный IP-адрес отправителя вебхука: {client_ip!r}'
            ) from exc

        if not any(addr in network for network in self.webhook_allowed_networks):
            raise WebhookVerificationError(
                f'IP-адрес {client_ip} не входит в разрешённый список адресов ЮKassa.'
            )

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> bool:
        """Verify sender IP and authoritative payment status via YooKassa API."""
        try:
            self.parse_webhook(
                payload,
                headers=headers,
                raw_body=raw_body,
                remote_ip=remote_ip,
            )
            return True
        except WebhookVerificationError:
            return False

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
        *,
        remote_addr: Optional[str] = None,
    ) -> WebhookEvent:
        """Parse and cryptographically/API-verify an incoming YooKassa webhook.

        Never trusts the incoming webhook JSON body:
        1. Optionally checks sender IP against official YooKassa CIDR ranges.
        2. Re-fetches the payment (and refund for ``refund.succeeded``) via YooKassa API.
        3. Verifies status, amount, currency, and ``metadata.order_id`` match authoritative API state.
        4. Supports ``payment.succeeded``, ``payment.waiting_for_capture``, ``payment.canceled``
           (including ``cancellation_details``), and ``refund.succeeded``.
        """
        del raw_body
        self.verify_sender_ip(headers=headers, remote_addr=remote_ip or remote_addr)

        event = str(payload.get('event', '') or '').strip()
        obj = payload.get('object')
        if not isinstance(obj, Mapping):
            raise WebhookVerificationError('Некорректный формат вебхука ЮKassa: отсутствует object.')

        if event == 'refund.succeeded':
            return self._verify_refund_webhook(event, obj, payload)

        payment_id = str(obj.get('id', '') or '').strip()
        if not payment_id:
            raise WebhookVerificationError('В вебхуке ЮKassa отсутствует идентификатор платежа (object.id).')

        try:
            remote = self.get_status(payment_id)
        except Exception as exc:
            raise WebhookVerificationError(
                f'Не удалось подтвердить платёж {payment_id} через API ЮKassa: {exc}'
            ) from exc

        payload_meta = obj.get('metadata') if isinstance(obj.get('metadata'), Mapping) else {}
        payload_amount_obj = obj.get('amount') if isinstance(obj.get('amount'), Mapping) else {}

        # Verify amount & currency against authoritative API response
        payload_amount_val = payload_amount_obj.get('value')
        if payload_amount_val is not None and str(payload_amount_val).strip() != '':
            if _quantize(payload_amount_val) != _quantize(remote.amount):
                raise WebhookVerificationError(
                    f'Сумма в вебхуке ({payload_amount_val}) не совпадает '
                    f'с суммой платежа в ЮKassa ({remote.amount}).'
                )
        payload_currency = str(payload_amount_obj.get('currency', '') or '').strip()
        if payload_currency and payload_currency != remote.currency:
            raise WebhookVerificationError(
                f'Валюта в вебхуке ({payload_currency}) не совпадает с валютой платежа ({remote.currency}).'
            )

        # Verify metadata.order_id against authoritative API response
        payload_order_id = str(payload_meta.get('order_id', '') or '').strip()
        remote_order_id = str(remote.metadata.get('order_id', '') or '').strip()
        if payload_order_id and remote_order_id != payload_order_id:
            raise WebhookVerificationError(
                f'metadata.order_id в вебхуке ({payload_order_id!r}) не совпадает '
                f'с order_id платежа в ЮKassa ({remote_order_id!r}).'
            )

        cancellation_party = remote.cancellation_party
        cancellation_reason = remote.cancellation_reason
        if not cancellation_reason and isinstance(obj.get('cancellation_details'), Mapping):
            details = obj['cancellation_details']
            cancellation_party = cancellation_party or str(details.get('party', '') or '')
            cancellation_reason = str(details.get('reason', '') or '')

        if event == 'payment.succeeded':
            if remote.status != 'succeeded' or not remote.paid:
                raise WebhookVerificationError(
                    f'Статус платежа {payment_id} в ЮKassa ({remote.status}, paid={remote.paid}) '
                    'не подтверждает событие payment.succeeded.'
                )
            status = 'success'
        elif event == 'payment.waiting_for_capture':
            if remote.status != 'waiting_for_capture':
                raise WebhookVerificationError(
                    f'Статус платежа {payment_id} в ЮKassa ({remote.status}) '
                    'не подтверждает событие payment.waiting_for_capture.'
                )
            status = 'waiting_for_capture'
        elif event == 'payment.canceled':
            if remote.status != 'canceled':
                raise WebhookVerificationError(
                    f'Статус платежа {payment_id} в ЮKassa ({remote.status}) '
                    'не подтверждает событие payment.canceled.'
                )
            status = 'canceled'
        else:
            status = 'unknown'

        return WebhookEvent(
            event=event,
            status=status,
            payment_id=remote.payment_id,
            user_id=str(remote.metadata.get('user_id', '') or ''),
            order_id=remote_order_id,
            part_id=str(remote.metadata.get('part_id', '') or ''),
            amount=str(_quantize(remote.amount)),
            currency=remote.currency,
            raw=dict(payload),
            cancellation_party=cancellation_party,
            cancellation_reason=cancellation_reason,
            provider=self.name,
            event_id=f'{self.name}:{event}:{remote.payment_id}:{remote.status}',
            signature_verified=True,
        )

    def refund(
        self,
        payment_id: str,
        *,
        amount: Optional[Decimal] = None,
        reason: str = '',
    ) -> dict[str, Any]:
        target_amount = amount
        currency = 'RUB'
        if target_amount is None:
            status = self.get_status(payment_id)
            target_amount = status.amount
            currency = status.currency
        res = self.create_refund(
            payment_id=payment_id,
            amount=target_amount,
            currency=currency,
            description=reason,
        )
        return {
            'refund_id': res.refund_id,
            'payment_id': res.payment_id,
            'status': res.status,
            'amount': str(res.amount),
            'currency': res.currency,
        }

    def _verify_refund_webhook(
        self,
        event: str,
        obj: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> WebhookEvent:
        refund_id = str(obj.get('id', '') or '').strip()
        payment_id = str(obj.get('payment_id', '') or '').strip()
        if not refund_id or not payment_id:
            raise WebhookVerificationError(
                'В вебхуке refund.succeeded отсутствуют id возврата или payment_id.'
            )

        try:
            remote_refund = self.get_refund_status(refund_id)
            remote_payment = self.get_status(payment_id)
        except Exception as exc:
            raise WebhookVerificationError(
                f'Не удалось подтвердить возврат {refund_id} через API ЮKassa: {exc}'
            ) from exc

        if remote_refund.status != 'succeeded':
            raise WebhookVerificationError(
                f'Статус возврата {refund_id} в ЮKassa ({remote_refund.status}) '
                'не подтверждает refund.succeeded.'
            )
        if remote_refund.payment_id and remote_refund.payment_id != payment_id:
            raise WebhookVerificationError(
                f'payment_id возврата ({remote_refund.payment_id}) не совпадает с вебхуком ({payment_id}).'
            )

        payload_amount_obj = obj.get('amount') if isinstance(obj.get('amount'), Mapping) else {}
        payload_amount_val = payload_amount_obj.get('value')
        if payload_amount_val is not None and str(payload_amount_val).strip() != '':
            if _quantize(payload_amount_val) != _quantize(remote_refund.amount):
                raise WebhookVerificationError(
                    f'Сумма возврата в вебхуке ({payload_amount_val}) не совпадает '
                    f'с суммой возврата в ЮKassa ({remote_refund.amount}).'
                )

        if _quantize(remote_refund.amount) > _quantize(remote_payment.amount):
            raise WebhookVerificationError(
                f'Сумма возврата ({remote_refund.amount}) превышает сумму платежа ({remote_payment.amount}).'
            )

        return WebhookEvent(
            event=event,
            status='refunded',
            payment_id=remote_payment.payment_id,
            refund_id=remote_refund.refund_id,
            user_id=str(remote_payment.metadata.get('user_id', '') or ''),
            order_id=str(remote_payment.metadata.get('order_id', '') or ''),
            part_id=str(remote_payment.metadata.get('part_id', '') or ''),
            amount=str(_quantize(remote_refund.amount)),
            currency=remote_refund.currency,
            raw=dict(payload),
            provider=self.name,
            event_id=f'{self.name}:{event}:{remote_refund.refund_id}',
            signature_verified=True,
        )

    @staticmethod
    def _receipt_from_dict(data: Mapping[str, Any]) -> Receipt:
        customer = ReceiptCustomer(dict(data['customer']))
        items = []
        for item in data['items']:
            item_dict: dict[str, Any] = {
                'description': str(item['description'])[:128],
                'quantity': str(item['quantity']),
                'amount': Amount(item['amount']),
                'vat_code': int(item['vat_code']),
                'payment_subject': item.get('payment_subject', PaymentSubject.COMMODITY),
                'payment_mode': item.get('payment_mode', PaymentMode.FULL_PAYMENT),
            }
            raw_supplier = item.get('supplier') if 'supplier' in item else item.get('supplier_info')
            supplier_obj = SupplierInfo.from_value(raw_supplier)
            agent_type = str(item.get('agent_type') or '').strip().lower()
            if supplier_obj is not None and supplier_obj.has_data and not agent_type:
                raise ReceiptValidationError(
                    'Для передачи supplier_info в чеке ЮKassa 54-ФЗ обязателен agent_type.'
                )
            if agent_type:
                item_dict['agent_type'] = agent_type
            if supplier_obj is not None and supplier_obj.has_data:
                item_dict['supplier'] = supplier_obj.to_yookassa_dict()
            items.append(ReceiptItem(item_dict))
        return Receipt(
            {
                'customer': customer,
                'items': items,
                'tax_system_code': int(data['tax_system_code']),
            }
        )

    @staticmethod
    def _build_receipt(
        *,
        amount: Decimal,
        currency: str,
        description: str,
        customer_email: Optional[str],
        customer_phone: Optional[str],
        receipt_items: Optional[list[dict[str, Any]]] = None,
        tax_system_code: Optional[int] = None,
    ) -> Receipt:
        customer_dict = validate_real_customer_contact(customer_email, customer_phone)

        items: list[ReceiptItem] = []
        computed_total = Decimal('0.00')

        if receipt_items:
            for item_data in receipt_items:
                unit_amount = _quantize(item_data.get('amount', '0'))
                qty = Decimal(str(item_data.get('quantity', '1')))
                computed_total += _quantize(unit_amount * qty)

                raw_subj = item_data.get('payment_subject', PaymentSubject.COMMODITY)
                if isinstance(raw_subj, str):
                    low = raw_subj.strip().lower()
                    if low in ('commodity', 'goods', 'product'):
                        subj = PaymentSubject.COMMODITY
                    elif low == 'job':
                        subj = PaymentSubject.JOB
                    else:
                        subj = PaymentSubject.SERVICE
                else:
                    subj = raw_subj

                vat_code = resolve_yookassa_vat_code(item_data.get('vat_code', 1))
                item_dict: dict[str, Any] = {
                    'description': str(item_data.get('description', 'Товар'))[:128],
                    'quantity': str(item_data.get('quantity', '1')),
                    'amount': Amount({'value': str(unit_amount), 'currency': currency}),
                    'vat_code': vat_code,
                    'payment_subject': subj,
                    'payment_mode': item_data.get('payment_mode', PaymentMode.FULL_PAYMENT),
                }
                raw_supplier = (
                    item_data.get('supplier')
                    if 'supplier' in item_data
                    else item_data.get('supplier_info')
                )
                supplier_obj = SupplierInfo.from_value(raw_supplier)
                agent_type = str(item_data.get('agent_type') or '').strip().lower()
                if supplier_obj is not None and supplier_obj.has_data and not agent_type:
                    raise ReceiptValidationError(
                        'Для передачи supplier_info в чеке ЮKassa 54-ФЗ обязателен agent_type.'
                    )
                if agent_type:
                    item_dict['agent_type'] = agent_type
                if supplier_obj is not None and supplier_obj.has_data:
                    item_dict['supplier'] = supplier_obj.to_yookassa_dict()
                items.append(ReceiptItem(item_dict))
        else:
            unit_amount = _quantize(amount)
            computed_total = unit_amount
            items.append(
                ReceiptItem(
                    {
                        'description': (description or 'Товар')[:128],
                        'quantity': '1',
                        'amount': Amount({'value': str(unit_amount), 'currency': currency}),
                        'vat_code': 1,
                        'payment_subject': PaymentSubject.COMMODITY,
                        'payment_mode': PaymentMode.FULL_PAYMENT,
                    }
                )
            )

        if _quantize(computed_total) != _quantize(amount):
            raise ReceiptAmountMismatchError(
                f'Сумма позиций чека ({_quantize(computed_total)} {currency}) не совпадает '
                f'с суммой платежа ({_quantize(amount)} {currency}).'
            )

        receipt_payload: dict[str, Any] = {
            'customer': ReceiptCustomer(customer_dict),
            'items': items,
        }
        if tax_system_code is not None:
            receipt_payload['tax_system_code'] = int(tax_system_code)
        return Receipt(receipt_payload)
