"""Unit tests for YandexDeliveryProvider (NDD B2B API) and Boxberry removal."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.types import Address, Parcel
from market_base.delivery.factory import get_available_providers, get_delivery_provider
from market_base.delivery.protocol import (
    DeliveryProvider,
    DeliveryWebhookVerificationError,
)
from market_base.delivery.yandex_delivery import (
    YANDEX_DELIVERY_PROD_BASE_URL,
    YANDEX_DELIVERY_TEST_BASE_URL,
    YandexDeliveryError,
    YandexDeliveryProvider,
)

pytestmark = pytest.mark.spec_delivery


def _make_hs256_jwt(payload: dict, secret: str) -> str:
    header = {'alg': 'HS256', 'typ': 'JWT'}
    h_b64 = base64.urlsafe_b64encode(json.dumps(header).encode('utf-8')).rstrip(b'=').decode('ascii')
    p_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode('utf-8')).rstrip(b'=').decode('ascii')
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode('utf-8'), f'{h_b64}.{p_b64}'.encode('ascii'), hashlib.sha256).digest()
    ).rstrip(b'=').decode('ascii')
    return f'{h_b64}.{p_b64}.{sig}'


def test_yandex_delivery_hosts_and_boxberry_removed():
    prod = YandexDeliveryProvider(token='tok-prod', is_test=False)
    assert isinstance(prod, DeliveryProvider)
    assert prod.base_url == YANDEX_DELIVERY_PROD_BASE_URL

    test = YandexDeliveryProvider(token='tok-test', is_test=True)
    assert test.base_url == YANDEX_DELIVERY_TEST_BASE_URL

    assert 'boxberry' not in get_available_providers()
    assert 'boxberry' not in get_available_providers(include_deprecated=True)
    with pytest.raises(ValueError):
        get_delivery_provider('boxberry')

    # Aliases resolve to YandexDeliveryProvider
    assert isinstance(get_delivery_provider('yandex'), YandexDeliveryProvider)
    assert isinstance(get_delivery_provider('ya_delivery'), YandexDeliveryProvider)


def test_yandex_delivery_offline_and_non_ru_guard():
    provider = YandexDeliveryProvider(token='')
    origin = Address(city='Нальчик', address_line='пр. Ленина, 1')
    dest_ru = Address(city='Москва', address_line='ул. Тверская, 1', country_code='RU')
    dest_by = Address(city='Минск', address_line='пр. Независимости, 1', country_code='BY')

    assert provider.autocomplete_cities('моск', country_code='RU')
    assert provider.autocomplete_cities('минск', country_code='BY') == []
    pts = provider.get_pickup_points('Нальчик', country_code='RU')
    assert len(pts) >= 2 and all(isinstance(p['lat'], float) and isinstance(p['lon'], float) for p in pts)
    assert provider.get_pickup_points('Минск', country_code='BY') == []
    assert provider.calculate_rates(from_address=origin, to_address=dest_ru, parcels=[Parcel(weight_grams=500)]) == []
    assert provider.calculate_rates(from_address=origin, to_address=dest_by, parcels=[Parcel(weight_grams=500)]) == []
    with pytest.raises(YandexDeliveryError):
        provider.create_shipment(order_ref='1', rate_id='yandex-pvz', recipient=dest_by, parcels=[Parcel(weight_grams=500)])


def test_yandex_delivery_full_api_flow_with_bearer_auth():
    provider = YandexDeliveryProvider(
        token='oauth-token-123',
        source_station_id='src-station-1',
        is_test=False,
    )
    calls: list[tuple[str, str, dict]] = []

    def fake_request(method, url, headers=None, json=None, params=None, timeout=15):
        del timeout
        assert headers and headers['Authorization'] == 'Bearer oauth-token-123'
        assert url.startswith(YANDEX_DELIVERY_PROD_BASE_URL)
        calls.append((method, url, {'json': json, 'params': params}))
        resp = MagicMock(ok=True, status_code=200, content=b'{}')
        if 'pickup-points/list' in url:
            resp.json.return_value = {
                'points': [
                    {
                        'id': 'YD_MSK_99',
                        'name': 'ПВЗ Яндекс 99',
                        'address': {'full_address': 'г. Москва, ул. Арбат, 10', 'street': 'ул. Арбат, 10', 'postal_code': '119002'},
                        'position': {'latitude': 55.752, 'longitude': 37.593},
                        'schedule': {'restrictions': [{'time_from': {'hours': 9, 'minutes': 0}, 'time_to': {'hours': 21, 'minutes': 0}}]},
                    }
                ]
            }
        elif 'offers/create' in url:
            resp.json.return_value = {
                'offers': [
                    {
                        'offer_id': 'offer-abc',
                        'expires_at': '2027-01-02T12:00:00Z',
                        'offer_details': {'pricing_total': '349.50 RUB', 'delivery_days_min': 2, 'delivery_days_max': 4},
                    }
                ]
            }
        elif 'offers/confirm' in url:
            resp.json.return_value = {'request_id': 'req-777'}
        elif 'request/info' in url:
            resp.json.return_value = {
                'state': {'status': 'DELIVERY_ARRIVED_PICKUP_POINT', 'description': 'Ожидает в ПВЗ'},
                'state_history': [{'status': 'DELIVERY_ARRIVED_PICKUP_POINT'}],
            }
        elif 'request/generate-labels' in url:
            resp.content = b'%PDF-1.4 label'
        elif 'request/cancel' in url:
            resp.json.return_value = {'status': 'SUCCESS'}
        return resp

    origin = Address(city='Нальчик', address_line='пр. Ленина, 1')
    dest = Address(city='Москва', address_line='ул. Арбат, 10', pvz_code='YD_MSK_99', is_pvz=True, phone='+79261112233')
    parcels = [Parcel(weight_grams=800, length_cm=30, width_cm=20, height_cm=10, declared_value=Decimal('2500.00'))]

    with patch.object(provider._session, 'request', side_effect=fake_request):
        points = provider.get_pickup_points('Москва')
        assert len(points) == 1
        assert points[0]['code'] == 'YD_MSK_99'
        assert points[0]['lat'] == 55.752
        assert points[0]['work_time'] == '09:00-21:00'

        rates = provider.calculate_rates(from_address=origin, to_address=dest, parcels=parcels)
        assert len(rates) == 1
        assert rates[0].rate_id == 'offer-abc'
        assert rates[0].price == Decimal('349.50')
        assert rates[0].meta['ie_llc_required'] is True

        # Confirm explicit offer directly
        sh1 = provider.create_shipment(order_ref='42', rate_id='offer-abc', recipient=dest, parcels=parcels)
        assert sh1.shipment_id == 'req-777' and sh1.provider == 'yandex_delivery'

        # Generic rate creates then confirms an offer
        sh2 = provider.create_shipment(order_ref='43', rate_id='yandex-pvz', recipient=dest, parcels=parcels)
        assert sh2.shipment_id == 'req-777'

        track = provider.track('req-777')
        assert track.status == 'ready_for_pickup'

        label_bytes = provider.get_label('req-777')
        assert label_bytes.startswith(b'%PDF')

        assert provider.cancel_shipment('req-777') is True


def test_yandex_delivery_webhook_verification_modes():
    secret = 'yd-wh-super-secret'
    provider = YandexDeliveryProvider(token='tok', webhook_secret=secret)
    payload = {
        'event': 'ORDER_STATUS_UPDATED',
        'request_id': 'req-777',
        'operator_request_id': '42',
        'status': 'DELIVERED_FINISH',
        'timestamp': '2027-01-02T10:00:00Z',
    }
    raw_body = json.dumps(payload).encode('utf-8')

    # 1. Shared secret header
    evt1 = provider.parse_webhook(payload, headers={'X-Webhook-Secret': secret}, raw_body=raw_body)
    assert evt1.normalized_status == 'delivered' and evt1.tracking_number == 'req-777'

    # 2. Bearer plain secret
    evt2 = provider.parse_webhook(payload, headers={'Authorization': f'Bearer {secret}'}, raw_body=raw_body)
    assert evt2.normalized_status == 'delivered'

    # 3. Valid HS256 JWT
    valid_jwt = _make_hs256_jwt({'sub': 'yandex', 'exp': int(time.time()) + 300}, secret)
    evt3 = provider.parse_webhook(payload, headers={'Authorization': f'Bearer {valid_jwt}'}, raw_body=raw_body)
    assert evt3.normalized_status == 'delivered'

    # 4. Valid HMAC-SHA256 body signature
    sig_hex = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    evt4 = provider.parse_webhook(payload, headers={'X-Yandex-Signature': sig_hex}, raw_body=raw_body)
    assert evt4.normalized_status == 'delivered'

    # 5. Expired JWT rejected
    expired_jwt = _make_hs256_jwt({'sub': 'yandex', 'exp': int(time.time()) - 60}, secret)
    with pytest.raises(DeliveryWebhookVerificationError):
        provider.parse_webhook(payload, headers={'Authorization': f'Bearer {expired_jwt}'}, raw_body=raw_body)

    # 6. Wrong HMAC rejected
    with pytest.raises(DeliveryWebhookVerificationError):
        provider.parse_webhook(payload, headers={'X-Yandex-Signature': 'deadbeef'}, raw_body=raw_body)
