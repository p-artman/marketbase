"""In-memory DeliveryProvider for unit tests."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from market_base.core.types import Address, Parcel
from market_base.delivery.protocol import (
    DeliveryRate,
    DeliveryWebhookEvent,
    Shipment,
    TrackingInfo,
)

_RU_CITIES = [
    {'code': 1081, 'city': 'Нальчик', 'region': 'Кабардино-Балкарская Респ.', 'postal_code': '360000', 'country_code': 'RU'},
    {'code': 44, 'city': 'Москва', 'region': 'Москва', 'postal_code': '101000', 'country_code': 'RU'},
    {'code': 137, 'city': 'Санкт-Петербург', 'region': 'Санкт-Петербург', 'postal_code': '190000', 'country_code': 'RU'},
    {'code': 424, 'city': 'Казань', 'region': 'Татарстан', 'postal_code': '420000', 'country_code': 'RU'},
    {'code': 270, 'city': 'Новосибирск', 'region': 'Новосибирская обл.', 'postal_code': '630000', 'country_code': 'RU'},
    {'code': 267, 'city': 'Екатеринбург', 'region': 'Свердловская обл.', 'postal_code': '620000', 'country_code': 'RU'},
    {'code': 435, 'city': 'Нижний Новгород', 'region': 'Нижегородская обл.', 'postal_code': '603000', 'country_code': 'RU'},
    {'code': 445, 'city': 'Самара', 'region': 'Самарская обл.', 'postal_code': '443000', 'country_code': 'RU'},
    {'code': 293, 'city': 'Краснодар', 'region': 'Краснодарский край', 'postal_code': '350000', 'country_code': 'RU'},
]

_BY_CITIES = [
    {'code': 9220, 'city': 'Минск', 'region': 'Минская обл.', 'postal_code': '220000', 'country_code': 'BY'},
    {'code': 9236, 'city': 'Брест', 'region': 'Брестская обл.', 'postal_code': '224000', 'country_code': 'BY'},
    {'code': 9238, 'city': 'Гомель', 'region': 'Гомельская обл.', 'postal_code': '246000', 'country_code': 'BY'},
    {'code': 9237, 'city': 'Гродно', 'region': 'Гродненская обл.', 'postal_code': '230000', 'country_code': 'BY'},
    {'code': 9239, 'city': 'Витебск', 'region': 'Витебская обл.', 'postal_code': '210000', 'country_code': 'BY'},
    {'code': 9240, 'city': 'Могилёв', 'region': 'Могилёвская обл.', 'postal_code': '212000', 'country_code': 'BY'},
]


class FakeDeliveryProvider:
    name = 'fake'
    supported_countries: tuple[str, ...] = ('RU', 'BY')

    def calculate_rates(
        self,
        *,
        from_address: Address,
        to_address: Address,
        parcels: Sequence[Parcel],
        schedule: Any | None = None,
        **kwargs: Any,
    ) -> list[DeliveryRate]:
        del from_address, parcels, kwargs
        cc = (to_address.country_code or 'RU').strip().upper()
        country_surcharge = Decimal('250.00') if cc == 'BY' else Decimal('0.00')
        rates = [
            DeliveryRate(
                rate_id='fake-standard',
                provider=self.name,
                service_name=f'Standard to {to_address.city}',
                price=Decimal('350.00') + country_surcharge,
                min_days=4 if cc == 'BY' else 3,
                max_days=9 if cc == 'BY' else 7,
                meta={'country_code': cc, 'delivery_type': 'pvz'},
            ),
            DeliveryRate(
                rate_id='fake-express',
                provider=self.name,
                service_name=f'Express to {to_address.city}',
                price=Decimal('650.00') + country_surcharge,
                min_days=2 if cc == 'BY' else 1,
                max_days=4 if cc == 'BY' else 2,
                meta={'country_code': cc, 'delivery_type': 'courier'},
            ),
        ]
        if schedule and hasattr(schedule, 'apply_to_rate'):
            rates = [schedule.apply_to_rate(r) for r in rates]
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
        del recipient, parcels, sender, items
        tracking = f'FAKE{uuid.uuid4().hex[:10].upper()}'
        return Shipment(
            shipment_id=str(uuid.uuid4()),
            tracking_number=tracking,
            provider=self.name,
            status='created',
            meta={'order_ref': order_ref, 'rate_id': rate_id},
        )

    def get_label(self, shipment_id: str) -> bytes:
        del shipment_id
        return b'%PDF-1.4\n%fake-label'

    def cancel_shipment(self, shipment_id: str) -> bool:
        return bool(shipment_id)

    def track(self, tracking_number: str) -> TrackingInfo:
        return TrackingInfo(
            tracking_number=tracking_number,
            status='in_transit',
            description='Fake shipment in transit',
            events=[{'code': 'CREATED'}, {'code': 'IN_TRANSIT'}],
        )

    def autocomplete_cities(
        self,
        query: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        cc = (country_code or 'RU').strip().upper()
        if cc == 'BY':
            cities = [dict(c) for c in _BY_CITIES]
        elif cc == 'RU':
            cities = [dict(c) for c in _RU_CITIES]
        else:
            return []
        q = (query or '').strip().lower()
        if not q:
            return cities
        return [c for c in cities if q in c['city'].lower() or q in c['region'].lower()]

    def get_pickup_points(
        self,
        city_code_or_name: str = '',
        *,
        country_code: str = 'RU',
    ) -> list[dict[str, Any]]:
        cc = (country_code or 'RU').strip().upper()
        if cc == 'BY':
            city = city_code_or_name or 'Минск'
            return [
                {
                    'code': 'MINSK1',
                    'name': 'ПВЗ Минск Центр',
                    'address': f'{city}, пр-т Независимости, 18',
                    'address_full': f'г. {city}, пр-т Независимости, 18',
                    'postal_code': '220030',
                    'phone': '+375170000000',
                    'lat': 53.8986,
                    'lon': 27.5542,
                    'country_code': 'BY',
                    'provider': self.name,
                },
                {
                    'code': 'MINSK2',
                    'name': 'ПВЗ Минск Вокзал',
                    'address': f'{city}, ул. Бобруйская, 6',
                    'address_full': f'г. {city}, ул. Бобруйская, 6',
                    'postal_code': '220006',
                    'phone': '+375170000001',
                    'lat': 53.8906,
                    'lon': 27.5546,
                    'country_code': 'BY',
                    'provider': self.name,
                },
            ]
        city = city_code_or_name or 'Город'
        city_norm = str(city).strip().lower().replace('ё', 'е')
        if 'нальчик' in city_norm or city_norm == '1081':
            return [
                {
                    'code': 'NLCH9',
                    'name': 'На пр-те Кулиева, 2',
                    'address': 'пр-т Кулиева, 2',
                    'address_full': '360051, г. Нальчик, пр-т Кулиева, 2',
                    'postal_code': '360051',
                    'city_code': 1081,
                    'phone': '+78662000001',
                    'lat': 43.4735,
                    'lon': 43.5892,
                    'country_code': cc,
                    'provider': self.name,
                },
                {
                    'code': 'NLCH1',
                    'name': 'На пр-те Ленина, 36',
                    'address': 'пр-т Ленина, 36',
                    'address_full': '360000, г. Нальчик, пр-т Ленина, 36',
                    'postal_code': '360000',
                    'city_code': 1081,
                    'phone': '+78662000002',
                    'lat': 43.4858,
                    'lon': 43.6119,
                    'country_code': cc,
                    'provider': self.name,
                },
            ]
        return [
            {
                'code': 'PVZ1',
                'name': 'ПВЗ Центральный',
                'address': f'{city}, ул. Ленина, 10',
                'phone': '+78001000000',
                'lat': 55.7558,
                'lon': 37.6173,
                'country_code': cc,
                'provider': self.name,
            },
            {
                'code': 'PVZ2',
                'name': 'ПВЗ Северный',
                'address': f'{city}, пр. Мира, 25',
                'phone': '+78001000000',
                'lat': 55.7812,
                'lon': 37.6331,
                'country_code': cc,
                'provider': self.name,
            },
        ]

    def parse_webhook(
        self,
        payload: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> DeliveryWebhookEvent:
        del headers, raw_body
        raw_status = str(payload.get('status') or 'in_transit')
        return DeliveryWebhookEvent(
            provider=self.name,
            event_id=str(payload.get('event_id') or uuid.uuid4().hex),
            tracking_number=str(payload.get('tracking_number') or ''),
            external_order_id=str(payload.get('order_id') or ''),
            normalized_status=raw_status.lower(),
            raw_status=raw_status,
            occurred_at=str(payload.get('occurred_at') or ''),
            raw=dict(payload),
        )
