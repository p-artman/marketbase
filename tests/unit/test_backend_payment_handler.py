"""Unit tests for market_base.backend.payment_handler compatibility layer."""

from __future__ import annotations

from decimal import Decimal

import pytest

from market_base.backend.payment_handler import YooMoneyPaymentHandler, get_payment_handler
from market_base.payments.factory import set_payment_provider
from market_base.payments.fake import FakePaymentProvider

pytestmark = pytest.mark.spec_payments


def test_yoomoney_payment_handler_lifecycle_with_fake_provider(monkeypatch):
    fake = FakePaymentProvider(shop_id='shop-bh')
    monkeypatch.setenv('BOT_USERNAME', 'test_shop_bot')
    monkeypatch.setenv('PAYMENT_RETURN_URL', 'https://shop.example.ru/orders/')

    handler = YooMoneyPaymentHandler(provider=fake)
    assert handler.provider is fake

    pid, url = handler.create_payment(
        amount=1200.5,
        description='Картина маслом',
        user_id=42,
        user_email='buyer@example.com',
        metadata={'order_id': '77'},
    )
    assert pid
    assert url.startswith('https://')

    st = handler.get_payment_status(pid)
    assert st['id'] == pid
    assert st['amount'] == '1200.50'
    assert st['paid'] is False

    fake.mark_succeeded(pid)
    wh = handler.process_webhook({'event': 'payment.succeeded', 'object': {'id': pid}})
    assert wh['status'] == 'success'
    assert wh['payment_id'] == pid

    t_pid, t_url = handler.create_test_payment(user_id=42)
    assert Decimal(handler.get_payment_status(t_pid)['amount']) == Decimal('1.00')
    assert t_url.startswith('https://')


def test_get_payment_handler_singleton_uses_active_provider():
    fake = FakePaymentProvider(shop_id='shop-global')
    set_payment_provider(fake)
    try:
        h1 = get_payment_handler()
        h2 = get_payment_handler()
        assert h1 is h2
        assert h1.provider is fake
    finally:
        set_payment_provider(None)
