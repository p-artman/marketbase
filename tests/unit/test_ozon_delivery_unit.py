"""Unit tests for market_base.delivery.ozon_delivery (OAuth, PVZ availability, RU-only, labels)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.types import Address, Parcel
from market_base.delivery.ozon_delivery import OzonDeliveryError, OzonDeliveryProvider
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


def test_ozon_delivery_protocol_and_ru_only_and_no_creds_behavior():
    provider = OzonDeliveryProvider(client_id='', client_secret='')
    assert isinstance(provider, DeliveryProvider)
    assert provider.supported_countries == ('RU',)
    assert provider.autocomplete_cities('Минск', country_code='BY') == []
    assert provider.get_pickup_points('Минск', country_code='BY') == []
    assert provider.autocomplete_cities('Наль')
    assert provider.get_pickup_points('Нальчик')[0]['provider'] == 'ozon_delivery'

    # No credentials -> calculate_rates returns empty without network calls
    origin = Address(city='Нальчик', address_line='Склад')
    dest = Address(city='Москва', address_line='ПВЗ', pvz_code='OZ_1', is_pvz=True)
    assert provider.calculate_rates(from_address=origin, to_address=dest, parcels=[Parcel(weight_grams=500)]) == []


def test_ozon_delivery_oauth_cache_retry_availability_and_pvz_only():
    provider = OzonDeliveryProvider(client_id='cid', client_secret='sec', dropoff_point_id='DROP-1')
    calls: list[tuple[str, str, dict | None]] = []
    auth_calls = {'count': 0}

    def fake_post(url, **kwargs):
        auth_calls['count'] += 1
        return _mock_resp({'access_token': f'oz-tok-{auth_calls["count"]}', 'expires_in': 3600})

    first_401 = {'done': False}

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs.get('json')))
        if 'check-availability' in url:
            if not first_401['done']:
                first_401['done'] = True
                return _mock_resp({}, ok=False, status_code=401)
            return _mock_resp({'available': True})
        if '/v2/order/checkout' in url:
            return _mock_resp({'price': 299.5, 'min_days': 2, 'max_days': 4})
        if '/v1/order/create' in url:
            return _mock_resp({'order_id': 'oz-ord-1', 'tracking_number': 'OZ12345'})
        if '/v1/posting/label' in url:
            return _mock_resp(b'%PDF-1.4\n%ozon-label')
        if '/v1/order/cancel' in url:
            return _mock_resp({'cancelled': True})
        if '/v1/order/status' in url:
            return _mock_resp({'status': 'DELIVERED_TO_PICKUP_POINT', 'events': [{'status': 'DELIVERED_TO_PICKUP_POINT'}]})
        return _mock_resp({})

    origin = Address(city='Нальчик', address_line='Склад')
    dest_pvz = Address(city='Москва', address_line='ПВЗ Ozon', pvz_code='OZ_MOW_1', is_pvz=True, phone='+7 (999) 111-22-33')
    dest_by = Address(city='Минск', address_line='ПВЗ', country_code='BY', pvz_code='BY1', is_pvz=True)
    parcels = [Parcel(weight_grams=900, length_cm=30, width_cm=20, height_cm=10, declared_value=Decimal('3200.00'), is_fragile=True)]

    with (
        patch.object(provider._session, 'post', side_effect=fake_post),
        patch.object(provider._session, 'request', side_effect=fake_request),
    ):
        assert provider.calculate_rates(from_address=origin, to_address=dest_by, parcels=parcels) == []
        # Door delivery without Ozon account must be rejected (empty rates)
        assert provider.calculate_rates(from_address=origin, to_address=dest_pvz, parcels=parcels, delivery_type='door') == []

        rates = provider.calculate_rates(from_address=origin, to_address=dest_pvz, parcels=parcels)
        assert len(rates) == 1
        assert rates[0].rate_id == 'ozon-pvz'
        assert rates[0].price == Decimal('299.5')
        assert auth_calls['count'] == 2  # initial token + single refresh on 401

        ship = provider.create_shipment(order_ref='ORD-OZ-1', rate_id='ozon-pvz', recipient=dest_pvz, parcels=parcels)
        assert ship.shipment_id == 'oz-ord-1'
        assert ship.tracking_number == 'OZ12345'
        create_payload = next(p for _, u, p in calls if '/v1/order/create' in u)
        assert create_payload['dimensions'] == {'length': 300, 'width': 200, 'height': 100}
        assert create_payload['recipient']['phone'] == '79991112233'
        assert create_payload['is_fragile'] is True

        assert provider.get_label('oz-ord-1').startswith(b'%PDF')
        assert provider.cancel_shipment('oz-ord-1') is True
        tr = provider.track('OZ12345')
        assert tr.status == 'ready_for_pickup'

    # Missing pvz_code without Ozon account raises OzonDeliveryError
    with pytest.raises(OzonDeliveryError):
        provider.create_shipment(
            order_ref='ORD-OZ-2',
            rate_id='ozon-pvz',
            recipient=Address(city='Москва', address_line='ул. Ленина, 1'),
            parcels=parcels,
        )

    evt = provider.parse_webhook({'tracking_number': 'OZ12345', 'external_order_id': 'ORD-OZ-1', 'status': 'DELIVERED'})
    assert evt.provider == 'ozon_delivery'
    assert evt.normalized_status == 'delivered'


def test_ozon_delivery_unavailable_pvz_and_invalid_dimensions():
    provider = OzonDeliveryProvider(client_id='cid', client_secret='sec')
    tok = _mock_resp({'access_token': 'tok', 'expires_in': 3600})
    with (
        patch.object(provider._session, 'post', return_value=tok),
        patch.object(provider._session, 'request', return_value=_mock_resp({'available': False})),
    ):
        rates = provider.calculate_rates(
            from_address=Address(city='Нальчик', address_line='Склад'),
            to_address=Address(city='Москва', address_line='ПВЗ', pvz_code='OZ_BAD', is_pvz=True),
            parcels=[Parcel(weight_grams=500)],
        )
        assert rates == []

    with pytest.raises(OzonDeliveryError):
        provider._normalize_parcels_mm([Parcel(weight_grams=0)])
