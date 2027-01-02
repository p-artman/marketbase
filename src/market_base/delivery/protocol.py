"""DeliveryProvider contract shared by carrier adapters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from market_base.core.types import Address, Parcel


class DeliveryWebhookVerificationError(ValueError):
    """Raised when an incoming delivery webhook fails signature or JWT verification."""


@dataclass(frozen=True)
class DeliveryRate:
    rate_id: str
    provider: str
    service_name: str
    price: Decimal
    currency: str = 'RUB'
    min_days: int | None = None
    max_days: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    tracking_number: str
    provider: str
    status: str = 'created'
    label_url: str = ''
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TrackingInfo:
    tracking_number: str
    status: str
    description: str = ''
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class DeliveryWebhookEvent:
    """Normalized incoming carrier status webhook event."""

    provider: str
    event_id: str
    tracking_number: str
    external_order_id: str
    normalized_status: str  # created | accepted | in_transit | ready_for_pickup | delivered | returning | cancelled
    raw_status: str
    occurred_at: str = ''
    raw: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class DeliveryProvider(Protocol):
    name: str
    supported_countries: tuple[str, ...]

    def calculate_rates(
        self,
        *,
        from_address: Address,
        to_address: Address,
        parcels: Sequence[Parcel],
        schedule: Any | None = None,
        **kwargs: Any,
    ) -> list[DeliveryRate]: ...

    def create_shipment(
        self,
        *,
        order_ref: str,
        rate_id: str,
        recipient: Address,
        parcels: Sequence[Parcel],
        sender: Address | None = None,
        items: Sequence[dict[str, Any]] | None = None,
    ) -> Shipment: ...

    def get_label(self, shipment_id: str) -> bytes: ...

    def cancel_shipment(self, shipment_id: str) -> bool: ...

    def track(self, tracking_number: str) -> TrackingInfo: ...

    def autocomplete_cities(
        self,
        query: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]: ...

    def get_pickup_points(
        self,
        city_code_or_name: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]: ...

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent: ...
