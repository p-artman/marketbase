"""Verify 100% re-export identity across all bsl_* compatibility shims."""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.spec_compat_shims

_SHIM_PAIRS = [
    ('bsl_core', 'market_base.core', ['Money', 'Address', 'Parcel', 'TaxRegime', 'validate_inn']),
    ('bsl_core.types', 'market_base.core.types', ['Money', 'Address', 'Parcel']),
    ('bsl_delivery', 'market_base.delivery', ['DeliveryProvider', 'CdekProvider', 'FakeDeliveryProvider', 'get_delivery_provider']),
    ('bsl_delivery.cdek', 'market_base.delivery.cdek', ['CdekProvider', 'CdekError']),
    ('bsl_delivery.factory', 'market_base.delivery.factory', ['get_delivery_provider', 'set_delivery_provider']),
    ('bsl_delivery.fake', 'market_base.delivery.fake', ['FakeDeliveryProvider']),
    ('bsl_delivery.protocol', 'market_base.delivery.protocol', ['DeliveryRate', 'Shipment', 'TrackingInfo', 'DeliveryProvider']),
    ('bsl_messengers', 'market_base.messengers', ['MessengerPlatform', 'TelegramPlatform', 'MaxPlatform', 'get_messenger_platform']),
    ('bsl_messengers.factory', 'market_base.messengers.factory', ['get_messenger_platform', 'set_messenger_platform']),
    ('bsl_messengers.max_platform', 'market_base.messengers.max_platform', ['MaxPlatform', 'MaxAuthError', 'MaxApiError']),
    ('bsl_messengers.max_ssl', 'market_base.messengers.max_ssl', ['ssl_verify_arg']),
    ('bsl_messengers.protocol', 'market_base.messengers.protocol', ['MessengerUser', 'MessengerPlatform']),
    ('bsl_messengers.telegram', 'market_base.messengers.telegram', ['TelegramPlatform', 'TelegramAuthError']),
    ('bsl_notifications', 'market_base.notifications', ['OrderEmailPayload', 'EmailNotifier', 'get_email_notifier']),
    ('bsl_notifications.console', 'market_base.notifications.console', ['ConsoleEmailNotifier']),
    ('bsl_notifications.django_smtp', 'market_base.notifications.django_smtp', ['DjangoEmailNotifier']),
    ('bsl_notifications.factory', 'market_base.notifications.factory', ['get_email_notifier', 'set_email_notifier']),
    ('bsl_notifications.protocol', 'market_base.notifications.protocol', ['OrderEmailPayload', 'EmailNotifier']),
    ('bsl_payments', 'market_base.payments', ['PaymentProvider', 'YooKassaProvider', 'FakePaymentProvider', 'get_payment_provider']),
    ('bsl_payments.factory', 'market_base.payments.factory', ['get_payment_provider', 'set_payment_provider']),
    ('bsl_payments.fake', 'market_base.payments.fake', ['FakePaymentProvider']),
    ('bsl_payments.protocol', 'market_base.payments.protocol', ['PaymentProvider', 'WebhookEvent', 'WebhookVerificationError']),
    ('bsl_payments.yookassa', 'market_base.payments.yookassa', ['YooKassaProvider']),
]


@pytest.mark.parametrize('shim_name,canonical_name,symbols', _SHIM_PAIRS)
def test_compat_shim_reexports_exact_objects(shim_name, canonical_name, symbols):
    shim_mod = importlib.import_module(shim_name)
    canon_mod = importlib.import_module(canonical_name)
    for sym in symbols:
        assert getattr(shim_mod, sym) is getattr(canon_mod, sym), f'{shim_name}.{sym} != {canonical_name}.{sym}'
