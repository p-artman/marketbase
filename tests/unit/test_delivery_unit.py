"""Unit tests for market_base.delivery (protocol, factory, fake, yandex_delivery, fivepost, cdek, schedule)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.types import Address, Parcel
from market_base.delivery.yandex_delivery import YandexDeliveryProvider
from market_base.delivery.cdek import CdekError, CdekProvider
from market_base.delivery.factory import (
    get_available_providers,
    get_delivery_provider,
    set_delivery_provider,
)
from market_base.delivery.fake import FakeDeliveryProvider
from market_base.delivery.fivepost import FivePostProvider
from market_base.delivery.protocol import DeliveryProvider, DeliveryRate, Shipment, TrackingInfo
from market_base.delivery.schedule import DeliveryTimeline, DispatchSchedule

pytestmark = pytest.mark.spec_delivery


def _addrs() -> tuple[Address, Address, list[Parcel]]:
    return (
        Address(city='Нальчик', address_line='пр-т Кулиева, 2', postal_code='360051'),
        Address(city='Москва', address_line='ул. Тверская, 1', postal_code='101000'),
        [Parcel(weight_grams=700)],
    )


def test_factory_and_fake_delivery_provider():
    fake = FakeDeliveryProvider()
    assert isinstance(fake, DeliveryProvider)
    set_delivery_provider(fake)
    try:
        assert get_delivery_provider() is fake
        assert 'cdek' in get_available_providers()
    finally:
        set_delivery_provider(None)

    origin, dest, parcels = _addrs()
    schedule = DispatchSchedule()
    rates = fake.calculate_rates(from_address=origin, to_address=dest, parcels=parcels, schedule=schedule)
    assert len(rates) == 2
    assert isinstance(rates[0], DeliveryRate)
    assert 'formatted_timeline' in rates[0].meta

    shipment = fake.create_shipment(order_ref='1', rate_id=rates[0].rate_id, recipient=dest, parcels=parcels)
    assert isinstance(shipment, Shipment)
    info = fake.track(shipment.tracking_number)
    assert isinstance(info, TrackingInfo)
    assert info.tracking_number == shipment.tracking_number
    assert fake.autocomplete_cities('моск')
    assert len(fake.autocomplete_cities('')) >= 5
    assert len(fake.get_pickup_points('Москва')) == 2


def test_yandex_delivery_and_fivepost_offline_fallbacks(monkeypatch):
    monkeypatch.delenv('YANDEX_DELIVERY_TOKEN', raising=False)
    assert 'boxberry' not in get_available_providers()
    assert 'boxberry' not in get_available_providers(include_deprecated=True)
    assert 'yandex_delivery' in get_available_providers(include_deprecated=True)
    with pytest.raises(ValueError):
        get_delivery_provider('boxberry')

    yd = YandexDeliveryProvider(token='')
    assert yd.autocomplete_cities('моск')
    pts = yd.get_pickup_points('Нальчик')
    assert pts and pts[0]['code'].startswith('YD_') and isinstance(pts[0]['lat'], float)

    origin, dest, parcels = _addrs()
    fp = FivePostProvider(base_url='https://api.fivepost.example/')
    assert fp.autocomplete_cities('моск')
    assert fp.get_pickup_points('Москва')
    assert fp.calculate_rates(from_address=origin, to_address=dest, parcels=parcels)
    fp_ship = fp.create_shipment(order_ref='3', rate_id='fp-1', recipient=dest, parcels=parcels)
    assert fp_ship.provider == 'fivepost'
    assert fp.track(fp_ship.tracking_number).tracking_number == fp_ship.tracking_number


def test_cdek_provider_methods_and_error_paths():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=44)
    provider.clear_cache()

    tok = MagicMock(ok=True, status_code=200, content=b'{"access_token":"t","expires_in":3600}')
    tok.json.return_value = {'access_token': 't', 'expires_in': 3600}

    def fake_req(method, url, **kwargs):
        r = MagicMock(ok=True, status_code=200, content=b'{}')
        if 'cities' in url:
            r.json.return_value = [{'code': 44, 'city': 'Москва', 'region': 'Москва', 'country_code': 'RU'}]
        elif 'deliverypoints' in url:
            r.json.return_value = [{'code': 'MSK1', 'name': 'ПВЗ 1', 'location': {'city_code': 44, 'address': 'Тверская'}}]
        elif 'tarifflist' in url:
            r.json.return_value = {
                'tariff_codes': [
                    {'tariff_code': 136, 'tariff_name': 'Посылка склад-склад', 'delivery_sum': 320, 'period_min': 2, 'period_max': 4, 'delivery_mode': 4}
                ]
            }
        elif 'orders' in url and method == 'POST':
            r.json.return_value = {'entity': {'uuid': 'uuid-1', 'cdek_number': '100500'}}
        elif 'orders' in url:
            r.json.return_value = {'entity': {'cdek_number': '100500', 'statuses': [{'code': 'ACCEPTED', 'name': 'Принят'}]}}
        else:
            r.json.return_value = {}
        return r

    origin, dest, parcels = _addrs()
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', side_effect=fake_req),
    ):
        assert provider.find_city_code('Москва') == 44
        assert len(provider.autocomplete_cities('Москва')) == 1
        assert len(provider.get_pickup_points('Москва')) == 1
        rates = provider.calculate_rates(from_address=origin, to_address=dest, parcels=parcels)
        assert rates and rates[0].provider == 'cdek'
        ship = provider.create_shipment(order_ref='ORD-1', rate_id='136', recipient=dest, parcels=parcels, sender=origin)
        assert ship.provider == 'cdek'
        track = provider.track('100500')
        assert track.tracking_number == '100500'

    bad_tok = MagicMock(ok=False, status_code=500, text='boom')
    with patch.object(provider._session, 'post', return_value=bad_tok):
        provider._token = None
        with pytest.raises(CdekError):
            provider._request('GET', 'orders')


def test_dispatch_schedule_weekend_shift_and_apply_to_rate():
    schedule = DispatchSchedule(working_days=(0, 1, 2, 3, 4), default_offset_days=1)
    # 2027-01-02 is Saturday -> next working day is Monday 2027-01-04
    saturday = datetime.date(2027, 1, 2)
    dispatch = schedule.get_dispatch_date(saturday)
    assert dispatch == datetime.date(2027, 1, 4)
    assert schedule.get_dispatch_offset_days(saturday) == 2

    tl = schedule.calculate_timeline(min_transit_days=3, max_transit_days=5, current_date=saturday)
    assert isinstance(tl, DeliveryTimeline)
    assert tl.min_total_days == 5
    assert tl.max_total_days == 7
    assert 'Срок: 5–7 дн.' in tl.formatted_timeline

    rate = DeliveryRate(rate_id='r1', provider='cdek', service_name='ПВЗ', price=Decimal('300.00'), min_days=3, max_days=5)
    updated = schedule.apply_to_rate(rate, current_date=saturday)
    assert updated.min_days == 5
    assert updated.max_days == 7
    assert updated.meta['dispatch_date'] == '2027-01-04'


def test_cdek_nalchik_lookup_live_and_offline_fallback():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=1081)
    provider.clear_cache()

    # 1. Offline / unreachable API -> deterministic Nalchik city & PVZ fallback (never cached)
    with patch.object(provider._session, 'post', side_effect=RuntimeError('offline')):
        cities_raw = provider.autocomplete_cities('Нальчик')
        cities_prefix = provider.autocomplete_cities('г. НАЛЬЧИК  ')
        assert any(c['city'] == 'Нальчик' and c['code'] == 1081 for c in cities_raw)
        assert any(c['city'] == 'Нальчик' and c['code'] == 1081 for c in cities_prefix)
        assert provider.find_city_code('г. Нальчик') == 1081

        pts_name = provider.get_pickup_points('Нальчик')
        pts_prefixed = provider.get_pickup_points('  г. НАЛЬЧИК  ')
        pts_code = provider.get_pickup_points('1081')
        assert len(pts_name) >= 3
        assert any(p['code'] == 'NLCH9' for p in pts_name)
        assert all(p['provider'] == 'cdek' and p['city_code'] == 1081 and p['postal_code'] for p in pts_name)
        assert all(isinstance(p['lat'], float) and isinstance(p['lon'], float) for p in pts_name)
        assert len(pts_prefixed) == len(pts_name)
        assert len(pts_code) == len(pts_name)

    # 2. Live API v2 receives valid 'city_code' (never invalid 'city') and falls back cleanly when sandbox returns []
    provider.clear_cache()
    captured_params: list[tuple[str, dict | None]] = []
    tok = MagicMock(ok=True, status_code=200, content=b'{"access_token":"t","expires_in":3600}')
    tok.json.return_value = {'access_token': 't', 'expires_in': 3600}

    def empty_pvz_request(method, url, **kwargs):
        captured_params.append((url, kwargs.get('params')))
        r = MagicMock(ok=True, status_code=200, content=b'[]')
        if 'location/suggest/cities' in url:
            r.json.return_value = [{'code': 1081, 'full_name': 'Нальчик, Кабардино-Балкарская Респ., Россия', 'postal_code': '360000'}]
        else:
            r.json.return_value = []
        return r

    legacy_empty = MagicMock(ok=True, status_code=200, content=b'{}')
    legacy_empty.json.return_value = {'pvz': []}
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', side_effect=empty_pvz_request),
        patch.object(provider._session, 'get', return_value=legacy_empty),
    ):
        pts_fallback = provider.get_pickup_points('Нальчик')
    assert any(p['code'] == 'NLCH9' for p in pts_fallback)
    dp_calls = [p for u, p in captured_params if 'deliverypoints' in u]
    assert dp_calls and dp_calls[0].get('city_code') == 1081
    assert 'city' not in dp_calls[0]

    # 3. FakeDeliveryProvider also returns Nalchik city and NLCH9 PVZ
    fake = FakeDeliveryProvider()
    assert any(c['city'] == 'Нальчик' and c['code'] == 1081 for c in fake.autocomplete_cities('Нальчик'))
    fake_pts = fake.get_pickup_points('Нальчик')
    assert len(fake_pts) == 2 and any(p['code'] == 'NLCH9' for p in fake_pts)
