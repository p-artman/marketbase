"""Offline unit tests for optional feature-flagged ProdamusProvider."""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest

from market_base.payments.factory import get_enabled_payment_providers
from market_base.payments.prodamus import ProdamusProvider, is_prodamus_enabled
from market_base.payments.protocol import (
    PaymentError,
    PaymentProvider,
    WebhookVerificationError,
)

pytestmark = pytest.mark.spec_payments


def test_prodamus_disabled_by_default_and_gated_in_factory(monkeypatch):
    monkeypatch.delenv('PRODAMUS_ENABLED', raising=False)
    assert is_prodamus_enabled() is False
    assert 'prodamus' not in get_enabled_payment_providers(env_value='yookassa,robokassa,prodamus')

    prov = ProdamusProvider(enabled=False)
    assert isinstance(prov, PaymentProvider)
    with pytest.raises(PaymentError, match='disabled'):
        prov.create_payment(
            amount=Decimal('1000.00'),
            description='Test',
            return_url='https://shop.example/orders/1/',
        )

    monkeypatch.setenv('PRODAMUS_ENABLED', 'true')
    assert is_prodamus_enabled() is True
    assert 'prodamus' in get_enabled_payment_providers(env_value='yookassa,prodamus')


def test_prodamus_canonical_signature_and_create_payment():
    prov = ProdamusProvider(
        shop_url='https://demo.payform.ru/',
        secret_key='my-prodamus-secret',
        enabled=True,
        sys_code='artmarket',
    )
    data = {
        'urlReturn': 'https://shop.example/orders/42/',
        'order_id': 42,
        'products': [{'quantity': 2, 'name': 'Ваза', 'price': '1500.00'}],
    }
    expected_json = json.dumps(
        {
            'order_id': '42',
            'products': [{'name': 'Ваза', 'price': '1500.00', 'quantity': '2'}],
            'urlReturn': 'https://shop.example/orders/42/',
        },
        ensure_ascii=False,
        separators=(',', ':'),
    ).replace('/', '\\/')
    expected_sig = hmac.new(
        b'my-prodamus-secret',
        expected_json.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    assert prov.compute_signature(data) == expected_sig

    res = prov.create_payment(
        amount=Decimal('3000.00'),
        currency='RUB',
        description='Заказ #42',
        return_url='https://shop.example/orders/42/',
        customer_email='buyer@realmail.ru',
        customer_phone='+79261234567',
        metadata={'order_id': '42', 'part_id': '1'},
        receipt_items=[{'name': 'Ваза', 'price': '1500.00', 'quantity': 2}],
    )
    assert res.provider == 'prodamus'
    assert res.payment_id == 'prd-42-1'
    parsed = urlparse(res.confirmation_url)
    qs = parse_qs(parsed.query)
    assert parsed.netloc == 'demo.payform.ru'
    assert qs['signature'][0]
    assert qs['sys'] == ['artmarket']
    assert qs['products[0][price]'] == ['1500.00']


def test_prodamus_webhook_verification_and_status_mapping():
    prov = ProdamusProvider(
        shop_url='https://demo.payform.ru',
        secret_key='wh-secret',
        enabled=True,
    )
    payload = {
        'order_id': 'prd-7-1',
        'order_num': '7',
        'sum': '2500.00',
        'currency': 'rub',
        'payment_status': 'success',
    }
    valid_sign = prov.compute_signature(payload)
    assert prov.verify_webhook(payload=payload, headers={'Sign': valid_sign}) is True
    assert prov.verify_webhook(payload=payload, headers={'sign': 'bad'}) is False
    assert prov.verify_webhook(payload=payload, headers={}) is False

    evt = prov.parse_webhook(payload, headers={'Sign': valid_sign})
    assert evt.status == 'success'
    assert evt.provider == 'prodamus'
    assert evt.ack_body == 'OK'
    assert evt.ack_content_type == 'text/plain'
    assert evt.signature_verified is True

    refund_payload = dict(payload, payment_status='refunded')
    evt_ref = prov.parse_webhook(refund_payload, headers={'Sign': prov.compute_signature(refund_payload)})
    assert evt_ref.status == 'refunded'

    cancel_payload = dict(payload, payment_status='cancel')
    evt_can = prov.parse_webhook(cancel_payload, headers={'Sign': prov.compute_signature(cancel_payload)})
    assert evt_can.status == 'canceled'

    with pytest.raises(WebhookVerificationError):
        prov.parse_webhook(payload, headers={'Sign': 'forged'})
    with pytest.raises(WebhookVerificationError):
        prov.parse_webhook(payload, headers={})

    st = prov.get_status('prd-7-1')
    assert st.status == 'pending'
    assert st.paid is False
    with pytest.raises(PaymentError):
        prov.refund('prd-7-1', amount=Decimal('100.00'))
