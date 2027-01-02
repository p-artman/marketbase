"""Unit tests for market_base.notifications (protocol, factory, console, django_smtp)."""

from __future__ import annotations

import logging
from decimal import Decimal
from unittest.mock import patch

import pytest

from market_base.notifications.console import ConsoleEmailNotifier
from market_base.notifications.django_smtp import DjangoEmailNotifier, mask_email
from market_base.notifications.factory import get_email_notifier, set_email_notifier
from market_base.notifications.protocol import EmailNotifier, OrderEmailPayload

pytestmark = pytest.mark.spec_notifications


def _sample_payload(to_email: str = 'buyer@example.com', order_url: str = '') -> OrderEmailPayload:
    return OrderEmailPayload(
        to_email=to_email,
        order_id='101',
        customer_name='Иван',
        total_amount=Decimal('2500.00'),
        currency='RUB',
        payment_status='pending',
        shipping_address='г. Москва, ул. Тверская, 1',
        items_summary='Ваза x1',
        tracking_number='TRK123',
        order_url=order_url,
    )


def test_notification_factory_override_and_console(monkeypatch, caplog):
    set_email_notifier(None)
    monkeypatch.setenv('EMAIL_PROVIDER', 'console')
    notifier = get_email_notifier()
    assert isinstance(notifier, ConsoleEmailNotifier)
    assert isinstance(notifier, EmailNotifier)

    with caplog.at_level(logging.INFO):
        notifier.send_order_confirmation(_sample_payload())
        notifier.send_payment_receipt(_sample_payload(), payment_id='pay-1')
    assert 'ORDER CONFIRMATION' in caplog.text
    assert 'PAYMENT RECEIPT' in caplog.text

    custom = ConsoleEmailNotifier()
    set_email_notifier(custom)
    try:
        assert get_email_notifier() is custom
    finally:
        set_email_notifier(None)


def test_notification_factory_django_provider(monkeypatch):
    set_email_notifier(None)
    monkeypatch.setenv('EMAIL_PROVIDER', 'django')
    assert isinstance(get_email_notifier(), DjangoEmailNotifier)
    set_email_notifier(None)


def test_django_email_notifier_send_mask_and_error(demo_django_env, caplog):
    del demo_django_env
    assert mask_email('alice@domain.ru') == 'a***@domain.ru'
    assert mask_email('no-at') == '***'
    assert mask_email('') == '***'

    notifier = DjangoEmailNotifier()
    with patch('django.core.mail.send_mail') as mock_send, caplog.at_level(logging.INFO):
        notifier.send_order_confirmation(_sample_payload(order_url='https://shop.example.ru/o/101/?token=t'))
        notifier.send_payment_receipt(_sample_payload(order_url='https://shop.example.ru/o/101/?token=t'), payment_id='p-9')
    assert mock_send.call_count == 2
    assert 'TRK123' in mock_send.call_args_list[1].args[1]
    assert 'token=t' in mock_send.call_args_list[0].args[1]
    assert 'buyer@example.com' not in caplog.text
    assert 'b***@example.com' in caplog.text

    # Empty recipient skips send_mail cleanly
    with patch('django.core.mail.send_mail') as mock_skip:
        notifier.send_order_confirmation(_sample_payload(to_email='   '))
    mock_skip.assert_not_called()

    # Exception re-raised and logs masked email
    with patch('django.core.mail.send_mail', side_effect=RuntimeError('smtp boom')):
        with pytest.raises(RuntimeError, match='smtp boom'):
            notifier.send_payment_receipt(_sample_payload(to_email='fail@example.com'), payment_id='p-err')


def test_django_email_notifier_uses_mailers_using_without_deprecation(demo_django_env):
    import warnings

    from django.test import override_settings
    from django.utils.deprecation import RemovedInDjango2028Warning

    del demo_django_env
    notifier = DjangoEmailNotifier(using='default')
    with override_settings(
        MAILERS={'default': {'BACKEND': 'django.core.mail.backends.locmem.EmailBackend'}}
    ):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', RemovedInDjango2028Warning)
            with patch('django.core.mail.send_mail') as mock_send:
                notifier.send_order_confirmation(_sample_payload())
    assert mock_send.call_args.kwargs == {'using': 'default'}
    assert 'fail_silently' not in mock_send.call_args.kwargs
    assert not [w for w in caught if issubclass(w.category, RemovedInDjango2028Warning)]
