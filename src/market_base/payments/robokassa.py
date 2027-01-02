"""Robokassa payment provider adapter with SHA-256 signatures and Robochecks SMZ (NPD)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import quote, urlencode

import requests
from requests.adapters import HTTPAdapter

from market_base.payments.protocol import (
    PaymentCreateResult,
    PaymentError,
    PaymentStatus,
    ReceiptAmountMismatchError,
    WebhookEvent,
    WebhookVerificationError,
    build_idempotency_key,
)

logger = logging.getLogger(__name__)

ROBOKASSA_PAYMENT_URL = 'https://auth.robokassa.ru/Merchant/Index.aspx'
ROBOKASSA_OPSTATE_URL = 'https://auth.robokassa.ru/Merchant/WebService/Service.asmx/OpStateExt'
ROBOKASSA_WEBHOOK_IP_NETWORKS: tuple[str, ...] = (
    '185.59.216.65/32',
    '185.59.217.65/32',
)
SUPPORTED_HASH_ALGOS: tuple[str, ...] = ('sha256', 'sha384', 'sha512', 'md5')

_OPSTATE_STATUS_MAP: dict[str, tuple[str, bool]] = {
    '5': ('pending', False),
    '10': ('canceled', False),
    '50': ('waiting_for_capture', True),
    '60': ('refunded', False),
    '80': ('canceled', False),
    '100': ('succeeded', True),
}


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_ip_networks(
    raw_networks: Optional[Sequence[str] | str],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    if raw_networks is None:
        items: Sequence[str] = ROBOKASSA_WEBHOOK_IP_NETWORKS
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
    remote_ip: Optional[str] = None,
) -> str:
    remote = str(remote_ip or '').strip()
    if remote and _is_public_ip(remote):
        return remote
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


def _extract_inv_id(value: str) -> str:
    digits = ''.join(ch for ch in str(value or '') if ch.isdigit())
    if not digits:
        return '1'
    inv_int = int(digits)
    # Robokassa InvId must fit in signed/unsigned 32-bit integer range (1..2147483647)
    if inv_int <= 0:
        return '1'
    if inv_int > 2_147_483_647:
        inv_int = (inv_int % 2_147_483_646) + 1
    return str(inv_int)


def _hash_digest(value: str, algo: str) -> str:
    h = hashlib.new(algo)
    h.update(value.encode('utf-8'))
    return h.hexdigest()


class RobokassaProvider:
    """Robokassa payment gateway adapter supporting SHA-256 signatures and Robochecks SMZ.

    Signature rules (official docs.robokassa.ru specification):
    - Payment link: ``MerchantLogin:OutSum:InvId[:UrlEncodedReceipt]:Password#1[:Shp_k=v:...]``
    - ResultURL webhook: ``OutSum:InvId:Password#2[:Shp_k=v:...]``
    - ``Shp_*`` parameters are sorted lexicographically by exact parameter name.
    """

    name = 'robokassa'

    def __init__(
        self,
        merchant_login: Optional[str] = None,
        password_1: Optional[str] = None,
        password_2: Optional[str] = None,
        *,
        hash_algo: Optional[str] = None,
        is_test: Optional[bool] = None,
        smz_receipt_enabled: Optional[bool] = None,
        verify_webhook_ip: Optional[bool] = None,
        webhook_allowed_ips: Optional[Sequence[str] | str] = None,
        payment_url: str = ROBOKASSA_PAYMENT_URL,
        opstate_url: str = ROBOKASSA_OPSTATE_URL,
        timeout: int = 15,
    ) -> None:
        self.merchant_login = (
            merchant_login
            if merchant_login is not None
            else os.getenv('ROBOKASSA_MERCHANT_LOGIN', '')
        ).strip()
        self.password_1 = (
            password_1
            if password_1 is not None
            else os.getenv('ROBOKASSA_PASSWORD_1', '')
        ).strip()
        self.password_2 = (
            password_2
            if password_2 is not None
            else os.getenv('ROBOKASSA_PASSWORD_2', '')
        ).strip()
        resolved_algo = (
            hash_algo if hash_algo is not None else os.getenv('ROBOKASSA_HASH_ALGO', 'sha256')
        ).strip().lower()
        if resolved_algo not in SUPPORTED_HASH_ALGOS:
            raise ValueError(
                f'Unsupported ROBOKASSA_HASH_ALGO: {resolved_algo!r}. '
                f'Supported: {", ".join(SUPPORTED_HASH_ALGOS)}'
            )
        self.hash_algo = resolved_algo
        self.is_test = (
            _env_bool('ROBOKASSA_IS_TEST', False) if is_test is None else bool(is_test)
        )
        self.smz_receipt_enabled = (
            _env_bool('ROBOKASSA_SMZ_RECEIPT_ENABLED', True)
            if smz_receipt_enabled is None
            else bool(smz_receipt_enabled)
        )
        self.verify_webhook_ip = (
            _env_bool('ROBOKASSA_VERIFY_WEBHOOK_IP', False)
            if verify_webhook_ip is None
            else bool(verify_webhook_ip)
        )
        self.webhook_allowed_networks = _parse_ip_networks(webhook_allowed_ips)
        self.payment_url = payment_url
        self.opstate_url = opstate_url
        self.timeout = int(timeout)
        if not self.merchant_login or not self.password_1 or not self.password_2:
            raise ValueError(
                'ROBOKASSA_MERCHANT_LOGIN, ROBOKASSA_PASSWORD_1, and ROBOKASSA_PASSWORD_2 are required.'
            )
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)

    @staticmethod
    def build_smz_receipt(
        receipt_items: Optional[Sequence[Mapping[str, Any]]],
        *,
        amount: Decimal | float | str,
        description: str,
        sno: Optional[str] = None,
    ) -> str:
        """Build compact UTF-8 JSON Receipt payload for Robochecks SMZ (auto FTS Moy Nalog)."""
        expected_total = _quantize(amount)
        items: list[dict[str, Any]] = []
        if receipt_items:
            actual_total = Decimal('0.00')
            for raw_item in receipt_items:
                qty = Decimal(str(raw_item.get('quantity', 1)))
                if 'sum' in raw_item and raw_item['sum'] is not None:
                    line_sum = _quantize(raw_item['sum'])
                elif 'amount' in raw_item and raw_item['amount'] is not None:
                    amt = raw_item['amount']
                    if isinstance(amt, Mapping):
                        unit_val = _quantize(amt.get('value', 0))
                    else:
                        unit_val = _quantize(amt)
                    line_sum = _quantize(unit_val * qty)
                elif 'price' in raw_item and raw_item['price'] is not None:
                    line_sum = _quantize(_quantize(raw_item['price']) * qty)
                else:
                    raise ReceiptAmountMismatchError(
                        'Robokassa receipt item must define sum, amount, or price.'
                    )
                actual_total += line_sum
                name = str(raw_item.get('name') or raw_item.get('description') or description)[:128]
                items.append(
                    {
                        'name': name,
                        'quantity': int(qty) if qty == qty.to_integral_value() else float(qty),
                        'sum': float(line_sum),
                        'payment_method': str(raw_item.get('payment_method') or 'full_payment'),
                        'payment_object': str(raw_item.get('payment_object') or 'commodity'),
                        'tax': str(raw_item.get('tax') or 'none'),
                    }
                )
            if _quantize(actual_total) != expected_total:
                raise ReceiptAmountMismatchError(
                    f'Robokassa receipt sum ({_quantize(actual_total)}) does not match payment amount ({expected_total}).'
                )
        else:
            items.append(
                {
                    'name': (description or 'Оплата заказа')[:128],
                    'quantity': 1,
                    'sum': float(expected_total),
                    'payment_method': 'full_payment',
                    'payment_object': 'commodity',
                    'tax': 'none',
                }
            )
        payload: dict[str, Any] = {'items': items}
        if sno:
            payload['sno'] = sno
        return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))

    @staticmethod
    def _sorted_shp_items(shp_params: Optional[Mapping[str, Any]]) -> list[tuple[str, str]]:
        if not shp_params:
            return []
        cleaned: list[tuple[str, str]] = []
        for k, v in shp_params.items():
            ks = str(k)
            if ks.startswith('Shp_') and v is not None:
                cleaned.append((ks, str(v)))
        cleaned.sort(key=lambda pair: pair[0])
        return cleaned

    def compute_payment_signature(
        self,
        out_sum: str,
        inv_id: str,
        *,
        receipt_encoded: str = '',
        shp_params: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Compute outgoing ``SignatureValue`` for Robokassa payment redirect URL."""
        parts = [self.merchant_login, out_sum, inv_id]
        if receipt_encoded:
            parts.append(receipt_encoded)
        parts.append(self.password_1)
        for key, val in self._sorted_shp_items(shp_params):
            parts.append(f'{key}={val}')
        return _hash_digest(':'.join(parts), self.hash_algo)

    def compute_result_signature(
        self,
        out_sum: str,
        inv_id: str,
        *,
        shp_params: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Compute expected ``SignatureValue`` for incoming ``ResultURL`` webhook."""
        parts = [out_sum, inv_id, self.password_2]
        for key, val in self._sorted_shp_items(shp_params):
            parts.append(f'{key}={val}')
        return _hash_digest(':'.join(parts), self.hash_algo)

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
        include_receipt: Optional[bool] = None,
        payment_method_hint: Optional[str] = None,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del currency, return_url, customer_phone, kwargs
        quantized_amount = _quantize(amount)
        out_sum = f'{quantized_amount:.2f}'
        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        resolved_order_id = str(order_id or meta.get('order_id') or '').strip()
        resolved_part_id = str(part_id or meta.get('part_id') or '1').strip()
        raw_inv = meta.get('inv_id') or ''
        if not raw_inv:
            if resolved_order_id and resolved_part_id and resolved_part_id != '1':
                raw_inv = f'{resolved_order_id}{resolved_part_id}'
            else:
                raw_inv = resolved_order_id or str(abs(hash((description, out_sum))) % 1_000_000_000)
        inv_id = _extract_inv_id(raw_inv)

        shp_params: dict[str, str] = {}
        if resolved_order_id:
            shp_params['Shp_order_id'] = resolved_order_id
        if resolved_part_id:
            shp_params['Shp_part_id'] = resolved_part_id
        if meta.get('user_id'):
            shp_params['Shp_user_id'] = meta['user_id']
        for k, v in meta.items():
            if k.startswith('Shp_') and v:
                shp_params[k] = v

        receipt_json = ''
        receipt_encoded = ''
        should_build_receipt = (
            include_receipt is not False
            and (self.smz_receipt_enabled or bool(receipt_items) or include_receipt is True)
        )
        if should_build_receipt:
            receipt_json = self.build_smz_receipt(
                receipt_items,
                amount=quantized_amount,
                description=description,
            )
            receipt_encoded = quote(receipt_json, safe='')

        signature = self.compute_payment_signature(
            out_sum,
            inv_id,
            receipt_encoded=receipt_encoded,
            shp_params=shp_params,
        )

        params: list[tuple[str, str]] = [
            ('MerchantLogin', self.merchant_login),
            ('OutSum', out_sum),
            ('InvId', inv_id),
            ('Description', (description or f'Заказ #{inv_id}')[:100]),
            ('SignatureValue', signature),
        ]
        if receipt_json:
            params.append(('Receipt', receipt_json))
        if customer_email:
            params.append(('Email', customer_email.strip()))
        if self.is_test:
            params.append(('IsTest', '1'))
        if payment_method_hint == 'sbp':
            params.append(('IncCurrLabel', 'SBP'))
        for key, val in self._sorted_shp_items(shp_params):
            params.append((key, val))

        resolved_idem = idempotency_key or (
            build_idempotency_key(resolved_order_id, resolved_part_id, attempt)
            if resolved_order_id
            else f'rk-{inv_id}'
        )
        return PaymentCreateResult(
            payment_id=f'rk-{inv_id}',
            confirmation_url=f'{self.payment_url}?{urlencode(params)}',
            idempotency_key=resolved_idem,
            provider=self.name,
        )

    def _verify_sender_ip(
        self,
        headers: Optional[Mapping[str, str]],
        remote_ip: Optional[str],
    ) -> None:
        if not self.verify_webhook_ip:
            return
        client_ip = _extract_client_ip(headers, remote_ip=remote_ip)
        if not client_ip:
            raise WebhookVerificationError('Could not determine Robokassa webhook client IP.')
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError as exc:
            raise WebhookVerificationError(f'Invalid webhook IP: {client_ip!r}') from exc
        if not any(addr in network for network in self.webhook_allowed_networks):
            raise WebhookVerificationError(
                f'IP {client_ip} is not in allowed Robokassa webhook networks.'
            )

    @staticmethod
    def _extract_result_fields(payload: Mapping[str, Any]) -> tuple[str, str, str, dict[str, str]]:
        lowered: dict[str, str] = {}
        shp_params: dict[str, str] = {}
        for k, v in payload.items():
            key_str = str(k)
            val_str = str(v[0]) if isinstance(v, list) and v else str(v if v is not None else '')
            lowered[key_str.lower()] = val_str
            if key_str.startswith('Shp_'):
                shp_params[key_str] = val_str
        return (
            lowered.get('outsum', '').strip(),
            lowered.get('invid', '').strip(),
            lowered.get('signaturevalue', '').strip(),
            shp_params,
        )

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> bool:
        del raw_body
        try:
            self._verify_sender_ip(headers, remote_ip)
        except WebhookVerificationError:
            return False
        out_sum, inv_id, signature, shp_params = self._extract_result_fields(payload)
        if not out_sum or not inv_id or not signature:
            return False
        expected = self.compute_result_signature(out_sum, inv_id, shp_params=shp_params)
        return hmac.compare_digest(expected.lower(), signature.lower())

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> WebhookEvent:
        del raw_body
        self._verify_sender_ip(headers, remote_ip)
        out_sum, inv_id, signature, shp_params = self._extract_result_fields(payload)
        if not out_sum or not inv_id or not signature:
            raise WebhookVerificationError(
                'Robokassa ResultURL webhook missing OutSum, InvId, or SignatureValue.'
            )
        expected = self.compute_result_signature(out_sum, inv_id, shp_params=shp_params)
        if not hmac.compare_digest(expected.lower(), signature.lower()):
            raise WebhookVerificationError('Robokassa ResultURL SignatureValue mismatch.')
        quantized = str(_quantize(out_sum))
        return WebhookEvent(
            event='payment.succeeded',
            status='success',
            payment_id=f'rk-{inv_id}',
            user_id=shp_params.get('Shp_user_id', ''),
            order_id=shp_params.get('Shp_order_id', inv_id),
            part_id=shp_params.get('Shp_part_id', ''),
            amount=quantized,
            currency='RUB',
            raw=dict(payload),
            provider=self.name,
            event_id=f'robokassa:{inv_id}:{quantized}',
            signature_verified=True,
            ack_body=f'OK{inv_id}',
            ack_content_type='text/plain',
        )

    def get_status(self, payment_id: str) -> PaymentStatus:
        """Query Robokassa ``OpStateExt`` XML API for authoritative invoice state."""
        inv_match = re.search(r'(\d+)', str(payment_id or ''))
        if not inv_match:
            raise PaymentError(f'Invalid Robokassa payment_id: {payment_id!r}')
        inv_id = inv_match.group(1)
        signature = _hash_digest(
            f'{self.merchant_login}:{inv_id}:{self.password_2}',
            self.hash_algo,
        )
        resp = self._session.get(
            self.opstate_url,
            params={
                'MerchantLogin': self.merchant_login,
                'InvoiceID': inv_id,
                'Signature': signature,
            },
            timeout=self.timeout,
        )
        if not resp.ok:
            raise PaymentError(f'Robokassa OpStateExt failed: HTTP {resp.status_code}')
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise PaymentError(f'Robokassa OpStateExt returned invalid XML: {exc}') from exc

        def _find_text(tag_name: str) -> str:
            for elem in root.iter():
                local = elem.tag.split('}')[-1]
                if local == tag_name and elem.text is not None:
                    return elem.text.strip()
            return ''

        result_code = _find_text('Code')
        state_elem = None
        for elem in root.iter():
            if elem.tag.split('}')[-1] == 'State':
                state_elem = elem
                break
        state_code = ''
        if state_elem is not None:
            for child in state_elem:
                if child.tag.split('}')[-1] == 'Code' and child.text is not None:
                    state_code = child.text.strip()
                    break
        if not state_code:
            state_code = result_code
        mapped_status, is_paid = _OPSTATE_STATUS_MAP.get(state_code, ('pending', False))
        out_sum_raw = _find_text('OutSum') or _find_text('IncSum') or '0.00'
        return PaymentStatus(
            payment_id=f'rk-{inv_id}',
            status=mapped_status,
            amount=_quantize(out_sum_raw),
            currency='RUB',
            paid=is_paid,
            metadata={'inv_id': inv_id, 'robokassa_state_code': state_code},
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
            f'Automated Robokassa refund for {payment_id} (amount={amount}) '
            'requires separate merchant refund JWT configuration.'
        )
