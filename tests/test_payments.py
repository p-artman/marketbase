"""Unit and integration tests for market_base.payments contract, FakePaymentProvider, and YooKassa sandbox."""

from __future__ import annotations

import os
from decimal import Decimal

import pytest

from market_base.payments.fake import FakePaymentProvider
from market_base.payments.protocol import PaymentProvider, build_idempotency_key


def test_fake_provider_satisfies_protocol():
    provider = FakePaymentProvider()
    assert isinstance(provider, PaymentProvider)


def test_create_and_status():
    provider = FakePaymentProvider()
    created = provider.create_payment(
        amount=Decimal('100.00'),
        currency='RUB',
        description='Test',
        return_url='https://t.me/bot',
        metadata={'order_id': '1', 'user_id': '42'},
    )
    assert created.payment_id
    assert 'payment_id=' in created.confirmation_url
    assert created.idempotency_key == '1:1:1'

    status = provider.get_status(created.payment_id)
    assert status.status == 'pending'
    assert status.amount == Decimal('100.00')
    assert status.metadata['order_id'] == '1'


def test_webhook_marks_succeeded():
    provider = FakePaymentProvider()
    created = provider.create_payment(
        amount=10,
        description='Pay',
        return_url='https://example.com',
        metadata={'order_id': '9', 'user_id': '7'},
    )
    event = provider.parse_webhook(
        {
            'event': 'payment.succeeded',
            'object': {
                'id': created.payment_id,
                'amount': {'value': '10.00', 'currency': 'RUB'},
                'metadata': {'order_id': '9', 'user_id': '7'},
            },
        }
    )
    assert event.status == 'success'
    assert event.payment_id == created.payment_id
    assert event.order_id == '9'


def test_repeat_create_payment_same_idempotency_key_no_duplicate():
    provider = FakePaymentProvider()
    idem_key = build_idempotency_key(order_id=101, part_id='seller-1', attempt=1)
    first = provider.create_payment(
        amount=Decimal('500.00'),
        description='Order #101',
        return_url='https://shop.example.com/return',
        metadata={'order_id': '101', 'part_id': 'seller-1'},
        idempotency_key=idem_key,
    )
    second = provider.create_payment(
        amount=Decimal('500.00'),
        description='Order #101',
        return_url='https://shop.example.com/return',
        metadata={'order_id': '101', 'part_id': 'seller-1'},
        idempotency_key=idem_key,
    )
    assert first.payment_id == second.payment_id
    assert len(provider.payments) == 1


@pytest.mark.integration
def test_yookassa_live_sandbox():
    shop_id = os.getenv('YOOMONEY_SHOP_ID')
    secret_key = os.getenv('YOOMONEY_SECRET_KEY')
    return_url = os.getenv('PAYMENT_RETURN_URL')
    if not (shop_id and secret_key and return_url):
        pytest.skip('YooKassa sandbox credentials (YOOMONEY_SHOP_ID, YOOMONEY_SECRET_KEY, PAYMENT_RETURN_URL) not set')

    from market_base.payments.yookassa import YooKassaProvider

    provider = YooKassaProvider(
        shop_id=shop_id,
        secret_key=secret_key,
        default_return_url=return_url,
    )
    idem_key = build_idempotency_key('integration-test', '1', 1)
    res = provider.create_payment(
        amount='1.00',
        description='Live test payment (NPD / no 54-FZ receipt)',
        return_url=return_url,
        metadata={'test': 'true', 'order_id': 'integration-test'},
        idempotency_key=idem_key,
        include_receipt=False,
    )
    assert res.payment_id
    assert res.confirmation_url.startswith('https://')

    status = provider.get_status(res.payment_id)
    assert status.payment_id == res.payment_id
    assert status.amount == Decimal('1.00')
