"""PaymentProvider contract shared by all payment adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Optional, Protocol, runtime_checkable


class PaymentError(Exception):
    """Base error for payment operations."""


class ReceiptValidationError(ValueError, PaymentError):
    """Raised when a 54-FZ receipt cannot be safely built (missing contact, invalid tax regime, etc.)."""


class ReceiptAmountMismatchError(ReceiptValidationError):
    """Raised when the sum of 54-FZ receipt items does not exactly equal the payment amount."""


class WebhookVerificationError(ValueError, PaymentError):
    """Raised when an incoming payment webhook fails API re-verification or IP checks."""


class SplitPaymentsDisabledError(RuntimeError, PaymentError):
    """Raised when SplitPaymentsRouting is invoked while disabled in configuration."""


def build_idempotency_key(
    order_id: Any,
    part_id: Any = '1',
    attempt: int = 1,
) -> str:
    """Build deterministic YooKassa idempotency key: ``f'{order_id}:{part_id}:{attempt}'``."""
    return f'{order_id}:{part_id}:{attempt}'


@dataclass(frozen=True)
class SplitTransfer:
    """Split payout transfer target (Phase 3 multi-settlement / Safe Deal contract)."""

    recipient_account_id: str
    amount: Decimal
    platform_fee: Decimal = Decimal('0.00')
    supplier_inn: str = ''
    supplier_name: str = ''
    supplier_phone: str = ''


@dataclass(frozen=True)
class PaymentCreateResult:
    payment_id: str
    confirmation_url: str
    idempotency_key: str = ''
    provider: str = ''
    qr_payload: str = ''
    expires_at: str = ''


@dataclass(frozen=True)
class PaymentStatus:
    payment_id: str
    status: str
    amount: Decimal
    currency: str
    description: str = ''
    paid: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    cancellation_party: str = ''
    cancellation_reason: str = ''


@dataclass(frozen=True)
class RefundResult:
    refund_id: str
    payment_id: str
    status: str
    amount: Decimal
    currency: str = 'RUB'
    description: str = ''


@dataclass(frozen=True)
class ReceiptCreateResult:
    receipt_id: str
    status: str
    payment_id: str = ''
    refund_id: str = ''
    on_behalf_of: str = ''


@dataclass(frozen=True)
class WebhookEvent:
    event: str
    status: str  # success | waiting_for_capture | canceled | refunded | unknown
    payment_id: str = ''
    user_id: str = ''
    order_id: str = ''
    amount: str = ''
    currency: str = ''
    raw: dict[str, Any] = field(default_factory=dict)
    refund_id: str = ''
    part_id: str = ''
    cancellation_party: str = ''
    cancellation_reason: str = ''
    provider: str = ''
    event_id: str = ''
    signature_verified: bool = False
    ack_body: str = '{"status": "ok"}'
    ack_content_type: str = 'application/json'


@runtime_checkable
class PaymentProvider(Protocol):
    name: str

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
        transfers: Optional[list[SplitTransfer]] = None,
        payment_method_hint: Optional[str] = None,
    ) -> PaymentCreateResult: ...

    def get_status(self, payment_id: str) -> PaymentStatus: ...

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> bool: ...

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
        raw_body: Optional[bytes] = None,
        remote_ip: Optional[str] = None,
    ) -> WebhookEvent: ...

    def refund(
        self,
        payment_id: str,
        *,
        amount: Optional[Decimal] = None,
        reason: str = '',
    ) -> dict[str, Any]: ...
