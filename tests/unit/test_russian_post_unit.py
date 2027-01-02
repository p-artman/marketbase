"""Unit tests for market_base.delivery.russian_post (Otpravka API, public Tariff API, BY, PDF labels)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.types import Address, Parcel
from market_base.delivery.protocol import DeliveryProvider
from market_base.delivery.russian_post import RussianPostError, RussianPostProvider
from market_base.delivery.schedule import DispatchSchedule

pytestmark = pytest.mark.spec_delivery


def _mock_resp(payload: dict | list | bytes, *, ok: bool = True, status_code: int = 200) -> MagicMock:
    r = MagicMock(ok=ok, status_code=status_code)
    if isinstance(payload, bytes):
        r.content = payload
    else:
        r.content = b'{}'
        r.json.return_value = payload
    return r


def test_russian_post_satisfies_protocol():
    provider = RussianPostProvider(from_index='360000')
    assert isinstance(provider, DeliveryProvider)
    assert provider.name == 'russian_post'
    assert provider.supported_countries == ('RU', 'BY')


def test_russian_post_otpravka_tariff_ru_and_by_with_fragile_and_declared_value():
    provider = RussianPostProvider(access_token='rp-tok', user_key='dXNlcjpwYXNz', from_index='360000')
    captured: list[dict] = []

    def fake_request(method, url, **kwargs):
        captured.append({'method': method, 'url': url, 'json': kwargs.get('json'), 'headers': kwargs.get('headers')})
        return _mock_resp({'total-rate': 35000, 'total-vat': 7000, 'delivery-time': {'min-days': 3, 'max-days': 6}})

    origin = Address(city='Нальчик', address_line='пр-т Кулиева, 2', postal_code='360000')
    dest_ru = Address(city='Москва', address_line='ул. Тверская, 1', postal_code='101000', country_code='RU')
    dest_by = Address(city='Минск', address_line='пр-т Независимости, 10', postal_code='220030', country_code='BY')
    parcels = [Parcel(weight_grams=600, length_cm=20, width_cm=15, height_cm=10, declared_value=Decimal('2500.00'), is_fragile=True)]

    with patch.object(provider._session, 'request', side_effect=fake_request):
        rates_ru = provider.calculate_rates(
            from_address=origin,
            to_address=dest_ru,
            parcels=parcels,
            schedule=DispatchSchedule(),
        )
        assert len(rates_ru) == 2
        assert rates_ru[0].price == Decimal('420.00')
        assert rates_ru[0].meta['source'] == 'otpravka'
        assert rates_ru[0].meta['is_fragile'] is True
        assert captured[0]['headers']['Authorization'] == 'AccessToken rp-tok'
        assert captured[0]['headers']['X-User-Authorization'] == 'Basic dXNlcjpwYXNz'
        assert captured[0]['json']['declared-value'] == 250000
        assert captured[0]['json']['fragile'] is True

        captured.clear()
        rates_by = provider.calculate_rates(from_address=origin, to_address=dest_by, parcels=parcels)
        assert len(rates_by) == 2
        assert any(c['json'].get('mail-direct') == 112 for c in captured)
        assert any(r.meta['mail_type'] == 'SMALL_PACKET' for r in rates_by)


def test_russian_post_public_tariff_fallback_without_credentials():
    provider = RussianPostProvider(access_token='', user_key='', from_index='360000')
    captured_params: list[dict] = []

    def fake_get(url, **kwargs):
        captured_params.append(kwargs.get('params') or {})
        return _mock_resp({'paynds': 48500, 'delivery': {'min': 5, 'max': 9}})

    origin = Address(city='Нальчик', address_line='Склад', postal_code='360000')
    dest_by = Address(city='Минск', address_line='пр-т Независимости, 10', country_code='BY')
    parcels = [Parcel(weight_grams=500, declared_value=Decimal('1500.00'), is_fragile=True)]

    with patch.object(provider._session, 'get', side_effect=fake_get):
        rates = provider.calculate_rates(from_address=origin, to_address=dest_by, parcels=parcels)
    assert len(rates) == 2
    assert rates[0].price == Decimal('485.00')
    assert rates[0].meta['source'] == 'tariff_public'
    assert all(p.get('country') == 112 for p in captured_params)
    assert all(p.get('service') == '4' for p in captured_params)


def test_russian_post_offices_shipment_labels_cancel_track_and_webhook():
    provider = RussianPostProvider(access_token='tok', user_key='dXNlcjpwYXNz', from_index='360000')
    provider.clear_cache()

    def fake_request(method, url, **kwargs):
        if 'postoffice/1.0/by-address' in url:
            return _mock_resp({'postoffices': [{'postal-code': '360051', 'address-source': 'пр-т Кулиева, 16'}]})
        if '1.0/clean/address' in url:
            return _mock_resp([{'index': '360000', 'place': 'Нальчик', 'region': 'КБР'}])
        if url.endswith('1.0/user/backlog') and method == 'PUT':
            return _mock_resp({'result-ids': [777]})
        if url.endswith('1.0/backlog/777') and method == 'GET':
            return _mock_resp({'id': 777, 'barcode': '36000000123456'})
        if 'f7pdf' in url:
            return _mock_resp(b'%PDF-1.4\n%f7')
        if 'f103pdf' in url:
            return _mock_resp(b'%PDF-1.4\n%f103')
        if url.endswith('1.0/backlog') and method == 'DELETE':
            return _mock_resp({'result-ids': [777]})
        if '1.0/shipment/search' in url:
            return _mock_resp([{'barcode': '36000000123456', 'status': 'ARRIVED'}])
        return _mock_resp({})

    with patch.object(provider._session, 'request', side_effect=fake_request):
        cities = provider.autocomplete_cities('Нальчик', country_code='RU')
        assert cities[0]['postal_code'] == '360000'
        offices = provider.get_pickup_points('Нальчик', country_code='RU')
        assert offices[0]['code'] == '360051'

        dest_by = Address(city='Минск', address_line='ул. Ленина, 1', postal_code='220030', country_code='BY', full_name='Иван', phone='+375291112233')
        ship = provider.create_shipment(
            order_ref='ORD-RP-1',
            rate_id='rp-small_packet-5021',
            recipient=dest_by,
            parcels=[Parcel(weight_grams=400, declared_value=Decimal('1200.00'), is_fragile=True)],
            items=[{'name': 'Брошь', 'quantity': 1, 'cost': 1200, 'weight_grams': 400}],
        )
        assert ship.shipment_id == '777'
        assert ship.tracking_number == '36000000123456'

        assert provider.get_label('777', form_type='f7pdf').startswith(b'%PDF')
        assert provider.get_label('777', form_type='f103pdf').startswith(b'%PDF')
        with pytest.raises(ValueError):
            provider.get_label('777', form_type='invalid')
        assert provider.cancel_shipment('777') is True

        tr = provider.track('36000000123456')
        assert tr.status == 'ready_for_pickup'

    evt = provider.parse_webhook({'barcode': '36000000123456', 'order_num': 'ORD-RP-1', 'status': 'DELIVERED'})
    assert evt.provider == 'russian_post'
    assert evt.normalized_status == 'delivered'
    assert evt.tracking_number == '36000000123456'


def test_russian_post_missing_credentials_errors():
    provider = RussianPostProvider(access_token='', user_key='', tracking_api_key='')
    with pytest.raises(RussianPostError):
        provider.create_shipment(
            order_ref='ORD-1',
            rate_id='rp-postal_parcel-27030',
            recipient=Address(city='Москва', address_line='ул. Ленина, 1'),
            parcels=[Parcel(weight_grams=500)],
        )
    with pytest.raises(RussianPostError):
        provider.track('12345678901234')
    assert provider.autocomplete_cities('Мин', country_code='BY')[0]['city'] == 'Минск'
    assert provider.get_pickup_points('Минск', country_code='BY')[0]['code'] == '220030'
    assert provider.autocomplete_cities('Almaty', country_code='KZ') == []
