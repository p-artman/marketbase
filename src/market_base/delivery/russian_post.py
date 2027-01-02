"""Russian Post (Почта России) delivery provider adapter.

Supports:
- Contract REST API (`https://otpravka-api.pochta.ru`, NPD/business agreement):
  rate calculation (`POST /1.0/tariff`), address clean (`POST /1.0/clean/address`),
  post office lookup (`GET /postoffice/1.0/by-address`), shipment backlog creation
  (`PUT /1.0/user/backlog`), PDF forms (`f7pdf` / `f103pdf`), deletion, and search.
- Public Tariff API fallback (`https://tariff.pochta.ru/v2/calculate/tariff/delivery`)
  for both domestic Russia (`RU`) and Russia -> Belarus (`BY`, ISO numeric `112`)
  small packets and international parcels.
- Tracking API (`https://tracking.pochta.ru`) fallback with status normalization.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_HALF_UP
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

DEFAULT_OTPRAVKA_BASE_URL = 'https://otpravka-api.pochta.ru'
DEFAULT_TARIFF_BASE_URL = 'https://tariff.pochta.ru'
DEFAULT_TRACKING_BASE_URL = 'https://tracking.pochta.ru'
BELARUS_ISO_NUMERIC = 112
_POSTOFFICE_CACHE_TTL_SECONDS = 3600

# Public tariff.pochta.ru object codes
_RU_TARIFF_OBJECTS: tuple[tuple[int, str, str, str], ...] = (
    (27030, 'POSTAL_PARCEL', 'ORDINARY', 'Почта России Посылка нестандартная'),
    (47030, 'PARCEL_CLASS_1', 'ORDINARY', 'Почта России Посылка 1 класса'),
)
_BY_TARIFF_OBJECTS: tuple[tuple[int, str, str, str], ...] = (
    (5021, 'SMALL_PACKET', 'ORDERED', 'Почта России Мелкий пакет заказной (РБ)'),
    (3021, 'POSTAL_PARCEL', 'ORDINARY', 'Почта России Международная посылка (РБ)'),
)

_FALLBACK_RU_CITIES = [
    {'code': '101000', 'city': 'Москва', 'region': 'Москва', 'postal_code': '101000', 'country_code': 'RU'},
    {'code': '190000', 'city': 'Санкт-Петербург', 'region': 'Санкт-Петербург', 'postal_code': '190000', 'country_code': 'RU'},
    {'code': '360000', 'city': 'Нальчик', 'region': 'Кабардино-Балкарская Респ.', 'postal_code': '360000', 'country_code': 'RU'},
    {'code': '420000', 'city': 'Казань', 'region': 'Татарстан Респ.', 'postal_code': '420000', 'country_code': 'RU'},
    {'code': '620000', 'city': 'Екатеринбург', 'region': 'Свердловская обл.', 'postal_code': '620000', 'country_code': 'RU'},
    {'code': '630000', 'city': 'Новосибирск', 'region': 'Новосибирская обл.', 'postal_code': '630000', 'country_code': 'RU'},
    {'code': '350000', 'city': 'Краснодар', 'region': 'Краснодарский край', 'postal_code': '350000', 'country_code': 'RU'},
    {'code': '344000', 'city': 'Ростов-на-Дону', 'region': 'Ростовская обл.', 'postal_code': '344000', 'country_code': 'RU'},
]
_FALLBACK_BY_CITIES = [
    {'code': '220000', 'city': 'Минск', 'region': 'Минская обл.', 'postal_code': '220000', 'country_code': 'BY'},
    {'code': '224000', 'city': 'Брест', 'region': 'Брестская обл.', 'postal_code': '224000', 'country_code': 'BY'},
    {'code': '246000', 'city': 'Гомель', 'region': 'Гомельская обл.', 'postal_code': '246000', 'country_code': 'BY'},
    {'code': '230000', 'city': 'Гродно', 'region': 'Гродненская обл.', 'postal_code': '230000', 'country_code': 'BY'},
    {'code': '210000', 'city': 'Витебск', 'region': 'Витебская обл.', 'postal_code': '210000', 'country_code': 'BY'},
    {'code': '212000', 'city': 'Могилёв', 'region': 'Могилёвская обл.', 'postal_code': '212000', 'country_code': 'BY'},
]

_FALLBACK_OFFICES: dict[str, list[dict[str, Any]]] = {
    'нальчик': [
        {
            'code': '360000',
            'name': 'ОПС 360000 (Главпочтамт)',
            'address': 'пр-т Шогенцукова, 14',
            'address_full': '360000, г. Нальчик, пр-т Шогенцукова, 14',
            'postal_code': '360000',
            'work_time': 'пн-пт: 08:00-20:00, сб: 09:00-18:00',
            'lat': 43.4853,
            'lon': 43.6071,
            'country_code': 'RU',
            'provider': 'russian_post',
        },
        {
            'code': '360051',
            'name': 'ОПС 360051',
            'address': 'пр-т Кулиева, 16',
            'address_full': '360051, г. Нальчик, пр-т Кулиева, 16',
            'postal_code': '360051',
            'work_time': 'пн-сб: 09:00-19:00',
            'lat': 43.4748,
            'lon': 43.5887,
            'country_code': 'RU',
            'provider': 'russian_post',
        },
    ],
    'москва': [
        {
            'code': '101000',
            'name': 'ОПС 101000 (Московский почтамт)',
            'address': 'ул. Мясницкая, 26',
            'address_full': '101000, г. Москва, ул. Мясницкая, 26',
            'postal_code': '101000',
            'work_time': 'пн-вс: 08:00-22:00',
            'lat': 55.7644,
            'lon': 37.6380,
            'country_code': 'RU',
            'provider': 'russian_post',
        },
    ],
    'минск': [
        {
            'code': '220030',
            'name': 'ОПС Белпочта 220030 (Главпочтамт)',
            'address': 'пр-т Независимости, 10',
            'address_full': '220030, г. Минск, пр-т Независимости, 10',
            'postal_code': '220030',
            'work_time': 'пн-пт: 08:00-20:00, сб: 09:00-17:00',
            'lat': 53.8977,
            'lon': 27.5515,
            'country_code': 'BY',
            'provider': 'russian_post',
        },
    ],
}

_STATUS_MAP: dict[str, str] = {
    'CREATED': 'created',
    'NEW': 'created',
    'ACCEPTED': 'accepted',
    'SHIPPED': 'in_transit',
    'IN_TRANSIT': 'in_transit',
    'PROCESSING': 'in_transit',
    'ARRIVED': 'ready_for_pickup',
    'READY_FOR_PICKUP': 'ready_for_pickup',
    'DELIVERED': 'delivered',
    'ISSUED': 'delivered',
    'RETURNED': 'returning',
    'RETURNING': 'returning',
    'CANCELLED': 'cancelled',
    'CANCELED': 'cancelled',
}


def _kopecks_to_rub(value: Any) -> Decimal:
    return (Decimal(str(value or 0)) / Decimal('100')).quantize(
        Decimal('0.01'),
        rounding=ROUND_HALF_UP,
    )


def _rub_to_kopecks(value: Decimal | None) -> int:
    if value is None:
        return 0
    return max(0, int((Decimal(str(value)) * Decimal('100')).quantize(Decimal('1'), rounding=ROUND_HALF_UP)))


class RussianPostError(RuntimeError):
    """Raised when Russian Post API returns an error or required credentials are missing."""


class RussianPostProvider:
    """Adapter for Russian Post Otpravka API (`otpravka-api.pochta.ru`) + public Tariff API."""

    name = 'russian_post'
    supported_countries: tuple[str, ...] = ('RU', 'BY')

    def __init__(
        self,
        access_token: str | None = None,
        user_key: str | None = None,
        *,
        tracking_api_key: str | None = None,
        from_index: str | None = None,
        otpravka_base_url: str | None = None,
        tariff_base_url: str | None = None,
        tracking_base_url: str | None = None,
        timeout: int = 10,
    ) -> None:
        self.access_token = (
            access_token if access_token is not None else os.getenv('RUSSIAN_POST_ACCESS_TOKEN', '')
        ).strip()
        raw_user_key = (
            user_key if user_key is not None else os.getenv('RUSSIAN_POST_USER_KEY', '')
        ).strip()
        if raw_user_key.lower().startswith('basic '):
            raw_user_key = raw_user_key[6:].strip()
        self.user_key = raw_user_key
        self.tracking_api_key = (
            tracking_api_key
            if tracking_api_key is not None
            else os.getenv('RUSSIAN_POST_TRACKING_API_KEY', '')
        ).strip()
        self.from_index = (
            from_index if from_index is not None else os.getenv('RUSSIAN_POST_FROM_INDEX', '101000')
        ).strip() or '101000'
        self.otpravka_base_url = (
            otpravka_base_url
            or os.getenv('RUSSIAN_POST_OTPRAVKA_URL', DEFAULT_OTPRAVKA_BASE_URL)
        ).rstrip('/') + '/'
        self.tariff_base_url = (
            tariff_base_url
            or os.getenv('RUSSIAN_POST_TARIFF_URL', DEFAULT_TARIFF_BASE_URL)
        ).rstrip('/') + '/'
        self.tracking_base_url = (
            tracking_base_url
            or os.getenv('RUSSIAN_POST_TRACKING_URL', DEFAULT_TRACKING_BASE_URL)
        ).rstrip('/') + '/'
        self.timeout = int(timeout)
        self._cache_lock = threading.RLock()
        self._office_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)

    @property
    def has_otpravka_credentials(self) -> bool:
        return bool(self.access_token and self.user_key)

    def _otpravka_headers(self) -> dict[str, str]:
        if not self.has_otpravka_credentials:
            raise RussianPostError(
                'RUSSIAN_POST_ACCESS_TOKEN and RUSSIAN_POST_USER_KEY are required for Otpravka API.'
            )
        user_auth = self.user_key
        if ':' in user_auth:
            user_auth = base64.b64encode(user_auth.encode('utf-8')).decode('ascii')
        return {
            'Authorization': f'AccessToken {self.access_token}',
            'X-User-Authorization': f'Basic {user_auth}',
            'Content-Type': 'application/json;charset=UTF-8',
            'Accept': 'application/json',
        }

    def _otpravka_request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        expect_bytes: bool = False,
    ) -> Any:
        url = urljoin(self.otpravka_base_url, path.lstrip('/'))
        headers = self._otpravka_headers()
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
        if not resp.ok:
            raise RussianPostError(f'Russian Post {method} {path} failed: HTTP {resp.status_code}')
        if expect_bytes:
            return resp.content
        if not resp.content:
            return {}
        return resp.json()

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._office_cache.clear()

    def _parcel_aggregates(
        self,
        parcels: Sequence[Parcel],
    ) -> tuple[int, int, int, int, int, bool]:
        total_weight_g = max(sum(max(p.weight_grams, 1) for p in parcels), 1) if parcels else 500
        length_cm = max((p.length_cm or 10 for p in parcels), default=10)
        width_cm = max((p.width_cm or 10 for p in parcels), default=10)
        height_cm = max((p.height_cm or 10 for p in parcels), default=10)
        declared_kopecks = sum(_rub_to_kopecks(p.declared_value) for p in parcels) if parcels else 0
        is_fragile = any(p.is_fragile for p in parcels)
        return total_weight_g, length_cm, width_cm, height_cm, declared_kopecks, is_fragile

    def _calculate_via_otpravka(
        self,
        *,
        to_address: Address,
        from_index: str,
        weight_g: int,
        length_cm: int,
        width_cm: int,
        height_cm: int,
        declared_kopecks: int,
        is_fragile: bool,
    ) -> list[DeliveryRate]:
        cc = (to_address.country_code or 'RU').strip().upper()
        specs = _BY_TARIFF_OBJECTS if cc == 'BY' else _RU_TARIFF_OBJECTS
        rates: list[DeliveryRate] = []
        for obj_code, mail_type, mail_category, label in specs:
            payload: dict[str, Any] = {
                'index-from': from_index,
                'mass': weight_g,
                'mail-type': mail_type,
                'mail-category': mail_category,
                'dimension': {'length': length_cm, 'width': width_cm, 'height': height_cm},
                'fragile': is_fragile,
            }
            if declared_kopecks > 0 and mail_type != 'SMALL_PACKET':
                payload['declared-value'] = declared_kopecks
                payload['mail-category'] = 'WITH_DECLARED_VALUE'
            if cc == 'BY':
                payload['mail-direct'] = BELARUS_ISO_NUMERIC
            elif to_address.postal_code:
                payload['index-to'] = to_address.postal_code
            try:
                data = self._otpravka_request('POST', '1.0/tariff', json=payload)
            except Exception as exc:
                logger.debug('Russian Post otpravka tariff %s failed: %s', obj_code, exc)
                continue
            raw_total = data.get('total-rate')
            if raw_total is None:
                continue
            vat_rate = data.get('total-vat') or 0
            price = _kopecks_to_rub(Decimal(str(raw_total)) + Decimal(str(vat_rate)))
            d_time = data.get('delivery-time') or {}
            min_days = d_time.get('min-days')
            max_days = d_time.get('max-days')
            rates.append(
                DeliveryRate(
                    rate_id=f'rp-{mail_type.lower()}-{obj_code}',
                    provider=self.name,
                    service_name=label,
                    price=price,
                    currency='RUB',
                    min_days=min_days if isinstance(min_days, int) else None,
                    max_days=max_days if isinstance(max_days, int) else None,
                    meta={
                        'delivery_type': 'pvz',
                        'country_code': cc,
                        'mail_type': mail_type,
                        'mail_category': payload['mail-category'],
                        'object_code': obj_code,
                        'source': 'otpravka',
                        'is_fragile': is_fragile,
                    },
                )
            )
        return rates

    def _calculate_via_public_tariff(
        self,
        *,
        to_address: Address,
        from_index: str,
        weight_g: int,
        declared_kopecks: int,
        is_fragile: bool,
    ) -> list[DeliveryRate]:
        cc = (to_address.country_code or 'RU').strip().upper()
        specs = _BY_TARIFF_OBJECTS if cc == 'BY' else _RU_TARIFF_OBJECTS
        url = urljoin(self.tariff_base_url, 'v2/calculate/tariff/delivery')
        rates: list[DeliveryRate] = []
        for obj_code, mail_type, mail_category, label in specs:
            params: dict[str, Any] = {
                'json': '1',
                'object': obj_code,
                'from': from_index,
                'weight': weight_g,
            }
            if cc == 'BY':
                params['country'] = BELARUS_ISO_NUMERIC
            else:
                params['to'] = to_address.postal_code or '101000'
            if declared_kopecks > 0 and mail_type != 'SMALL_PACKET':
                params['sumoc'] = declared_kopecks
            if is_fragile:
                params['service'] = '4'
            try:
                resp = self._session.get(url, params=params, timeout=self.timeout)
                if not resp.ok:
                    logger.debug('tariff.pochta.ru object=%s returned HTTP %s', obj_code, resp.status_code)
                    continue
                data = resp.json()
            except Exception as exc:
                logger.debug('tariff.pochta.ru object=%s failed: %s', obj_code, exc)
                continue
            raw_pay = data.get('paynds')
            if raw_pay is None:
                raw_pay = data.get('pay-nds')
            if raw_pay is None:
                raw_pay = data.get('pay')
            if raw_pay is None:
                continue
            price = _kopecks_to_rub(raw_pay)
            delivery_info = data.get('delivery') or {}
            min_days = delivery_info.get('min')
            max_days = delivery_info.get('max')
            rates.append(
                DeliveryRate(
                    rate_id=f'rp-{mail_type.lower()}-{obj_code}',
                    provider=self.name,
                    service_name=label,
                    price=price,
                    currency='RUB',
                    min_days=min_days if isinstance(min_days, int) else None,
                    max_days=max_days if isinstance(max_days, int) else None,
                    meta={
                        'delivery_type': 'pvz',
                        'country_code': cc,
                        'mail_type': mail_type,
                        'mail_category': mail_category,
                        'object_code': obj_code,
                        'source': 'tariff_public',
                        'is_fragile': is_fragile,
                    },
                )
            )
        return rates

    def calculate_rates(
        self,
        *,
        from_address: Address,
        to_address: Address,
        parcels: Sequence[Parcel],
        schedule: DispatchSchedule | None = None,
        **kwargs: Any,
    ) -> list[DeliveryRate]:
        del kwargs
        cc = (to_address.country_code or 'RU').strip().upper()
        if cc not in self.supported_countries:
            return []
        from_index = (from_address.postal_code or self.from_index or '101000').strip()
        weight_g, length_cm, width_cm, height_cm, declared_kopecks, is_fragile = (
            self._parcel_aggregates(parcels)
        )
        rates: list[DeliveryRate] = []
        if self.has_otpravka_credentials:
            rates = self._calculate_via_otpravka(
                to_address=to_address,
                from_index=from_index,
                weight_g=weight_g,
                length_cm=length_cm,
                width_cm=width_cm,
                height_cm=height_cm,
                declared_kopecks=declared_kopecks,
                is_fragile=is_fragile,
            )
        if not rates:
            rates = self._calculate_via_public_tariff(
                to_address=to_address,
                from_index=from_index,
                weight_g=weight_g,
                declared_kopecks=declared_kopecks,
                is_fragile=is_fragile,
            )
        if schedule and hasattr(schedule, 'apply_to_rate'):
            rates = [schedule.apply_to_rate(r) for r in rates]
        rates.sort(key=lambda r: r.price)
        return rates

    def autocomplete_cities(
        self,
        query: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        cc = (country_code or 'RU').strip().upper()
        if cc not in self.supported_countries:
            return []
        q = (query or '').strip()
        if self.has_otpravka_credentials and q and cc == 'RU':
            try:
                res = self._otpravka_request(
                    'POST',
                    '1.0/clean/address',
                    json=[{'id': 'city-1', 'original-address': q}],
                )
                if isinstance(res, list) and res:
                    cleaned = res[0]
                    place = cleaned.get('place') or cleaned.get('region') or q
                    return [
                        {
                            'code': str(cleaned.get('index') or ''),
                            'city': str(place),
                            'region': str(cleaned.get('region') or ''),
                            'postal_code': str(cleaned.get('index') or ''),
                            'country_code': 'RU',
                        }
                    ]
            except Exception as exc:
                logger.debug('Russian Post clean/address failed: %s', exc)
        source = _FALLBACK_BY_CITIES if cc == 'BY' else _FALLBACK_RU_CITIES
        q_low = q.lower()
        if not q_low:
            return [dict(c) for c in source]
        return [
            dict(c)
            for c in source
            if q_low in c['city'].lower() or q_low in c.get('region', '').lower()
        ]

    def get_pickup_points(
        self,
        city_code_or_name: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        cc = (country_code or 'RU').strip().upper()
        if cc not in self.supported_countries:
            return []
        target = str(city_code_or_name or '').strip()
        if not target:
            return []
        cache_key = (cc, target.lower())
        now = time.time()
        with self._cache_lock:
            cached = self._office_cache.get(cache_key)
            if cached and now < cached[0]:
                return list(cached[1])

        if self.has_otpravka_credentials and cc == 'RU':
            try:
                res = self._otpravka_request(
                    'GET',
                    'postoffice/1.0/by-address',
                    params={'address': target, 'top': 20},
                )
                offices = res.get('postoffices') if isinstance(res, Mapping) else res
                if isinstance(offices, list) and offices:
                    points: list[dict[str, Any]] = []
                    for item in offices:
                        if isinstance(item, Mapping):
                            idx = str(item.get('postal-code') or item.get('index') or '').strip()
                            addr = str(item.get('address-source') or item.get('settlement') or target)
                            raw_lat = item.get('latitude') or item.get('lat')
                            raw_lon = item.get('longitude') or item.get('lon')
                        else:
                            idx = str(item).strip()
                            addr = target
                            raw_lat = None
                            raw_lon = None
                        if not idx:
                            continue
                        pt_dict: dict[str, Any] = {
                            'code': idx,
                            'name': f'ОПС Почта России {idx}',
                            'address': addr,
                            'address_full': f'{idx}, {addr}',
                            'postal_code': idx,
                            'work_time': '',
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
                    if points:
                        with self._cache_lock:
                            self._office_cache[cache_key] = (
                                now + _POSTOFFICE_CACHE_TTL_SECONDS,
                                list(points),
                            )
                        return points
            except Exception as exc:
                logger.debug('Russian Post postoffice lookup failed: %s', exc)

        target_low = target.lower()
        for city_key, pts in _FALLBACK_OFFICES.items():
            if city_key in target_low or target_low in city_key:
                return [dict(p) for p in pts if p['country_code'] == cc]
        return []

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
        if not self.has_otpravka_credentials:
            raise RussianPostError(
                'Otpravka API credentials are required to create a Russian Post shipment.'
            )
        cc = (recipient.country_code or 'RU').strip().upper()
        weight_g, length_cm, width_cm, height_cm, declared_kopecks, is_fragile = (
            self._parcel_aggregates(parcels)
        )
        mail_type = 'SMALL_PACKET' if 'small_packet' in rate_id else (
            'PARCEL_CLASS_1' if 'class_1' in rate_id else 'POSTAL_PARCEL'
        )
        mail_category = 'WITH_DECLARED_VALUE' if (declared_kopecks > 0 and mail_type != 'SMALL_PACKET') else (
            'ORDERED' if mail_type == 'SMALL_PACKET' else 'ORDINARY'
        )
        order_payload: dict[str, Any] = {
            'order-num': str(order_ref),
            'recipient-name': recipient.full_name or 'Recipient',
            'tel-address': ''.join(ch for ch in (recipient.phone or '') if ch.isdigit()) or None,
            'index-to': int(recipient.postal_code) if (recipient.postal_code or '').isdigit() else None,
            'place-to': recipient.city,
            'region-to': recipient.region or recipient.city,
            'street-to': recipient.address_line,
            'postoffice-code': (sender.postal_code if sender else '') or self.from_index,
            'mail-type': mail_type,
            'mail-category': mail_category,
            'mass': weight_g,
            'dimension': {'length': length_cm, 'width': width_cm, 'height': height_cm},
            'fragile': is_fragile,
        }
        if declared_kopecks > 0 and mail_type != 'SMALL_PACKET':
            order_payload['insr-value'] = declared_kopecks
        if cc == 'BY':
            order_payload['mail-direct'] = BELARUS_ISO_NUMERIC
            customs_entries = []
            for idx, it in enumerate(items or [], start=1):
                customs_entries.append(
                    {
                        'description': str(it.get('name') or f'Art item {idx}')[:255],
                        'amount': int(it.get('amount') or it.get('quantity') or 1),
                        'weight': max(int(it.get('weight_grams') or weight_g), 1),
                        'value': _rub_to_kopecks(Decimal(str(it.get('cost', 0)))),
                        'country-code': 643,
                    }
                )
            if not customs_entries:
                customs_entries.append(
                    {
                        'description': f'Order {order_ref}',
                        'amount': 1,
                        'weight': weight_g,
                        'value': declared_kopecks,
                        'country-code': 643,
                    }
                )
            order_payload['customs-declaration'] = {
                'currency': 'RUB',
                'entries-type': 'SALE_OF_GOODS',
                'customs-entries': customs_entries,
            }
        order_payload = {k: v for k, v in order_payload.items() if v is not None}

        created = self._otpravka_request('PUT', '1.0/user/backlog', json=[order_payload])
        errors = created.get('errors') or []
        if errors:
            raise RussianPostError(f'Russian Post rejected shipment creation: {errors}')
        result_ids = created.get('result-ids') or []
        if not result_ids:
            raise RussianPostError('Russian Post backlog response did not include result-ids.')
        shipment_id = str(result_ids[0])
        barcode = ''
        try:
            details = self._otpravka_request('GET', f'1.0/backlog/{shipment_id}')
            barcode = str(details.get('barcode') or '')
        except Exception as exc:
            logger.debug('Russian Post backlog barcode fetch skipped: %s', exc)
        return Shipment(
            shipment_id=shipment_id,
            tracking_number=barcode or shipment_id,
            provider=self.name,
            status='created',
            meta={'result_ids': result_ids, 'country_code': cc, 'mail_type': mail_type},
        )

    def get_label(self, shipment_id: str, *, form_type: str = 'f7pdf') -> bytes:
        """Download official Russian Post PDF form (`f7pdf` label or `f103pdf` batch sheet)."""
        clean_form = (form_type or 'f7pdf').strip().lower()
        if clean_form not in ('f7pdf', 'f103pdf'):
            raise ValueError(f'Unsupported Russian Post form_type: {form_type!r}')
        return self._otpravka_request(
            'GET',
            f'1.0/forms/{shipment_id}/{clean_form}',
            expect_bytes=True,
        )

    def cancel_shipment(self, shipment_id: str) -> bool:
        """Delete a draft shipment from the Otpravka backlog."""
        data = self._otpravka_request('DELETE', '1.0/backlog', json=[str(shipment_id)])
        errors = data.get('errors') if isinstance(data, Mapping) else None
        return not bool(errors)

    def track(self, tracking_number: str) -> TrackingInfo:
        if self.has_otpravka_credentials:
            data = self._otpravka_request(
                'GET',
                '1.0/shipment/search',
                params={'query': tracking_number},
            )
            items = data if isinstance(data, list) else (data.get('shipments') or [])
            if items:
                first = items[0]
                raw_status = str(first.get('status') or first.get('mail-status') or 'in_transit')
                normalized = _STATUS_MAP.get(raw_status.upper(), 'in_transit')
                return TrackingInfo(
                    tracking_number=str(first.get('barcode') or tracking_number),
                    status=normalized,
                    description=raw_status,
                    events=list(items),
                )
        if self.tracking_api_key:
            url = urljoin(self.tracking_base_url, f'v2/operations/{tracking_number}')
            resp = self._session.get(
                url,
                headers={'Authorization': f'AccessToken {self.tracking_api_key}'},
                timeout=self.timeout,
            )
            if not resp.ok:
                raise RussianPostError(f'Russian Post tracking failed: HTTP {resp.status_code}')
            payload = resp.json() if resp.content else {}
            events = list(payload.get('operations') or payload.get('events') or [])
            latest = events[-1] if events else {}
            raw_status = str(latest.get('operType') or latest.get('status') or 'unknown')
            return TrackingInfo(
                tracking_number=tracking_number,
                status=_STATUS_MAP.get(raw_status.upper(), 'in_transit'),
                description=str(latest.get('operAttr') or raw_status),
                events=events,
            )
        raise RussianPostError(
            'RUSSIAN_POST_ACCESS_TOKEN/USER_KEY or RUSSIAN_POST_TRACKING_API_KEY is required for tracking.'
        )

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent:
        del headers, raw_body
        raw_status = str(payload.get('status') or payload.get('operation_type') or 'UNKNOWN').strip()
        normalized = _STATUS_MAP.get(raw_status.upper(), 'in_transit')
        tracking = str(payload.get('barcode') or payload.get('tracking_number') or '')
        order_ref = str(payload.get('order_num') or payload.get('order_id') or '')
        event_id = str(payload.get('event_id') or f'rp:{tracking}:{raw_status}')
        return DeliveryWebhookEvent(
            provider=self.name,
            event_id=event_id or uuid.uuid4().hex,
            tracking_number=tracking,
            external_order_id=order_ref,
            normalized_status=normalized,
            raw_status=raw_status,
            occurred_at=str(payload.get('occurred_at') or payload.get('operation_date') or ''),
            raw=dict(payload),
        )
