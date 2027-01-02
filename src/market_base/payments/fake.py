"""In-memory PaymentProvider for unit tests."""

from __future__ import annotations

import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Optional

from market_base.payments.protocol import (
    PaymentCreateResult,
    PaymentStatus,
    ReceiptAmountMismatchError,
    ReceiptCreateResult,
    RefundResult,
    WebhookEvent,
    WebhookVerificationError,
    build_idempotency_key,
)
from market_base.payments.receipts import ReceiptData


def _quantize(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class FakePaymentProvider:
    """Deterministic fake used in tests — no network calls.

    Supports idempotency deduplication, recording receipts & split transfers, refunds,
    cancellations, and webhook verification.
    """

    name = 'fake'

    def __init__(self, *, shop_id: str = 'fake-shop') -> None:
        self.shop_id = shop_id
        self.payments: dict[str, PaymentStatus] = {}
        self.payment_payloads: dict[str, dict[str, Any]] = {}
        self.refunds: dict[str, RefundResult] = {}
        self.receipts: list[dict[str, Any]] = []
        self._idempotency_results: dict[str, PaymentCreateResult] = {}

    def create_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str,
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
        transfers: Optional[list[dict[str, Any]]] = None,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del kwargs
        quantized_amount = _quantize(amount)
        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        resolved_order_id = str(order_id or meta.get('order_id') or '').strip()
        resolved_part_id = str(part_id or meta.get('part_id') or '1').strip()

        if idempotency_key:
            resolved_key = str(idempotency_key)
        elif resolved_order_id:
            resolved_key = build_idempotency_key(resolved_order_id, resolved_part_id, attempt)
        else:
            resolved_key = ''

        if resolved_key and resolved_key in self._idempotency_results:
            return self._idempotency_results[resolved_key]

        receipt_dict: Optional[dict[str, Any]] = None
        if include_receipt is not False and receipt is not None:
            if isinstance(receipt, ReceiptData):
                if _quantize(receipt.total_amount) != quantized_amount:
                    raise ReceiptAmountMismatchError(
                        f'Сумма позиций чека ({receipt.total_amount} {currency}) не совпадает '
                        f'с суммой платежа ({quantized_amount} {currency}).'
                    )
                receipt_dict = receipt.to_payment_receipt_dict()
            elif isinstance(receipt, Mapping):
                receipt_dict = dict(receipt)

        payment_id = str(uuid.uuid4())
        self.payments[payment_id] = PaymentStatus(
            payment_id=payment_id,
            status='pending',
            amount=quantized_amount,
            currency=currency,
            description=description,
            paid=False,
            metadata=meta,
        )
        self.payment_payloads[payment_id] = {
            'shop_id': self.shop_id,
            'amount': quantized_amount,
            'currency': currency,
            'description': description,
            'return_url': return_url,
            'metadata': meta,
            'customer_email': customer_email,
            'customer_phone': customer_phone,
            'receipt_items': receipt_items,
            'receipt': receipt_dict,
            'transfers': transfers,
            'idempotency_key': resolved_key,
        }
        result = PaymentCreateResult(
            payment_id=payment_id,
            confirmation_url=f'{return_url}?payment_id={payment_id}',
            idempotency_key=resolved_key,
            provider=self.name,
        )
        if resolved_key:
            self._idempotency_results[resolved_key] = result
        return result

    def create_split_payment(
        self,
        *,
        amount: Decimal | float | str,
        currency: str = 'RUB',
        description: str,
        return_url: str,
        transfers: list[dict[str, Any]],
        metadata: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        order_id: Optional[str] = None,
        attempt: int = 1,
        **kwargs: Any,
    ) -> PaymentCreateResult:
        del kwargs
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
            include_receipt=False,
            transfers=transfers,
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
        receipt_id = f'rcpt-{uuid.uuid4().hex[:12]}'
        payload = receipt_data.to_standalone_receipt_dict(
            payment_id=payment_id,
            refund_id=refund_id,
            on_behalf_of=on_behalf_of,
            receipt_type=receipt_type,
        )
        payload['receipt_id'] = receipt_id
        payload['idempotency_key'] = idempotency_key or ''
        self.receipts.append(payload)
        return ReceiptCreateResult(
            receipt_id=receipt_id,
            status='succeeded',
            payment_id=str(payload.get('payment_id', '')),
            refund_id=str(payload.get('refund_id', '')),
            on_behalf_of=str(payload.get('on_behalf_of', '')),
        )

    def get_status(self, payment_id: str) -> PaymentStatus:
        if payment_id not in self.payments:
            raise KeyError(f'Unknown payment: {payment_id}')
        return self.payments[payment_id]

    def cancel_payment(
        self,
        payment_id: str,
        *,
        reason: str = 'canceled_by_merchant',
        party: str = 'merchant',
    ) -> PaymentStatus:
        self.mark_canceled(payment_id, party=party, reason=reason)
        return self.payments[payment_id]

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
        del idempotency_key, receipt
        payment = self.get_status(payment_id)
        refund_amount = _quantize(amount)
        if refund_amount > _quantize(payment.amount):
            raise ValueError('Refund amount exceeds payment amount')
        refund_id = f'ref-{uuid.uuid4().hex[:12]}'
        result = RefundResult(
            refund_id=refund_id,
            payment_id=payment_id,
            status='succeeded',
            amount=refund_amount,
            currency=currency,
            description=description,
        )
        self.refunds[refund_id] = result
        return result

    def get_refund_status(self, refund_id: str) -> RefundResult:
        if refund_id not in self.refunds:
            raise KeyError(f'Unknown refund: {refund_id}')
        return self.refunds[refund_id]

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> bool:
        try:
            self.parse_webhook(payload, headers=headers, raw_body=raw_body, remote_ip=remote_ip)
            return True
        except WebhookVerificationError:
            return False

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> WebhookEvent:
        del headers, raw_body, remote_ip
        event = str(payload.get('event', '') or '')
        obj = payload.get('object') or {}
        meta = obj.get('metadata') or {}
        amount = obj.get('amount') or {}

        if event == 'refund.succeeded':
            refund_id = str(obj.get('id', '') or '')
            payment_id = str(obj.get('payment_id', '') or '')
            if payment_id not in self.payments:
                raise WebhookVerificationError(f'Unknown payment in refund webhook: {payment_id}')
            payment = self.payments[payment_id]
            return WebhookEvent(
                event=event,
                status='refunded',
                payment_id=payment_id,
                refund_id=refund_id,
                user_id=str(payment.metadata.get('user_id', '')),
                order_id=str(payment.metadata.get('order_id', '')),
                part_id=str(payment.metadata.get('part_id', '')),
                amount=str(amount.get('value', '')),
                currency=str(amount.get('currency', payment.currency)),
                raw=dict(payload),
                provider=self.name,
                event_id=f'{self.name}:{event}:{refund_id or payment_id}',
                signature_verified=True,
            )

        payment_id = str(obj.get('id', '') or '')
        if payment_id not in self.payments:
            raise WebhookVerificationError(f'Unknown payment in webhook: {payment_id}')

        prev = self.payments[payment_id]
        payload_amount = amount.get('value')
        if payload_amount is not None and str(payload_amount).strip() != '':
            if _quantize(payload_amount) != _quantize(prev.amount):
                raise WebhookVerificationError(
                    f'Amount mismatch: webhook={payload_amount} vs payment={prev.amount}'
                )
        payload_order_id = str(meta.get('order_id', '') or '')
        stored_order_id = str(prev.metadata.get('order_id', '') or '')
        if payload_order_id and stored_order_id and payload_order_id != stored_order_id:
            raise WebhookVerificationError(
                f'order_id mismatch: webhook={payload_order_id} vs payment={stored_order_id}'
            )

        details = obj.get('cancellation_details') if isinstance(obj.get('cancellation_details'), Mapping) else {}
        cancellation_party = str(details.get('party', '') or prev.cancellation_party)
        cancellation_reason = str(details.get('reason', '') or prev.cancellation_reason)

        if event == 'payment.succeeded':
            status = 'success'
            self.mark_succeeded(payment_id)
        elif event == 'payment.waiting_for_capture':
            status = 'waiting_for_capture'
            self.mark_waiting_for_capture(payment_id)
        elif event == 'payment.canceled':
            status = 'canceled'
            self.mark_canceled(payment_id, party=cancellation_party, reason=cancellation_reason)
        else:
            status = 'unknown'

        return WebhookEvent(
            event=event,
            status=status,
            payment_id=payment_id,
            user_id=str(prev.metadata.get('user_id', '') or meta.get('user_id', '')),
            order_id=stored_order_id or payload_order_id,
            part_id=str(prev.metadata.get('part_id', '') or meta.get('part_id', '')),
            amount=str(_quantize(prev.amount)),
            currency=prev.currency,
            raw=dict(payload),
            cancellation_party=cancellation_party,
            cancellation_reason=cancellation_reason,
            provider=self.name,
            event_id=f'{self.name}:{event}:{payment_id}',
            signature_verified=True,
        )

    def refund(
        self,
        payment_id: str,
        *,
        amount: Optional[Decimal] = None,
        reason: str = '',
    ) -> dict[str, Any]:
        payment = self.get_status(payment_id)
        res = self.create_refund(
            payment_id=payment_id,
            amount=amount if amount is not None else payment.amount,
            currency=payment.currency,
            description=reason,
        )
        return {
            'refund_id': res.refund_id,
            'payment_id': res.payment_id,
            'status': res.status,
            'amount': str(res.amount),
            'currency': res.currency,
        }

    def mark_succeeded(self, payment_id: str) -> None:
        prev = self.get_status(payment_id)
        self.payments[payment_id] = PaymentStatus(
            payment_id=prev.payment_id,
            status='succeeded',
            amount=prev.amount,
            currency=prev.currency,
            description=prev.description,
            paid=True,
            metadata=prev.metadata,
        )

    def mark_waiting_for_capture(self, payment_id: str) -> None:
        prev = self.get_status(payment_id)
        self.payments[payment_id] = PaymentStatus(
            payment_id=prev.payment_id,
            status='waiting_for_capture',
            amount=prev.amount,
            currency=prev.currency,
            description=prev.description,
            paid=True,
            metadata=prev.metadata,
        )

    def mark_canceled(
        self,
        payment_id: str,
        *,
        party: str = 'yoo_money',
        reason: str = 'expired_on_confirmation',
    ) -> None:
        prev = self.get_status(payment_id)
        self.payments[payment_id] = PaymentStatus(
            payment_id=prev.payment_id,
            status='canceled',
            amount=prev.amount,
            currency=prev.currency,
            description=prev.description,
            paid=False,
            metadata=prev.metadata,
            cancellation_party=party,
            cancellation_reason=reason,
        )
