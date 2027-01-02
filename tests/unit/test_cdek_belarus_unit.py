"""Unit tests for CDEK Belarus (RU/BY) routing, parcel options, labels, cancellation, and webhooks."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.types import Address, Parcel
from market_base.delivery.cdek import CdekError, CdekProvider
from market_base.delivery.protocol import DeliveryProvider

pytestmark = pytest.mark.spec_delivery


def _mock_resp(payload: dict | list | bytes, *, ok: bool = True, status_code: int = 200) -> MagicMock:
    r = MagicMock(ok=ok, status_code=status_code)
    if isinstance(payload, bytes):
        r.content = payload
    else:
        r.content = b'{}'
        r.json.return_value = payload
    return r


def test_cdek_satisfies_extended_protocol_and_supports_by():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=1081)
    assert isinstance(provider, DeliveryProvider)
    assert provider.supported_countries == ('RU', 'BY')


def test_cdek_autocomplete_and_pickup_points_pass_country_code_by():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=1081)
    provider.clear_cache()
    captured: list[tuple[str, str, dict | None]] = []

    def fake_request(method, url, **kwargs):
        captured.append((method, url, kwargs.get('params')))
        if 'location/suggest/cities' in url:
            return _mock_resp([{'code': 9220, 'full_name': 'Минск, Минская обл., Беларусь', 'postal_code': '220000'}])
        if 'deliverypoints' in url:
            return _mock_resp(
                [
                    {
                        'code': 'MINSK1',
                        'name': 'СДЭК Минск Центр',
                        'location': {'address': 'пр-т Независимости, 18', 'address_full': 'г. Минск, пр-т Независимости, 18'},
                        'phones': [{'number': '+375171234567'}],
                    }
                ]
            )
        return _mock_resp({})

    tok = _mock_resp({'access_token': 'tok-1', 'expires_in': 3600})
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', side_effect=fake_request),
        patch.object(provider._session, 'get') as mock_live_pvz,
    ):
        cities = provider.autocomplete_cities('Минск', country_code='BY')
        assert cities[0]['code'] == 9220
        assert cities[0]['country_code'] == 'BY'

        points = provider.get_pickup_points('9220', country_code='BY')
        assert len(points) == 1
        assert points[0]['code'] == 'MINSK1'
        assert points[0]['country_code'] == 'BY'
        assert points[0]['provider'] == 'cdek'
        # RU-only live pvzlist endpoint must NOT be called for BY
        mock_live_pvz.assert_not_called()

    suggest_call = next(c for c in captured if 'location/suggest/cities' in c[1])
    assert suggest_call[2]['country_code'] == 'BY'
    pvz_call = next(c for c in captured if 'deliverypoints' in c[1])
    assert pvz_call[2]['country_code'] == 'BY'


def test_cdek_belarus_fallback_uses_belarus_cities():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=1081)
    provider.clear_cache()
    with patch.object(provider._session, 'post', side_effect=RuntimeError('offline')):
        cities = provider.autocomplete_cities('Мин', country_code='BY')
    assert cities
    assert cities[0]['city'] == 'Минск'
    assert cities[0]['country_code'] == 'BY'


def test_cdek_calculate_rates_and_create_shipment_by_with_insurance_and_fragile():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/', from_city_code=1081)
    provider.clear_cache()
    sent_json: list[tuple[str, dict | None]] = []

    def fake_request(method, url, **kwargs):
        sent_json.append((url, kwargs.get('json')))
        if 'location/suggest/cities' in url:
            name = (kwargs.get('params') or {}).get('name', '')
            cc = (kwargs.get('params') or {}).get('country_code', '')
            if cc == 'BY':
                return _mock_resp([{'code': 9220, 'full_name': 'Минск, Минская обл.'}])
            return _mock_resp([{'code': 1081, 'full_name': f'{name}, КБР'}])
        if 'calculator/tarifflist' in url:
            return _mock_resp(
                {
                    'tariff_codes': [
                        {'tariff_code': 136, 'tariff_name': 'Посылка склад-склад', 'delivery_mode': 4, 'delivery_sum': 690, 'period_min': 4, 'period_max': 6},
                        {'tariff_code': 137, 'tariff_name': 'Посылка склад-дверь', 'delivery_mode': 3, 'delivery_sum': 890, 'period_min': 4, 'period_max': 7},
                    ]
                }
            )
        if 'print/orders/print-1' in url and method == 'GET':
            return _mock_resp({'entity': {'url': 'https://api.cdek.ru/pdf/print-1.pdf'}})
        if 'print/orders' in url and method == 'POST':
            return _mock_resp({'entity': {'uuid': 'print-1'}})
        if url.endswith('/orders') and 'print/' not in url and method == 'POST':
            return _mock_resp({'entity': {'uuid': 'uuid-by-1', 'cdek_number': '100999'}})
        if url.endswith('/orders/uuid-by-1') and method == 'DELETE':
            return _mock_resp({'requests': [{'state': 'ACCEPTED'}]})
        return _mock_resp({})

    tok = _mock_resp({'access_token': 'tok-by', 'expires_in': 3600})
    pdf_resp = _mock_resp(b'%PDF-1.4\n%cdek-label')
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', side_effect=fake_request),
        patch.object(provider._session, 'get', return_value=pdf_resp),
    ):
        origin = Address(city='Нальчик', address_line='пр-т Кулиева, 2', country_code='RU')
        dest = Address(
            city='Минск',
            address_line='пр-т Независимости, 18',
            country_code='BY',
            pvz_code='MINSK1',
            is_pvz=True,
        )
        parcels = [Parcel(weight_grams=800, length_cm=25, width_cm=20, height_cm=15, declared_value=Decimal('5000.00'), is_fragile=True)]
        rates = provider.calculate_rates(from_address=origin, to_address=dest, parcels=parcels)
        assert len(rates) == 1
        assert rates[0].rate_id == '136'

        tariff_payload = next(p for u, p in sent_json if 'calculator/tarifflist' in u)
        assert tariff_payload['from_location']['country_code'] == 'RU'
        assert tariff_payload['to_location']['country_code'] == 'BY'
        assert tariff_payload['to_location']['code'] == 9220
        svc_codes = {s['code'] for s in tariff_payload['services']}
        assert {'INSURANCE', 'FRAGILE_CARGO'} <= svc_codes

        ship = provider.create_shipment(
            order_ref='ORD-BY-1',
            rate_id='136',
            recipient=dest,
            parcels=parcels,
            sender=origin,
            items=[{'name': 'Керамическая ваза', 'quantity': 1, 'cost': 5000, 'weight_grams': 800}],
        )
        assert ship.shipment_id == 'uuid-by-1'
        assert ship.tracking_number == '100999'
        order_payload = next(p for u, p in sent_json if u.endswith('/orders'))
        assert order_payload['delivery_point'] == 'MINSK1'
        assert order_payload['to_location']['country_code'] == 'BY'
        assert order_payload['packages'][0]['items'][0]['name'] == 'Керамическая ваза'

        label = provider.get_label('uuid-by-1')
        assert label.startswith(b'%PDF')
        assert provider.cancel_shipment('uuid-by-1') is True


def test_cdek_get_label_error_and_parse_webhook():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/')
    tok = _mock_resp({'access_token': 'tok', 'expires_in': 3600})
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', return_value=_mock_resp({'entity': {}})),
    ):
        with pytest.raises(CdekError):
            provider.get_label('missing')

    event = provider.parse_webhook(
        {
            'uuid': 'evt-1',
            'date_time': '2027-01-02T10:00:00+0300',
            'attributes': {'code': 'ACCEPTED_AT_PICK_UP_POINT', 'cdek_number': '100999', 'number': 'ORD-BY-1'},
        }
    )
    assert event.provider == 'cdek'
    assert event.normalized_status == 'ready_for_pickup'
    assert event.tracking_number == '100999'
    assert event.external_order_id == 'ORD-BY-1'
