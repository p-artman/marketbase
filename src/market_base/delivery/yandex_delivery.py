"""Yandex Delivery B2B Platform API (NDD / Pickup Points) adapter for IE/LLC mode.

Replaces the retired Boxberry standalone PVZ network (closed on 2025-10-01).
Supports:
- Production host: ``https://b2b-authproxy.taxi.yandex.net/api/b2b/platform/``
- Sandbox host: ``https://b2b.taxi.tst.yandex.net/api/b2b/platform/``
- Bearer OAuth authentication (``Authorization: Bearer <token>``)
- Pickup points listing (``POST pickup-points/list``) with offline fallback coordinates
- Offer/tariff creation (``POST offers/create``)
- Offer confirmation (``POST offers/confirm``)
- Request status & tracking (``GET request/info``)
- Request cancellation (``POST request/cancel``)
- Label generation (``POST request/generate-labels``)
- ``ORDER_STATUS_UPDATED`` webhook verification (HS256 JWT, HMAC-SHA256 body signature,
  or shared secret header) and event normalization.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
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
    DeliveryWebhookVerificationError,
    Shipment,
    TrackingInfo,
)
from market_base.delivery.schedule import DispatchSchedule

logger = logging.getLogger(__name__)

YANDEX_DELIVERY_PROD_BASE_URL = 'https://b2b-authproxy.taxi.yandex.net/api/b2b/platform/'
YANDEX_DELIVERY_TEST_BASE_URL = 'https://b2b.taxi.tst.yandex.net/api/b2b/platform/'

_FALLBACK_RU_CITIES = [
    {'code': 'YD_MOW', 'city': 'Москва', 'region': 'Москва', 'postal_code': '101000', 'country_code': 'RU'},
    {'code': 'YD_SPB', 'city': 'Санкт-Петербург', 'region': 'Санкт-Петербург', 'postal_code': '190000', 'country_code': 'RU'},
    {'code': 'YD_NLCH', 'city': 'Нальчик', 'region': 'Кабардино-Балкарская Респ.', 'postal_code': '360000', 'country_code': 'RU'},
    {'code': 'YD_KZN', 'city': 'Казань', 'region': 'Татарстан Респ.', 'postal_code': '420000', 'country_code': 'RU'},
    {'code': 'YD_EKB', 'city': 'Екатеринбург', 'region': 'Свердловская обл.', 'postal_code': '620000', 'country_code': 'RU'},
    {'code': 'YD_KRD', 'city': 'Краснодар', 'region': 'Краснодарский край', 'postal_code': '350000', 'country_code': 'RU'},
]

_FALLBACK_POINTS: dict[str, list[dict[str, Any]]] = {
    'нальчик': [
        {
            'code': 'YD_NLCH_1',
            'name': 'Яндекс Доставка ПВЗ (пр-т Ленина, 24)',
            'address': 'пр-т Ленина, 24',
            'address_full': 'г. Нальчик, пр-т Ленина, 24',
            'postal_code': '360000',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 43.4852,
            'lon': 43.6071,
            'country_code': 'RU',
            'provider': 'yandex_delivery',
        },
        {
            'code': 'YD_NLCH_2',
            'name': 'Яндекс Доставка ПВЗ (пр-т Кулиева, 10)',
            'address': 'пр-т Кулиева, 10',
            'address_full': 'г. Нальчик, пр-т Кулиева, 10',
            'postal_code': '360051',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 43.4744,
            'lon': 43.5902,
            'country_code': 'RU',
            'provider': 'yandex_delivery',
        },
    ],
    'москва': [
        {
            'code': 'YD_MOW_1',
            'name': 'Яндекс Доставка ПВЗ (ул. Тверская, 7)',
            'address': 'ул. Тверская, 7',
            'address_full': 'г. Москва, ул. Тверская, 7',
            'postal_code': '125009',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 55.7580,
            'lon': 37.6110,
            'country_code': 'RU',
            'provider': 'yandex_delivery',
        },
    ],
    'санкт-петербург': [
        {
            'code': 'YD_SPB_1',
            'name': 'Яндекс Доставка ПВЗ (Невский пр-т, 30)',
            'address': 'Невский пр-т, 30',
            'address_full': 'г. Санкт-Петербург, Невский пр-т, 30',
            'postal_code': '191186',
            'work_time': 'пн-вс: 09:00-21:00',
            'lat': 59.9356,
            'lon': 30.3260,
            'country_code': 'RU',
            'provider': 'yandex_delivery',
        },
    ],
}

_STATUS_MAP: dict[str, str] = {
    'DRAFT': 'created',
    'VALIDATING': 'created',
    'CREATED': 'created',
    'CONFIRMATION_PENDING': 'created',
    'CONFIRMED': 'accepted',
    'READY_FOR_DELIVERY_CONFIRMATION': 'accepted',
    'DELIVERY_LOADED': 'accepted',
    'SORTING_CENTER_LOADED': 'accepted',
    'SORTING_CENTER_AT_START': 'accepted',
    'SORTING_CENTER_TRANSMITTED': 'in_transit',
    'DELIVERY_AT_START': 'in_transit',
    'DELIVERY_TRANSPORTATION': 'in_transit',
    'DELIVERY_ARRIVED': 'in_transit',
    'IN_TRANSIT': 'in_transit',
    'DELIVERY_TRANSMITTED_TO_RECIPIENT': 'in_transit',
    'DELIVERY_ARRIVED_PICKUP_POINT': 'ready_for_pickup',
    'READY_FOR_PICKUP': 'ready_for_pickup',
    'DELIVERED': 'delivered',
    'DELIVERED_FINISH': 'delivered',
    'RETURN_PREPARING': 'returning',
    'RETURN_ARRIVED_DELIVERY': 'returning',
    'RETURN_TRANSMITTED_FULFILLMENT': 'returning',
    'RETURNED': 'returning',
    'CANCELLED': 'cancelled',
    'CANCELED': 'cancelled',
    'CANCELLED_IN_PLATFORM': 'cancelled',
    'CANCELLED_BY_RECIPIENT': 'cancelled',
    'ERROR': 'cancelled',
}

_GENERIC_RATE_IDS: frozenset[str] = frozenset({'', 'yandex-pvz', 'yandex-door', 'yandex_delivery'})


class YandexDeliveryError(RuntimeError):
    """Raised when Yandex Delivery B2B API returns an error or invalid input is provided."""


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
    except Exception as exc:
        logger.debug('Django setting lookup failed for %s: %s', name, exc)
    return default


def _b64url_decode(segment: str) -> bytes:
    padding = '=' * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode('ascii'))


def _verify_hs256_jwt(token: str, secret: str) -> bool:
    parts = token.split('.')
    if len(parts) != 3:
        return False
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode('utf-8'))
        if str(header.get('alg', '')).upper() != 'HS256':
            return False
        signing_input = f'{header_b64}.{payload_b64}'.encode('ascii')
        expected_sig = base64.urlsafe_b64encode(
            hmac.new(secret.encode('utf-8'), signing_input, hashlib.sha256).digest()
        ).rstrip(b'=').decode('ascii')
        if not hmac.compare_digest(expected_sig, sig_b64):
            return False
        claims = json.loads(_b64url_decode(payload_b64).decode('utf-8'))
        exp = claims.get('exp')
        return not (exp is not None and float(exp) < time.time())
    except Exception:
        return False


def _format_work_time(schedule: Any) -> str:
    if isinstance(schedule, str):
        return schedule
    if isinstance(schedule, Mapping):
        restrictions = schedule.get('restrictions')
        if isinstance(restrictions, list) and restrictions:
            first = restrictions[0]
            if isinstance(first, Mapping):
                tf = first.get('time_from') or {}
                tt = first.get('time_to') or {}
                fh = tf.get('hours')
                fm = tf.get('minutes', 0)
                th = tt.get('hours')
                tm = tt.get('minutes', 0)
                if fh is not None and th is not None:
                    return f'{int(fh):02d}:{int(fm):02d}-{int(th):02d}:{int(tm):02d}'
    return ''


class YandexDeliveryProvider:
    """Adapter for Yandex Delivery B2B Platform API (NDD / Pickup Points, IE/LLC mode)."""

    name = 'yandex_delivery'
    supported_countries: tuple[str, ...] = ('RU',)

    def __init__(
        self,
        token: str | None = None,
        *,
        source_station_id: str | None = None,
        is_test: bool | None = None,
        base_url: str | None = None,
        webhook_secret: str | None = None,
        timeout: int = 15,
    ) -> None:
        self.token = (
            token if token is not None else os.getenv('YANDEX_DELIVERY_TOKEN', '')
        ).strip()
        self.source_station_id = (
            source_station_id
            if source_station_id is not None
            else os.getenv('YANDEX_DELIVERY_SOURCE_STATION_ID', '')
        ).strip()
        if is_test is None:
            dj_test = _load_django_setting('YANDEX_DELIVERY_TEST', None)
            self.is_test = bool(dj_test) if dj_test is not None else _env_bool('YANDEX_DELIVERY_TEST', True)
        else:
            self.is_test = bool(is_test)
        resolved_base = (
            base_url
            or os.getenv('YANDEX_DELIVERY_BASE_URL', '').strip()
            or (YANDEX_DELIVERY_TEST_BASE_URL if self.is_test else YANDEX_DELIVERY_PROD_BASE_URL)
        )
        self.base_url = resolved_base.rstrip('/') + '/'
        if webhook_secret is None:
            self.webhook_secret = str(
                _load_django_setting('YANDEX_DELIVERY_WEBHOOK_SECRET', None)
                or os.getenv('YANDEX_DELIVERY_WEBHOOK_SECRET', '')
                or ''
            ).strip()
        else:
            self.webhook_secret = str(webhook_secret).strip()
        self.timeout = int(timeout)
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)

    @property
    def has_credentials(self) -> bool:
        return bool(self.token)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        expect_bytes: bool = False,
    ) -> Any:
        if not self.has_credentials:
            raise YandexDeliveryError('YANDEX_DELIVERY_TOKEN is required for Yandex Delivery API.')
        url = urljoin(self.base_url, path.lstrip('/'))
        headers = {'Authorization': f'Bearer {self.token}'}
        if expect_bytes:
            headers['Accept'] = 'application/pdf'
        resp = self._session.request(
            method,
            url,
            headers=headers,
            json=json_body,
            params=params,
            timeout=self.timeout,
        )
        if not resp.ok:
            raise YandexDeliveryError(
                f'Yandex Delivery {method} {path} failed: HTTP {resp.status_code}'
            )
        if expect_bytes:
            return resp.content
        if not resp.content:
            return {}
        return resp.json()

    @staticmethod
    def _normalize_parcels(parcels: Sequence[Parcel]) -> tuple[list[dict[str, Any]], Decimal, bool]:
        items = list(parcels) if parcels else [Parcel(weight_grams=500, length_cm=20, width_cm=15, height_cm=10)]
        places: list[dict[str, Any]] = []
        total_value = Decimal('0.00')
        is_fragile = False
        for idx, parcel in enumerate(items, start=1):
            weight_g = max(int(parcel.weight_grams or 500), 1)
            length_cm = max(int(parcel.length_cm or 20), 1)
            width_cm = max(int(parcel.width_cm or 15), 1)
            height_cm = max(int(parcel.height_cm or 10), 1)
            if parcel.declared_value is not None:
                total_value += Decimal(str(parcel.declared_value))
            if parcel.is_fragile:
                is_fragile = True
            places.append(
                {
                    'barcode': f'place-{idx}',
                    'physical_dims': {
                        'weight_gross': weight_g,
                        'dx': length_cm,
                        'dy': width_cm,
                        'dz': height_cm,
                    },
                }
            )
        return places, total_value.quantize(Decimal('0.01')), is_fragile

    def _build_offer_payload(
        self,
        *,
        order_ref: str,
        recipient: Address,
        parcels: Sequence[Parcel],
        delivery_type: str = '',
        items: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        places, total_value, is_fragile = self._normalize_parcels(parcels)
        is_pvz = bool(recipient.is_pvz or recipient.pvz_code or delivery_type == 'pvz')
        if is_pvz and recipient.pvz_code:
            destination: dict[str, Any] = {
                'type': 'platform_station',
                'platform_station': {'platform_id': recipient.pvz_code},
            }
        else:
            destination = {
                'type': 'custom_location',
                'custom_location': {
                    'details': {
                        'full_address': recipient.as_single_line() or recipient.city,
                    }
                },
            }

        source: dict[str, Any] = {}
        if self.source_station_id:
            source = {'platform_station': {'platform_id': self.source_station_id}}

        total_kop = int((total_value * Decimal(100)).to_integral_value())
        if items:
            payload_items = list(items)
        else:
            payload_items = [
                {
                    'count': 1,
                    'name': f'Order {order_ref}' if order_ref else 'Товары заказа',
                    'article': str(order_ref or 'item-1'),
                    'billing_details': {
                        'unit_price': total_kop,
                        'assessed_unit_price': total_kop,
                    },
                    'physical_dims': places[0]['physical_dims'],
                    'place_barcode': places[0]['barcode'],
                }
            ]

        payload: dict[str, Any] = {
            'info': {
                'operator_request_id': str(order_ref or uuid.uuid4().hex[:16]),
                'comment': 'Хрупкий груз' if is_fragile else '',
            },
            'source': source,
            'destination': destination,
            'items': payload_items,
            'places': places,
            'billing_info': {'payment_method': 'already_paid'},
            'recipient_info': {
                'first_name': recipient.full_name or 'Получатель',
                'phone': recipient.phone or '+70000000000',
            },
            'last_mile_policy': 'self_pickup' if is_pvz else 'time_interval',
        }
        return payload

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
                    'pickup-points/list',
                    json_body={
                        'type': 'pickup_point',
                        'payment_methods': ['already_paid'],
                        'location': target,
                    },
                )
                raw_pts = data.get('points') or data.get('pickup_points') or []
                if isinstance(raw_pts, list) and raw_pts:
                    points: list[dict[str, Any]] = []
                    for p in raw_pts:
                        code = str(p.get('id') or p.get('code') or '').strip()
                        if not code:
                            continue
                        addr_obj = p.get('address') if isinstance(p.get('address'), Mapping) else {}
                        pos_obj = p.get('position') if isinstance(p.get('position'), Mapping) else {}
                        full_addr = str(
                            addr_obj.get('full_address')
                            or p.get('full_address')
                            or (p.get('address') if isinstance(p.get('address'), str) else '')
                            or ''
                        )
                        pt_dict: dict[str, Any] = {
                            'code': code,
                            'name': str(p.get('name') or f'Яндекс Доставка ПВЗ {code}'),
                            'address': str(addr_obj.get('street') or full_addr),
                            'address_full': full_addr,
                            'postal_code': str(addr_obj.get('postal_code') or p.get('postal_code') or ''),
                            'work_time': _format_work_time(p.get('schedule') or p.get('work_time')),
                            'country_code': 'RU',
                            'provider': self.name,
                        }
                        raw_lat = pos_obj.get('latitude') if pos_obj.get('latitude') is not None else p.get('lat')
                        raw_lon = pos_obj.get('longitude') if pos_obj.get('longitude') is not None else p.get('lon')
                        try:
                            if raw_lat not in (None, '') and raw_lon not in (None, ''):
                                pt_dict['lat'] = float(raw_lat)
                                pt_dict['lon'] = float(raw_lon)
                        except (TypeError, ValueError):
                            pass
                        points.append(pt_dict)
                    if points:
                        return points
            except Exception as exc:
                logger.debug('Yandex Delivery pickup-points/list failed: %s', exc)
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
        delivery_type: str = '',
        **kwargs: Any,
    ) -> list[DeliveryRate]:
        del from_address, kwargs
        if (to_address.country_code or 'RU').strip().upper() != 'RU':
            return []
        if not self.has_credentials:
            return []

        req_type = (delivery_type or ('pvz' if to_address.is_pvz or to_address.pvz_code else '')).strip().lower()
        payload = self._build_offer_payload(
            order_ref='quote',
            recipient=to_address,
            parcels=parcels,
            delivery_type=req_type,
        )
        data = self._request('POST', 'offers/create', json_body=payload)
        offers = data.get('offers') or []
        if not isinstance(offers, list):
            return []

        is_pvz = req_type == 'pvz' or bool(to_address.pvz_code) or bool(to_address.is_pvz)
        rates: list[DeliveryRate] = []
        for offer in offers:
            if not isinstance(offer, Mapping):
                continue
            offer_id = str(offer.get('offer_id') or offer.get('id') or '').strip()
            details = offer.get('offer_details') if isinstance(offer.get('offer_details'), Mapping) else offer
            raw_price = details.get('pricing_total') or details.get('pricing') or details.get('price')
            if raw_price is None:
                continue
            price_str = str(raw_price).split()[0].replace(',', '.')
            try:
                price_dec = Decimal(price_str)
            except Exception as exc:
                logger.debug('Skipping unparseable Yandex Delivery price %r: %s', raw_price, exc)
                continue
            rate = DeliveryRate(
                rate_id=offer_id or ('yandex-pvz' if is_pvz else 'yandex-door'),
                provider=self.name,
                service_name='Яндекс Доставка в ПВЗ' if is_pvz else 'Яндекс Доставка курьером',
                price=price_dec,
                currency='RUB',
                min_days=details.get('delivery_days_min') or details.get('min_days'),
                max_days=details.get('delivery_days_max') or details.get('max_days'),
                meta={
                    'delivery_type': 'pvz' if is_pvz else 'courier',
                    'offer_id': offer_id,
                    'expires_at': str(offer.get('expires_at') or ''),
                    'country_code': 'RU',
                    'ie_llc_required': True,
                },
            )
            if schedule and hasattr(schedule, 'apply_to_rate'):
                rate = schedule.apply_to_rate(rate)
            rates.append(rate)
        rates.sort(key=lambda r: r.price)
        return rates

    def confirm_offer(self, offer_id: str) -> Shipment:
        """Confirm a previously created offer via ``POST offers/confirm``."""
        clean_offer = str(offer_id or '').strip()
        if not clean_offer:
            raise YandexDeliveryError('offer_id is required to confirm a Yandex Delivery offer.')
        data = self._request('POST', 'offers/confirm', json_body={'offer_id': clean_offer})
        request_id = str(data.get('request_id') or data.get('id') or '').strip()
        if not request_id:
            raise YandexDeliveryError('Yandex Delivery offers/confirm response missing request_id.')
        return Shipment(
            shipment_id=request_id,
            tracking_number=str(data.get('tracking_number') or request_id),
            provider=self.name,
            status='created',
            meta=dict(data) if isinstance(data, Mapping) else {},
        )

    def create_shipment(
        self,
        *,
        order_ref: str,
        rate_id: str,
        recipient: Address,
        parcels: Sequence[Parcel],
        sender: Address | None = None,
        items: Sequence[dict[str, Any]] | None = None,
    ) -> Shipment:
        del sender
        if (recipient.country_code or 'RU').strip().upper() != 'RU':
            raise YandexDeliveryError('Yandex Delivery supports Russia (RU) destinations only.')

        clean_rate = str(rate_id or '').strip()
        if clean_rate not in _GENERIC_RATE_IDS:
            return self.confirm_offer(clean_rate)

        offer_payload = self._build_offer_payload(
            order_ref=order_ref,
            recipient=recipient,
            parcels=parcels,
            delivery_type='pvz' if (recipient.is_pvz or recipient.pvz_code or clean_rate == 'yandex-pvz') else 'door',
            items=items,
        )
        created = self._request('POST', 'offers/create', json_body=offer_payload)
        offers = created.get('offers') or []
        if not offers or not isinstance(offers[0], Mapping) or not offers[0].get('offer_id'):
            raise YandexDeliveryError('Yandex Delivery offers/create returned no confirmable offers.')
        return self.confirm_offer(str(offers[0]['offer_id']))

    def get_request_info(self, request_id: str) -> dict[str, Any]:
        """Fetch raw request details via ``GET request/info``."""
        clean_id = str(request_id or '').strip()
        if not clean_id:
            raise YandexDeliveryError('request_id is required for Yandex Delivery request/info.')
        return self._request('GET', 'request/info', params={'request_id': clean_id})

    def get_label(self, shipment_id: str) -> bytes:
        """Download PDF shipping label via ``POST request/generate-labels``."""
        clean_id = str(shipment_id or '').strip()
        if not clean_id:
            raise YandexDeliveryError('shipment_id is required for Yandex Delivery label download.')
        return self._request(
            'POST',
            'request/generate-labels',
            json_body={'request_ids': [clean_id], 'generate_type': 'many'},
            expect_bytes=True,
        )

    def cancel_shipment(self, shipment_id: str) -> bool:
        """Cancel a Yandex Delivery request via ``POST request/cancel``."""
        clean_id = str(shipment_id or '').strip()
        if not clean_id:
            return False
        data = self._request('POST', 'request/cancel', json_body={'request_id': clean_id})
        status = str(data.get('status') or '').strip().upper()
        return status != 'ERROR'

    def track(self, tracking_number: str) -> TrackingInfo:
        """Fetch normalized tracking info via ``GET request/info``."""
        data = self.get_request_info(tracking_number)
        state = data.get('state') if isinstance(data.get('state'), Mapping) else {}
        raw_status = str(state.get('status') or data.get('status') or 'CREATED').strip().upper()
        history = data.get('state_history') or data.get('events') or []
        return TrackingInfo(
            tracking_number=str(tracking_number),
            status=_STATUS_MAP.get(raw_status, 'in_transit'),
            description=str(state.get('description') or raw_status),
            events=list(history) if isinstance(history, list) else [],
        )

    def verify_webhook(
        self,
        *,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> bool:
        del payload
        if not self.webhook_secret:
            return True
        lowered = {str(k).lower(): str(v).strip() for k, v in (headers or {}).items() if v is not None}
        auth = lowered.get('authorization', '')
        bearer = auth[7:].strip() if auth.lower().startswith('bearer ') else ''
        sig_header = lowered.get('x-yandex-signature', '')
        shared_header = lowered.get('x-webhook-secret') or lowered.get('x-delivery-webhook-secret') or ''

        # 1. Shared secret header
        if shared_header and hmac.compare_digest(shared_header.encode('utf-8'), self.webhook_secret.encode('utf-8')):
            return True
        # 2. HS256 JWT or plain Bearer secret
        if bearer:
            if bearer.count('.') == 2:
                return _verify_hs256_jwt(bearer, self.webhook_secret)
            if hmac.compare_digest(bearer.encode('utf-8'), self.webhook_secret.encode('utf-8')):
                return True
        # 3. X-Yandex-Signature (either HS256 JWT or HMAC-SHA256 hex digest over raw_body)
        if sig_header:
            if sig_header.count('.') == 2:
                return _verify_hs256_jwt(sig_header, self.webhook_secret)
            if raw_body is not None:
                expected = hmac.new(
                    self.webhook_secret.encode('utf-8'),
                    raw_body,
                    hashlib.sha256,
                ).hexdigest()
                return hmac.compare_digest(expected.lower(), sig_header.lower())
        return False

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent:
        if not self.verify_webhook(payload=payload, headers=headers, raw_body=raw_body):
            raise DeliveryWebhookVerificationError(
                'Yandex Delivery webhook signature/JWT verification failed.'
            )
        state = payload.get('state') if isinstance(payload.get('state'), Mapping) else {}
        data_obj = payload.get('data') if isinstance(payload.get('data'), Mapping) else {}
        raw_status = str(
            payload.get('status')
            or state.get('status')
            or data_obj.get('status')
            or 'UNKNOWN'
        ).strip().upper()
        request_id = str(
            payload.get('request_id')
            or payload.get('tracking_number')
            or data_obj.get('request_id')
            or ''
        ).strip()
        external_order_id = str(
            payload.get('operator_request_id')
            or payload.get('external_order_id')
            or data_obj.get('operator_request_id')
            or ''
        ).strip()
        occurred_at = str(
            payload.get('timestamp')
            or payload.get('updated_at')
            or state.get('timestamp')
            or ''
        ).strip()
        event_id = str(
            payload.get('event_id')
            or f'yandex_delivery:{request_id or external_order_id}:{raw_status}:{occurred_at}'
        ).strip()
        return DeliveryWebhookEvent(
            provider=self.name,
            event_id=event_id or uuid.uuid4().hex,
            tracking_number=request_id,
            external_order_id=external_order_id,
            normalized_status=_STATUS_MAP.get(raw_status, 'in_transit'),
            raw_status=raw_status,
            occurred_at=occurred_at,
            raw=dict(payload),
        )
