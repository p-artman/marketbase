"""Ozon Delivery for Business (`api-delivery.ozon.ru`) provider adapter.

Constraints from official Ozon Delivery for Business terms (Phase 1 NPD):
- Russia (`RU`) only.
- OAuth 2.0 `client_credentials` via `https://xapi.ozon.ru/oauth/token` with thread-safe caching.
- Pickup points (ПВЗ) ONLY for buyers without an Ozon account (door delivery is excluded
  unless `has_ozon_account=True` is explicitly passed).
- Requires positive parcel weight and packed dimensions (millimeters) — defaults to
  200x150x100 mm when omitted on the DTO.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter

from market_base.core.types import Address, Parcel
from market_base.delivery.protocol import (
    DeliveryRate,
    DeliveryWebhookEvent,
    Shipment,
    TrackingInfo,
)
from market_base.delivery.schedule import DispatchSchedule

logger = logging.getLogger(__name__)

DEFAULT_OZON_DELIVERY_BASE_URL = 'https://api-delivery.ozon.ru/'
DEFAULT_OZON_OAUTH_URL = 'https://xapi.ozon.ru/oauth/token'

_FALLBACK_RU_CITIES = [
    {'code': 'OZ_MOW', 'city': 'Москва', 'region': 'Москва', 'postal_code': '101000', 'country_code': 'RU'},
    {'code': 'OZ_SPB', 'city': 'Санкт-Петербург', 'region': 'Санкт-Петербург', 'postal_code': '190000', 'country_code': 'RU'},
    {'code': 'OZ_NLCH', 'city': 'Нальчик', 'region': 'Кабардино-Балкарская Респ.', 'postal_code': '360000', 'country_code': 'RU'},
    {'code': 'OZ_KZN', 'city': 'Казань', 'region': 'Татарстан Респ.', 'postal_code': '420000', 'country_code': 'RU'},
    {'code': 'OZ_EKB', 'city': 'Екатеринбург', 'region': 'Свердловская обл.', 'postal_code': '620000', 'country_code': 'RU'},
    {'code': 'OZ_KRD', 'city': 'Краснодар', 'region': 'Краснодарский край', 'postal_code': '350000', 'country_code': 'RU'},
]

_FALLBACK_POINTS: dict[str, list[dict[str, Any]]] = {
    'нальчик': [
        {
            'code': 'OZ_NLCH_1',
            'name': 'Ozon ПВЗ (пр-т Ленина, 34)',
            'address': 'пр-т Ленина, 34',
            'address_full': 'г. Нальчик, пр-т Ленина, 34',
            'postal_code': '360000',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 43.4861,
            'lon': 43.6114,
            'country_code': 'RU',
            'provider': 'ozon_delivery',
        },
        {
            'code': 'OZ_NLCH_2',
            'name': 'Ozon ПВЗ (пр-т Кулиева, 12)',
            'address': 'пр-т Кулиева, 12',
            'address_full': 'г. Нальчик, пр-т Кулиева, 12',
            'postal_code': '360051',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 43.4739,
            'lon': 43.5898,
            'country_code': 'RU',
            'provider': 'ozon_delivery',
        },
    ],
    'москва': [
        {
            'code': 'OZ_MOW_1',
            'name': 'Ozon ПВЗ (ул. Тверская, 12)',
            'address': 'ул. Тверская, 12',
            'address_full': 'г. Москва, ул. Тверская, 12',
            'postal_code': '125009',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 55.7640,
            'lon': 37.6061,
            'country_code': 'RU',
            'provider': 'ozon_delivery',
        },
    ],
}

_STATUS_MAP: dict[str, str] = {
    'ORDER_CREATED': 'created',
    'CREATED': 'created',
    'AWAITING_APPROVE': 'created',
    'READY_FOR_SHIPPING': 'accepted',
    'IN_TRANSIT': 'in_transit',
    'SHIPPING': 'in_transit',
    'DELIVERED_TO_PICKUP_POINT': 'ready_for_pickup',
    'READY_FOR_PICKUP': 'ready_for_pickup',
    'DELIVERED': 'delivered',
    'RETURNED': 'returning',
    'CANCELLED': 'cancelled',
    'CANCELED': 'cancelled',
}


def _normalize_phone_ru(phone: str) -> str:
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    if len(digits) == 11 and digits.startswith('8'):
        digits = '7' + digits[1:]
    elif len(digits) == 10:
        digits = '7' + digits
    return digits or '79000000000'


class OzonDeliveryError(RuntimeError):
    """Raised when Ozon Delivery API fails or validation constraints are violated."""


class OzonDeliveryProvider:
    """Adapter for Ozon Delivery for Business (`https://api-delivery.ozon.ru/`)."""

    name = 'ozon_delivery'
    supported_countries: tuple[str, ...] = ('RU',)

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        *,
        dropoff_point_id: str | None = None,
        base_url: str | None = None,
        oauth_url: str | None = None,
        timeout: int = 15,
    ) -> None:
        self.client_id = (
            client_id if client_id is not None else os.getenv('OZON_DELIVERY_CLIENT_ID', '')
        ).strip()
        self.client_secret = (
            client_secret
            if client_secret is not None
            else os.getenv('OZON_DELIVERY_CLIENT_SECRET', '')
        ).strip()
        self.dropoff_point_id = (
            dropoff_point_id
            if dropoff_point_id is not None
            else os.getenv('OZON_DELIVERY_DROPOFF_POINT_ID', '')
        ).strip()
        self.base_url = (
            base_url or os.getenv('OZON_DELIVERY_BASE_URL', DEFAULT_OZON_DELIVERY_BASE_URL)
        ).rstrip('/') + '/'
        self.oauth_url = (
            oauth_url or os.getenv('OZON_DELIVERY_OAUTH_URL', DEFAULT_OZON_OAUTH_URL)
        ).strip()
        self.timeout = int(timeout)
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_lock = threading.RLock()
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)

    @property
    def has_credentials(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _authenticate(self, *, force_refresh: bool = False) -> str:
        if not self.has_credentials:
            raise OzonDeliveryError(
                'OZON_DELIVERY_CLIENT_ID and OZON_DELIVERY_CLIENT_SECRET are required.'
            )
        with self._token_lock:
            if not force_refresh and self._token and time.time() < self._token_expires_at - 30:
                return self._token
            resp = self._session.post(
                self.oauth_url,
                data={
                    'grant_type': 'client_credentials',
                    'client_id': self.client_id,
                    'client_secret': self.client_secret,
                    'scope': 'all',
                },
                timeout=self.timeout,
            )
            if not resp.ok:
                raise OzonDeliveryError(f'Ozon Delivery OAuth failed: HTTP {resp.status_code}')
            data = resp.json()
            token = str(data.get('access_token') or '').strip()
            if not token:
                raise OzonDeliveryError('Ozon Delivery OAuth response missing access_token.')
            self._token = token
            self._token_expires_at = time.time() + int(data.get('expires_in') or 3600)
            return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        expect_bytes: bool = False,
    ) -> Any:
        token = self._authenticate()
        url = urljoin(self.base_url, path.lstrip('/'))
        headers = {'Authorization': f'Bearer {token}'}
        if expect_bytes:
            headers['Accept'] = 'application/pdf'
        resp = self._session.request(
            method,
            url,
            headers=headers,
            json=json,
            params=params,
            timeout=self.timeout,
        )
        if resp.status_code == 401:
            token = self._authenticate(force_refresh=True)
            headers['Authorization'] = f'Bearer {token}'
            resp = self._session.request(
                method,
                url,
                headers=headers,
                json=json,
                params=params,
                timeout=self.timeout,
            )
        if not resp.ok:
            raise OzonDeliveryError(
                f'Ozon Delivery {method} {path} failed: HTTP {resp.status_code}'
            )
        if expect_bytes:
            return resp.content
        if not resp.content:
            return {}
        return resp.json()

    @staticmethod
    def _normalize_parcels_mm(parcels: Sequence[Parcel]) -> list[dict[str, Any]]:
        if not parcels:
            return [
                {
                    'weight': 500,
                    'dimensions': {'length': 200, 'width': 150, 'height': 100},
                    'declared_value': Decimal('0.00'),
                    'is_fragile': False,
                }
            ]
        normalized: list[dict[str, Any]] = []
        for parcel in parcels:
            if parcel.weight_grams <= 0:
                raise OzonDeliveryError('Parcel weight_grams must be positive for Ozon Delivery.')
            length_mm = int((parcel.length_cm or 20) * 10)
            width_mm = int((parcel.width_cm or 15) * 10)
            height_mm = int((parcel.height_cm or 10) * 10)
            if length_mm <= 0 or width_mm <= 0 or height_mm <= 0:
                raise OzonDeliveryError('Parcel dimensions must be positive for Ozon Delivery.')
            normalized.append(
                {
                    'weight': int(parcel.weight_grams),
                    'dimensions': {
                        'length': length_mm,
                        'width': width_mm,
                        'height': height_mm,
                    },
                    'declared_value': Decimal(str(parcel.declared_value or 0)),
                    'is_fragile': bool(parcel.is_fragile),
                }
            )
        return normalized

    def check_pickup_point_availability(
        self,
        delivery_point_id: str,
        *,
        parcels: Sequence[Parcel],
        has_ozon_account: bool = False,
    ) -> dict[str, Any]:
        """Check pickup point suitability via `POST /v1/delivery-point/check-availability`."""
        norm = self._normalize_parcels_mm(parcels)
        total_weight = sum(p['weight'] for p in norm)
        total_value = sum((p['declared_value'] for p in norm), Decimal('0.00'))
        dims = {
            'length': max(p['dimensions']['length'] for p in norm),
            'width': max(p['dimensions']['width'] for p in norm),
            'height': sum(p['dimensions']['height'] for p in norm),
        }
        payload = {
            'delivery_point_id': str(delivery_point_id),
            'weight': total_weight,
            'dimensions': dims,
            'declared_value': str(total_value.quantize(Decimal('0.01'))),
            'has_ozon_account': bool(has_ozon_account),
        }
        return self._request('POST', '/v1/delivery-point/check-availability', json=payload)

    def autocomplete_cities(
        self,
        query: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        if (country_code or 'RU').strip().upper() != 'RU':
            return []
        q = (query or '').strip().lower()
        if not q:
            return [dict(c) for c in _FALLBACK_RU_CITIES]
        return [
            dict(c)
            for c in _FALLBACK_RU_CITIES
            if q in c['city'].lower() or q in c.get('region', '').lower()
        ]

    def get_pickup_points(
        self,
        city_code_or_name: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        if (country_code or 'RU').strip().upper() != 'RU':
            return []
        target = str(city_code_or_name or '').strip()
        if not target:
            return []
        if self.has_credentials:
            try:
                data = self._request(
                    'POST',
                    '/v1/delivery-point/list',
                    json={'city': target, 'limit': 50},
                )
                raw_pts = data.get('delivery_points') or data.get('items') or []
                if isinstance(raw_pts, list) and raw_pts:
                    points: list[dict[str, Any]] = []
                    for p in raw_pts:
                        if not (p.get('id') or p.get('code')):
                            continue
                        coords = p.get('coordinates') if isinstance(p.get('coordinates'), Mapping) else {}
                        raw_lat = p.get('latitude') if p.get('latitude') is not None else (p.get('lat') if p.get('lat') is not None else coords.get('latitude'))
                        raw_lon = p.get('longitude') if p.get('longitude') is not None else (p.get('lon') if p.get('lon') is not None else coords.get('longitude'))
                        pt_dict: dict[str, Any] = {
                            'code': str(p.get('id') or p.get('code') or ''),
                            'name': str(p.get('name') or f"Ozon ПВЗ {p.get('id', '')}"),
                            'address': str(p.get('address') or ''),
                            'address_full': str(p.get('full_address') or p.get('address') or ''),
                            'postal_code': str(p.get('postal_code') or ''),
                            'work_time': str(p.get('work_time') or ''),
                            'country_code': 'RU',
                            'provider': self.name,
                        }
                        try:
                            if raw_lat not in (None, '') and raw_lon not in (None, ''):
                                pt_dict['lat'] = float(raw_lat)
                                pt_dict['lon'] = float(raw_lon)
                        except (TypeError, ValueError):
                            pass
                        points.append(pt_dict)
                    return points
            except Exception as exc:
                logger.debug('Ozon Delivery point list failed: %s', exc)
        target_low = target.lower()
        for city_key, pts in _FALLBACK_POINTS.items():
            if city_key in target_low or target_low in city_key:
                return [dict(p) for p in pts]
        return []

    def calculate_rates(
        self,
        *,
        from_address: Address,
        to_address: Address,
        parcels: Sequence[Parcel],
        schedule: DispatchSchedule | None = None,
        has_ozon_account: bool = False,
        delivery_type: str = '',
        **kwargs: Any,
    ) -> list[DeliveryRate]:
        del from_address
        cc = (to_address.country_code or 'RU').strip().upper()
        if cc != 'RU':
            return []
        req_type = (delivery_type or str(kwargs.get('mode') or '')).strip().lower()
        if req_type == 'door' and not has_ozon_account:
            return []
        if not self.has_credentials:
            return []

        norm = self._normalize_parcels_mm(parcels)
        if to_address.pvz_code:
            avail = self.check_pickup_point_availability(
                to_address.pvz_code,
                parcels=parcels,
                has_ozon_account=has_ozon_account,
            )
            if not avail.get('available', True):
                return []

        total_weight = sum(p['weight'] for p in norm)
        total_value = sum((p['declared_value'] for p in norm), Decimal('0.00'))
        dims = {
            'length': max(p['dimensions']['length'] for p in norm),
            'width': max(p['dimensions']['width'] for p in norm),
            'height': sum(p['dimensions']['height'] for p in norm),
        }
        payload: dict[str, Any] = {
            'dropoff_point_id': self.dropoff_point_id or None,
            'delivery_point_id': to_address.pvz_code or None,
            'city': to_address.city,
            'weight': total_weight,
            'dimensions': dims,
            'declared_value': str(total_value.quantize(Decimal('0.01'))),
            'is_fragile': any(p['is_fragile'] for p in norm),
            'delivery_type': 'courier' if (req_type == 'door' and has_ozon_account) else 'pvz',
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        data = self._request('POST', '/v2/order/checkout', json=payload)
        raw_price = data.get('price') if isinstance(data, Mapping) else None
        if raw_price is None:
            raw_price = (data.get('delivery_cost') if isinstance(data, Mapping) else None)
        if raw_price is None:
            return []
        is_door = payload['delivery_type'] == 'courier'
        rate = DeliveryRate(
            rate_id='ozon-courier' if is_door else 'ozon-pvz',
            provider=self.name,
            service_name='Ozon Курьер' if is_door else 'Ozon Доставка в ПВЗ',
            price=Decimal(str(raw_price)),
            currency='RUB',
            min_days=data.get('min_days'),
            max_days=data.get('max_days'),
            meta={
                'delivery_type': 'courier' if is_door else 'pvz',
                'country_code': 'RU',
                'is_fragile': payload['is_fragile'],
                'pvz_only_without_ozon_account': True,
            },
        )
        if schedule and hasattr(schedule, 'apply_to_rate'):
            rate = schedule.apply_to_rate(rate)
        return [rate]

    def create_shipment(
        self,
        *,
        order_ref: str,
        rate_id: str,
        recipient: Address,
        parcels: Sequence[Parcel],
        sender: Address | None = None,
        items: Sequence[dict[str, Any]] | None = None,
        has_ozon_account: bool = False,
    ) -> Shipment:
        del sender
        if (recipient.country_code or 'RU').strip().upper() != 'RU':
            raise OzonDeliveryError('Ozon Delivery supports Russia (RU) destinations only.')
        if not has_ozon_account and not recipient.pvz_code:
            raise OzonDeliveryError(
                'Ozon Delivery requires recipient.pvz_code (pickup point) when buyer has no Ozon account.'
            )
        norm = self._normalize_parcels_mm(parcels)
        total_weight = sum(p['weight'] for p in norm)
        total_value = sum((p['declared_value'] for p in norm), Decimal('0.00'))
        dims = {
            'length': max(p['dimensions']['length'] for p in norm),
            'width': max(p['dimensions']['width'] for p in norm),
            'height': sum(p['dimensions']['height'] for p in norm),
        }
        payload: dict[str, Any] = {
            'external_order_id': str(order_ref),
            'rate_id': str(rate_id),
            'dropoff_point_id': self.dropoff_point_id,
            'delivery_point_id': recipient.pvz_code,
            'recipient': {
                'name': recipient.full_name or 'Recipient',
                'phone': _normalize_phone_ru(recipient.phone),
            },
            'weight': total_weight,
            'dimensions': dims,
            'declared_value': str(total_value.quantize(Decimal('0.01'))),
            'is_fragile': any(p['is_fragile'] for p in norm),
            'items': list(items) if items else [{'name': f'Order {order_ref}', 'quantity': 1}],
        }
        data = self._request('POST', '/v1/order/create', json=payload)
        shipment_id = str(data.get('order_id') or data.get('posting_number') or data.get('id') or '')
        tracking = str(data.get('tracking_number') or data.get('posting_number') or shipment_id)
        return Shipment(
            shipment_id=shipment_id,
            tracking_number=tracking,
            provider=self.name,
            status='created',
            label_url=str(data.get('label_url') or ''),
            meta=dict(data) if isinstance(data, Mapping) else {},
        )

    def get_label(self, shipment_id: str) -> bytes:
        return self._request(
            'POST',
            '/v1/posting/label',
            json={'posting_number': str(shipment_id)},
            expect_bytes=True,
        )

    def cancel_shipment(self, shipment_id: str) -> bool:
        data = self._request(
            'POST',
            '/v1/order/cancel',
            json={'order_id': str(shipment_id)},
        )
        return bool(data.get('cancelled', True)) if isinstance(data, Mapping) else True

    def track(self, tracking_number: str) -> TrackingInfo:
        data = self._request(
            'GET',
            '/v1/order/status',
            params={'tracking_number': tracking_number},
        )
        raw_status = str(data.get('status') or 'in_transit') if isinstance(data, Mapping) else 'in_transit'
        events = list(data.get('events') or []) if isinstance(data, Mapping) else []
        return TrackingInfo(
            tracking_number=tracking_number,
            status=_STATUS_MAP.get(raw_status.upper(), 'in_transit'),
            description=raw_status,
            events=events,
        )

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent:
        del headers, raw_body
        raw_status = str(payload.get('status') or payload.get('state') or 'UNKNOWN').strip()
        tracking = str(payload.get('tracking_number') or payload.get('posting_number') or '')
        order_ref = str(payload.get('external_order_id') or payload.get('order_id') or '')
        event_id = str(payload.get('event_id') or f'ozon:{tracking}:{raw_status}')
        return DeliveryWebhookEvent(
            provider=self.name,
            event_id=event_id or uuid.uuid4().hex,
            tracking_number=tracking,
            external_order_id=order_ref,
            normalized_status=_STATUS_MAP.get(raw_status.upper(), 'in_transit'),
            raw_status=raw_status,
            occurred_at=str(payload.get('occurred_at') or ''),
            raw=dict(payload),
        )
