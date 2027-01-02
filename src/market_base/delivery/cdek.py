"""CDEK API v2 delivery provider adapter."""

from __future__ import annotations

import logging
import os
import threading
import time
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

DEFAULT_BASE_URL = 'https://api.cdek.ru/v2/'
TEST_BASE_URL = 'https://api.edu.cdek.ru/v2/'
_SANDBOX_CREDS_WARNED = False
_ORIG_REQUESTS_POST = requests.post
_ORIG_REQUESTS_GET = requests.get
_ORIG_REQUESTS_REQUEST = requests.request
_CITY_CACHE_TTL_SECONDS = 3600
_PVZ_CACHE_TTL_SECONDS = 600


_CDEK_STATUS_MAP: dict[str, str] = {
    'CREATED': 'created',
    'ACCEPTED': 'accepted',
    'RECEIVED_AT_SHIPMENT_WAREHOUSE': 'accepted',
    'READY_FOR_SHIPMENT_IN_SENDER_CITY': 'accepted',
    'SENT_TO_TRANSIT_CITY': 'in_transit',
    'ACCEPTED_IN_TRANSIT_CITY': 'in_transit',
    'ACCEPTED_AT_TRANSIT_WAREHOUSE': 'in_transit',
    'SENT_TO_RECIPIENT_CITY': 'in_transit',
    'ACCEPTED_IN_RECIPIENT_CITY': 'in_transit',
    'ACCEPTED_AT_RECIPIENT_CITY_WAREHOUSE': 'in_transit',
    'IN_CUSTOMS_INTERNATIONAL': 'in_transit',
    'SHIPPED_TO_DESTINATION': 'in_transit',
    'TAKEN_BY_COURIER': 'in_transit',
    'ACCEPTED_AT_PICK_UP_POINT': 'ready_for_pickup',
    'READY_AT_POSTAMAT': 'ready_for_pickup',
    'DELIVERED': 'delivered',
    'NOT_DELIVERED': 'returning',
    'RETURNED': 'returning',
    'INVALID': 'cancelled',
    'REMOVED': 'cancelled',
}


class CdekError(RuntimeError):
    """Raised when CDEK API returns an error."""


class CdekProvider:
    name = 'cdek'
    supported_countries: tuple[str, ...] = ('RU', 'BY')

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        base_url: str | None = None,
        from_city_code: int | None = None,
    ) -> None:
        global _SANDBOX_CREDS_WARNED
        self.client_id = client_id or os.getenv('CDEK_CLIENT_ID', '')
        self.client_secret = client_secret or os.getenv('CDEK_CLIENT_SECRET', '')
        use_test = os.getenv('CDEK_TEST', 'true').lower() in ('1', 'true', 'yes')
        # Fallback to CDEK official public test sandbox credentials if in test mode
        if use_test:
            if not self.client_id or not self.client_secret:
                if not _SANDBOX_CREDS_WARNED:
                    logger.warning(
                        'CDEK_CLIENT_ID/CDEK_CLIENT_SECRET not set; using public CDEK sandbox credentials (api.edu.cdek.ru).'
                    )
                    _SANDBOX_CREDS_WARNED = True
            self.client_id = self.client_id or 'EMscdxiCwHGtfAEbgMV2PFl84dmmu40T'
            self.client_secret = self.client_secret or 'PjLZkKBECIzEzNmKGsqqiMinMDA5ecDn'

        self.base_url = base_url or (
            os.getenv('CDEK_BASE_URL')
            or (TEST_BASE_URL if use_test else DEFAULT_BASE_URL)
        )
        self.from_city_code = int(
            from_city_code
            or os.getenv('CDEK_FROM_CITY_CODE', '44')  # Moscow default
        )
        self._token: str | None = None
        self._token_expires_at: float = 0
        self._token_lock = threading.RLock()
        self._cache_lock = threading.RLock()
        self._city_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._pvz_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
        self._session.mount('https://', adapter)
        self._session.mount('http://', adapter)
        if not self.client_id or not self.client_secret:
            raise ValueError('CDEK_CLIENT_ID and CDEK_CLIENT_SECRET are required')

    def clear_cache(self) -> None:
        """Clear in-process city and pickup-point TTL caches."""
        with self._cache_lock:
            self._city_cache.clear()
            self._pvz_cache.clear()

    def _http_post(self, url: str, **kwargs: Any):
        if requests.post is not _ORIG_REQUESTS_POST:
            return requests.post(url, **kwargs)
        return self._session.post(url, **kwargs)

    def _http_get(self, url: str, **kwargs: Any):
        if requests.get is not _ORIG_REQUESTS_GET:
            return requests.get(url, **kwargs)
        return self._session.get(url, **kwargs)

    def _http_request(self, method: str, url: str, **kwargs: Any):
        if requests.request is not _ORIG_REQUESTS_REQUEST:
            return requests.request(method, url, **kwargs)
        return self._session.request(method, url, **kwargs)

    def _authenticate(self, *, force_refresh: bool = False) -> str:
        with self._token_lock:
            if not force_refresh and self._token and time.time() < self._token_expires_at - 30:
                return self._token
            response = self._http_post(
                urljoin(self.base_url, 'oauth/token'),
                data={
                    'grant_type': 'client_credentials',
                    'client_id': self.client_id,
                    'client_secret': self.client_secret,
                },
                timeout=20,
            )
            if not response.ok:
                raise CdekError(f'CDEK auth failed: {response.status_code} {response.text}')
            data = response.json()
            self._token = data['access_token']
            self._token_expires_at = time.time() + int(data.get('expires_in', 3600))
            return self._token

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = self._authenticate()
        url = urljoin(self.base_url, path.lstrip('/'))
        response = self._http_request(
            method,
            url,
            headers={'Authorization': f'Bearer {token}'},
            json=json,
            params=params,
            timeout=30,
        )
        if response.status_code == 401:
            logger.info('CDEK API returned 401 for %s %s; refreshing OAuth token and retrying once', method, path)
            token = self._authenticate(force_refresh=True)
            response = self._http_request(
                method,
                url,
                headers={'Authorization': f'Bearer {token}'},
                json=json,
                params=params,
                timeout=30,
            )
        if not response.ok:
            raise CdekError(f'CDEK {method} {path}: {response.status_code} {response.text}')
        if not response.content:
            return {}
        return response.json()

    def autocomplete_cities(self, query: str = '', *, country_code: str = 'RU') -> list[dict[str, Any]]:
        q = (query or '').strip()
        cc = (country_code or 'RU').strip().upper()
        if not q:
            q = 'Москва' if cc == 'RU' else 'Минск'
        cache_key = (cc, q.lower())
        now = time.time()
        with self._cache_lock:
            cached = self._city_cache.get(cache_key)
            if cached and now < cached[0]:
                return list(cached[1])
        try:
            # 1. Try modern CDEK v2 suggestions endpoint (supports partial names/prefixes)
            res = self._request('GET', 'location/suggest/cities', params={'name': q, 'country_code': cc})
            if isinstance(res, list) and res:
                cities = []
                for c in res:
                    full = c.get('full_name') or c.get('city') or ''
                    parts = [p.strip() for p in full.split(',') if p.strip()]
                    city_name = parts[0] if parts else (c.get('city') or '')
                    region_name = parts[1] if len(parts) > 1 else (c.get('region') or '')
                    cities.append({
                        'code': c.get('code'),
                        'city': city_name,
                        'region': region_name,
                        'full_name': full,
                        'postal_code': c.get('postal_code', ''),
                        'fias_guid': c.get('city_uuid', ''),
                        'country_code': cc,
                    })
                with self._cache_lock:
                    self._city_cache[cache_key] = (now + _CITY_CACHE_TTL_SECONDS, list(cities))
                return cities
        except Exception as e:
            logger.debug('CDEK suggest/cities failed: %s, falling back to location/cities', e)

        try:
            # 2. Fallback to location/cities
            res = self._request('GET', 'location/cities', params={'city': q, 'country_codes': cc, 'size': 10})
            if isinstance(res, list) and res:
                cities = [
                    {
                        'code': c.get('code'),
                        'city': c.get('city'),
                        'region': c.get('region', ''),
                        'postal_code': c.get('postal_code', ''),
                        'fias_guid': c.get('fias_guid', ''),
                        'country_code': cc,
                    }
                    for c in res
                ]
                with self._cache_lock:
                    self._city_cache[cache_key] = (now + _CITY_CACHE_TTL_SECONDS, list(cities))
                return cities
        except Exception as e:
            logger.warning('CDEK location/cities failed: %s', e)
        # Fallback to predefined cities (do not cache fallback values)
        from market_base.delivery.fake import FakeDeliveryProvider
        return FakeDeliveryProvider().autocomplete_cities(q, country_code=cc)

    def find_city_code(self, city_name: str, *, country_code: str = 'RU') -> int | None:
        q = (city_name or '').strip()
        if not q:
            return None
        cities = self.autocomplete_cities(q, country_code=country_code)
        for c in cities:
            if c.get('city', '').lower() == q.lower() and c.get('code'):
                return int(c['code'])
        if cities and cities[0].get('code'):
            return int(cities[0]['code'])
        return None

    def get_pickup_points(self, city_code_or_name: str = '', *, country_code: str = 'RU') -> list[dict[str, Any]]:
        cc = (country_code or 'RU').strip().upper()
        cache_key = (cc, str(city_code_or_name or '').strip().lower())
        now = time.time()
        with self._cache_lock:
            cached = self._pvz_cache.get(cache_key)
            if cached and now < cached[0]:
                return list(cached[1])

        city_code: int | None = None
        city_name: str = ''
        if str(city_code_or_name).isdigit():
            city_code = int(city_code_or_name)
        elif city_code_or_name:
            city_name = str(city_code_or_name).strip()
            city_code = self.find_city_code(city_name, country_code=cc)

        points: list[dict[str, Any]] = []
        seen_codes: set[str] = set()

        # 1. Fetch from CDEK live RU directory (contains up-to-date points like NLCH9)
        if city_code and cc == 'RU':
            try:
                resp = self._http_get(
                    f'https://integration.cdek.ru/pvzlist/v1/json?cityid={city_code}',
                    timeout=5,
                )
                if resp.ok:
                    data = resp.json()
                    pvz_list = data.get('pvz', [])
                    if isinstance(pvz_list, dict):
                        pvz_list = [pvz_list]
                    for p in pvz_list:
                        code = str(p.get('code', '')).strip()
                        if not code or code in seen_codes:
                            continue
                        seen_codes.add(code)
                        try:
                            lat_val = float(p.get('coordY')) if p.get('coordY') not in (None, '') else None
                            lon_val = float(p.get('coordX')) if p.get('coordX') not in (None, '') else None
                        except (TypeError, ValueError):
                            lat_val, lon_val = None, None
                        pt_dict = {
                            'code': code,
                            'name': p.get('name') or code,
                            'address': p.get('address') or '',
                            'address_full': p.get('fullAddress') or p.get('address') or '',
                            'phone': p.get('phone') or '',
                            'work_time': p.get('workTime') or '',
                            'note': p.get('note') or p.get('addressComment') or '',
                            'country_code': cc,
                            'provider': self.name,
                        }
                        if lat_val is not None and lon_val is not None:
                            pt_dict['lat'] = lat_val
                            pt_dict['lon'] = lon_val
                        points.append(pt_dict)
            except Exception as exc:
                logger.debug('CDEK live pvzlist failed: %s', exc)

        # 2. Query /v2/deliverypoints API
        params: dict[str, Any] = {'country_code': cc}
        if city_code:
            params['city_code'] = city_code
        elif city_name:
            params['city'] = city_name

        try:
            res = self._request('GET', 'deliverypoints', params=params)
            if isinstance(res, list):
                for p in res:
                    code = str(p.get('code', '')).strip()
                    if not code or code in seen_codes:
                        continue
                    seen_codes.add(code)
                    loc = p.get('location') or {}
                    try:
                        lat_val = float(loc.get('latitude')) if loc.get('latitude') not in (None, '') else None
                        lon_val = float(loc.get('longitude')) if loc.get('longitude') not in (None, '') else None
                    except (TypeError, ValueError):
                        lat_val, lon_val = None, None
                    pt_dict = {
                        'code': code,
                        'name': p.get('name') or code,
                        'address': loc.get('address'),
                        'address_full': loc.get('address_full'),
                        'phone': p.get('phones', [{}])[0].get('number', '') if p.get('phones') else '',
                        'work_time': p.get('work_time', ''),
                        'note': p.get('note', ''),
                        'country_code': cc,
                        'provider': self.name,
                    }
                    if lat_val is not None and lon_val is not None:
                        pt_dict['lat'] = lat_val
                        pt_dict['lon'] = lon_val
                    points.append(pt_dict)
        except Exception as e:
            logger.warning('CDEK get_pickup_points failed: %s', e)
        if points:
            with self._cache_lock:
                self._pvz_cache[cache_key] = (now + _PVZ_CACHE_TTL_SECONDS, list(points))
        return points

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
        from_cc = (from_address.country_code or 'RU').strip().upper()
        to_cc = (to_address.country_code or 'RU').strip().upper()
        packages = []
        total_declared = Decimal('0.00')
        has_fragile = False
        for parcel in parcels:
            pkg: dict[str, Any] = {'weight': max(parcel.weight_grams, 1)}
            if parcel.length_cm:
                pkg['length'] = parcel.length_cm
            if parcel.width_cm:
                pkg['width'] = parcel.width_cm
            if parcel.height_cm:
                pkg['height'] = parcel.height_cm
            packages.append(pkg)
            if parcel.declared_value is not None:
                total_declared += Decimal(str(parcel.declared_value))
            if parcel.is_fragile:
                has_fragile = True

        to_loc: dict[str, Any] = {
            'country_code': to_cc,
            'address': to_address.as_single_line() or to_address.city,
            'city': to_address.city,
            'postal_code': to_address.postal_code or None,
        }
        if to_address.city:
            code = self.find_city_code(to_address.city, country_code=to_cc)
            if code:
                to_loc['code'] = code

        from_code = self.from_city_code
        if from_address.city:
            resolved_from = self.find_city_code(from_address.city, country_code=from_cc)
            if resolved_from:
                from_code = resolved_from

        payload: dict[str, Any] = {
            'type': 1,
            'from_location': {
                'country_code': from_cc,
                'code': from_code,
                'address': from_address.address_line or from_address.city,
            },
            'to_location': {
                k: v for k, v in to_loc.items() if v is not None
            },
            'packages': packages or [{'weight': 500}],
        }
        services: list[dict[str, Any]] = []
        if total_declared > Decimal('0.00'):
            services.append({'code': 'INSURANCE', 'parameter': str(total_declared.quantize(Decimal('0.01')))})
        if has_fragile:
            services.append({'code': 'FRAGILE_CARGO'})
        if services:
            payload['services'] = services

        data = self._request('POST', 'calculator/tarifflist', json=payload)
        tariffs = data.get('tariff_codes') or data.get('tariffs') or []

        # Determine destination type (PVZ vs Door delivery)
        addr_line = (to_address.address_line or '').strip()
        is_pvz = bool(
            getattr(to_address, 'is_pvz', False)
            or bool(getattr(to_address, 'pvz_code', ''))
            or addr_line.upper().startswith('ПВЗ')
            or 'пвз' in addr_line.lower()
        )

        rates: list[DeliveryRate] = []
        for tariff in tariffs:
            tariff_code = tariff.get('tariff_code') or tariff.get('code')
            if tariff_code is None:
                continue

            delivery_mode = tariff.get('delivery_mode')
            tariff_name = str(tariff.get('tariff_name') or tariff.get('name') or tariff_code).strip()
            name_lower = tariff_name.lower()

            # Rule 1: Origin MUST be warehouse (exclude door pickup modes 1, 2, 6)
            if delivery_mode is not None:
                if delivery_mode in (1, 2, 6):
                    continue
            elif name_lower.startswith('дверь-'):
                continue

            # Rule 2: Destination filtering (PVZ vs Door)
            # Never remove warehouse-to-warehouse (modes 4, 7); remove door delivery (mode 3) ONLY if PVZ is explicitly selected.
            if is_pvz:
                if delivery_mode is not None:
                    if delivery_mode == 3:
                        continue
                elif 'склад-дверь' in name_lower or (name_lower.endswith('-дверь') or ' дверь' in name_lower):
                    continue

            price = Decimal(str(tariff.get('delivery_sum') or tariff.get('sum') or '0'))
            rate = DeliveryRate(
                rate_id=str(tariff_code),
                provider=self.name,
                service_name=tariff_name,
                price=price,
                currency='RUB',
                min_days=tariff.get('period_min'),
                max_days=tariff.get('period_max'),
                meta=dict(tariff),
            )
            if schedule and hasattr(schedule, 'apply_to_rate'):
                rate = schedule.apply_to_rate(rate)
            rates.append(rate)

        rates.sort(key=lambda r: r.price)
        return rates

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
        to_cc = (recipient.country_code or 'RU').strip().upper()
        from_cc = ((sender.country_code if sender else 'RU') or 'RU').strip().upper()
        packages = []
        total_declared = Decimal('0.00')
        has_fragile = False
        manifest_items = list(items) if items else None
        for idx, parcel in enumerate(parcels, start=1):
            cost_val = float(parcel.declared_value) if parcel.declared_value is not None else 0.0
            if parcel.declared_value is not None:
                total_declared += Decimal(str(parcel.declared_value))
            if parcel.is_fragile:
                has_fragile = True
            if manifest_items and idx == 1:
                pkg_items = [
                    {
                        'name': str(it.get('name') or f'Order {order_ref}')[:255],
                        'ware_key': str(it.get('ware_key') or it.get('sku') or f'{order_ref}-{i}'),
                        'payment': {'value': float(it.get('payment_value', 0))},
                        'cost': float(it.get('cost', cost_val)),
                        'amount': int(it.get('amount') or it.get('quantity') or 1),
                        'weight': max(int(it.get('weight_grams') or parcel.weight_grams), 1),
                    }
                    for i, it in enumerate(manifest_items, start=1)
                ]
            else:
                pkg_items = [
                    {
                        'name': f'Order {order_ref}',
                        'ware_key': order_ref,
                        'payment': {'value': 0},
                        'cost': cost_val,
                        'amount': 1,
                        'weight': max(parcel.weight_grams, 1),
                    }
                ]
            packages.append(
                {
                    'number': str(idx),
                    'weight': max(parcel.weight_grams, 1),
                    'length': parcel.length_cm or 10,
                    'width': parcel.width_cm or 10,
                    'height': parcel.height_cm or 10,
                    'items': pkg_items,
                }
            )

        payload: dict[str, Any] = {
            'type': 1,
            'number': order_ref,
            'tariff_code': int(rate_id),
            'recipient': {
                'name': recipient.full_name or 'Recipient',
                'phones': [{'number': recipient.phone or '+70000000000'}],
            },
            'to_location': {
                'country_code': to_cc,
                'address': recipient.as_single_line(),
                'city': recipient.city,
                'postal_code': recipient.postal_code or None,
            },
            'packages': packages or [
                {
                    'number': '1',
                    'weight': 500,
                    'length': 10,
                    'width': 10,
                    'height': 10,
                    'items': [
                        {
                            'name': f'Order {order_ref}',
                            'ware_key': order_ref,
                            'payment': {'value': 0},
                            'cost': 0,
                            'amount': 1,
                            'weight': 500,
                        }
                    ],
                }
            ],
        }
        payload['to_location'] = {
            k: v for k, v in payload['to_location'].items() if v is not None
        }
        if recipient.pvz_code:
            payload['delivery_point'] = recipient.pvz_code
        services: list[dict[str, Any]] = []
        if total_declared > Decimal('0.00'):
            services.append({'code': 'INSURANCE', 'parameter': str(total_declared.quantize(Decimal('0.01')))})
        if has_fragile:
            services.append({'code': 'FRAGILE_CARGO'})
        if services:
            payload['services'] = services
        if sender:
            payload['from_location'] = {
                'country_code': from_cc,
                'address': sender.as_single_line(),
                'city': sender.city,
            }
        else:
            payload['from_location'] = {'country_code': from_cc, 'code': self.from_city_code}

        data = self._request('POST', 'orders', json=payload)
        entity = data.get('entity') or data
        requests_info = data.get('requests') or []
        uuid_val = entity.get('uuid') or (requests_info[0].get('request_uuid') if requests_info else '')
        tracking = entity.get('cdek_number') or entity.get('number') or str(uuid_val)
        return Shipment(
            shipment_id=str(uuid_val),
            tracking_number=str(tracking),
            provider=self.name,
            status='created',
            meta=data,
        )

    def get_label(self, shipment_id: str) -> bytes:
        """Create a CDEK print form for ``shipment_id`` and download PDF bytes."""
        created = self._request(
            'POST',
            'print/orders',
            json={'orders': [{'order_uuid': shipment_id}], 'copy_count': 1},
        )
        entity = created.get('entity') or {}
        print_uuid = entity.get('uuid')
        if not print_uuid:
            raise CdekError(f'CDEK print/orders did not return form UUID for {shipment_id}')
        info = self._request('GET', f'print/orders/{print_uuid}')
        pdf_url = (info.get('entity') or {}).get('url') or ''
        if not pdf_url:
            raise CdekError(f'CDEK print form {print_uuid} has no download URL yet')
        token = self._authenticate()
        resp = self._http_get(pdf_url, headers={'Authorization': f'Bearer {token}'}, timeout=30)
        if not resp.ok:
            raise CdekError(f'CDEK label download failed: {resp.status_code}')
        return resp.content

    def cancel_shipment(self, shipment_id: str) -> bool:
        """Cancel a CDEK order by UUID."""
        data = self._request('DELETE', f'orders/{shipment_id}')
        requests_info = data.get('requests') or []
        if requests_info:
            return str(requests_info[0].get('state', '')).upper() not in ('INVALID', 'ERROR')
        return True

    def track(self, tracking_number: str) -> TrackingInfo:
        data = self._request('GET', f'orders/{tracking_number}')
        entity = data.get('entity') or data
        statuses = entity.get('statuses') or []
        latest = statuses[-1] if statuses else {}
        return TrackingInfo(
            tracking_number=tracking_number,
            status=str(latest.get('code') or entity.get('status') or 'unknown'),
            description=str(latest.get('name') or latest.get('date_time') or ''),
            events=list(statuses),
        )

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent:
        del headers, raw_body
        attrs = payload.get('attributes') if isinstance(payload.get('attributes'), Mapping) else {}
        raw_status = str(attrs.get('code') or payload.get('status') or 'UNKNOWN').strip().upper()
        normalized = _CDEK_STATUS_MAP.get(raw_status, 'in_transit')
        event_uuid = str(payload.get('uuid') or '')
        tracking = str(attrs.get('cdek_number') or attrs.get('number') or payload.get('cdek_number') or '')
        order_ref = str(attrs.get('number') or attrs.get('order_id') or '')
        occurred = str(payload.get('date_time') or attrs.get('status_date_time') or '')
        return DeliveryWebhookEvent(
            provider=self.name,
            event_id=f'cdek:{event_uuid or tracking}:{raw_status}',
            tracking_number=tracking,
            external_order_id=order_ref,
            normalized_status=normalized,
            raw_status=raw_status,
            occurred_at=occurred,
            raw=dict(payload),
        )
