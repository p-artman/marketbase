"""Offline unit tests for Phase 2 models, Telegram native payments, notifications, and PVZ coords."""

from __future__ import annotations

import base64
import sys
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ValidationError

from market_base.delivery.fake import FakeDeliveryProvider
from market_base.delivery.ozon_delivery import OzonDeliveryProvider
from market_base.delivery.russian_post import RussianPostProvider
from market_base.messengers.telegram import (
    TelegramPlatform,
    is_telegram_native_payments_enabled,
)
from market_base.notifications.console import ConsoleEmailNotifier
from market_base.notifications.django_smtp import DjangoEmailNotifier
from market_base.notifications.protocol import OrderEmailPayload
from market_base.payments.factory import get_payment_provider

pytestmark = [pytest.mark.spec_django_app, pytest.mark.spec_messengers]


class _FakeFernet:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def encrypt(self, data: bytes) -> bytes:
        return base64.urlsafe_b64encode(self._key + b'::' + data)

    def decrypt(self, token: bytes) -> bytes:
        raw = base64.urlsafe_b64decode(token)
        prefix, sep, body = raw.partition(b'::')
        if not sep or prefix != self._key:
            raise ValueError('bad key')
        return body


def test_demo_shop_phase2_models_and_secret_safety(demo_django_env, monkeypatch):
    Order = demo_django_env.Order
    Seller = demo_django_env.Seller
    SellerPaymentAccount = demo_django_env.SellerPaymentAccount
    ShipmentRecord = demo_django_env.ShipmentRecord
    SubOrder = demo_django_env.SubOrder
    Warehouse = demo_django_env.Warehouse

    monkeypatch.setenv('MB_DEMO_RK_PW1', 'pass1')
    monkeypatch.setenv('MB_DEMO_RK_PW2', 'pass2')
    monkeypatch.setenv('MB_DEMO_YK_SECRET', 'yk-secret')
    monkeypatch.setenv('PAYMENT_RETURN_URL', 'https://shop.example/orders/1/')

    seller = Seller.objects.create(
        name='Мастер',
        seller_type='self_employed',
        inn='500100732259',
        tax_regime='npd',
        yookassa_shop_id='100',
        yookassa_secret_env_var='MB_DEMO_YK_SECRET',
    )

    # Plaintext secret_ref rejected
    bad_acct = SellerPaymentAccount(
        seller=seller,
        provider='robokassa',
        merchant_id='shop-rk',
        secret_ref='raw-plaintext-password',
    )
    with pytest.raises(ValidationError):
        bad_acct.save()

    # Forbidden plaintext secret key inside extra_config rejected
    bad_extra = SellerPaymentAccount(
        seller=seller,
        provider='yookassa',
        merchant_id='100',
        secret_ref='env://MB_DEMO_YK_SECRET',
        extra_config={'password_1': 'oops'},
    )
    with pytest.raises(ValidationError):
        bad_extra.save()

    # Valid Robokassa account builds isolated config
    rk_acct = SellerPaymentAccount.objects.create(
        seller=seller,
        provider='robokassa',
        merchant_id='shop-rk',
        secret_ref='env://MB_DEMO_RK_PW1',
        secondary_secret_ref='env://MB_DEMO_RK_PW2',
        inn='500100732259',
        is_default=True,
    )
    cfg = rk_acct.build_provider_config()
    assert cfg['merchant_login'] == 'shop-rk'
    assert cfg['password_1'] == 'pass1'
    assert cfg['password_2'] == 'pass2'

    # Factory resolves isolated instance via seller.get_payment_account
    proxy_seller = SimpleNamespace(
        yookassa_shop_id='',
        get_payment_account=lambda name=None: rk_acct,
    )
    prov = get_payment_provider(seller=proxy_seller, name='robokassa')
    assert prov.name == 'robokassa'
    assert prov.merchant_login == 'shop-rk'

    # Fernet ref resolution on AbstractSeller.get_yookassa_secret_key
    from market_base.core.secrets import encrypt_secret_fernet

    fernet_ref = encrypt_secret_fernet('fk-secret', encryption_key='k1', fernet_cls=_FakeFernet)
    monkeypatch.setenv('SELLER_CREDENTIALS_ENCRYPTION_KEY', 'k1')
    fake_cryptography = SimpleNamespace(fernet=SimpleNamespace(Fernet=_FakeFernet))
    with patch.dict(
        sys.modules,
        {'cryptography': fake_cryptography, 'cryptography.fernet': fake_cryptography.fernet},
    ):
        seller.yookassa_secret_ref = fernet_ref
        assert seller.get_yookassa_secret_key() == 'fk-secret'

    wh = Warehouse.objects.create(name='Склад 1', city='Нальчик')
    order = Order.objects.create(
        customer_name='Покупатель',
        customer_phone='+79261234567',
        shipping_address='Москва',
        total_amount=Decimal('2000.00'),
    )
    sub = SubOrder.objects.create(
        order=order,
        seller=seller,
        origin_warehouse=wh,
        part_index=1,
        seller_name=seller.name,
        total_amount=Decimal('2000.00'),
    )
    ship = ShipmentRecord.objects.create(
        order=order,
        sub_order=sub,
        provider='cdek',
        tracking_number='CDEK-123',
        status='in_transit',
    )
    assert ship.is_terminal is False
    ship.status = 'delivered'
    assert ship.is_terminal is True


def test_telegram_native_payments_helpers(monkeypatch):
    monkeypatch.delenv('TELEGRAM_NATIVE_PAYMENTS_ENABLED', raising=False)
    assert is_telegram_native_payments_enabled() is False
    monkeypatch.setenv('TELEGRAM_NATIVE_PAYMENTS_ENABLED', 'true')
    assert is_telegram_native_payments_enabled() is True

    tg = TelegramPlatform(bot_token='123:tok', webapp_url='https://shop.example/')
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.content = b'{"ok": true}'
    mock_resp.json.return_value = {'ok': True}
    mock_resp.raise_for_status.return_value = None

    with patch('market_base.messengers.telegram.requests.post', return_value=mock_resp) as post_mock:
        tg.send_invoice(
            chat_id=777,
            title='Заказ #10',
            description='Описание',
            payload='order:10',
            prices=[{'label': 'Кольцо', 'price_rub': '1250.50'}],
            provider_token='live_tok',
        )
        sent_url, sent_kwargs = post_mock.call_args.args[0], post_mock.call_args.kwargs
        assert sent_url.endswith('/sendInvoice')
        assert sent_kwargs['json']['prices'] == [{'label': 'Кольцо', 'amount': 125050}]

        tg.answer_pre_checkout_query('pcq-1', ok=False, error_message='Нет в наличии')
        assert post_mock.call_args.args[0].endswith('/answerPreCheckoutQuery')
        assert post_mock.call_args.kwargs['json']['ok'] is False

    parsed = tg.parse_successful_payment(
        {
            'message': {
                'successful_payment': {
                    'currency': 'RUB',
                    'total_amount': 125050,
                    'invoice_payload': 'order:10',
                    'telegram_payment_charge_id': 'tg-c-1',
                    'provider_payment_charge_id': 'pr-c-1',
                }
            }
        }
    )
    assert parsed is not None
    assert parsed['total_amount'] == Decimal('1250.50')
    assert parsed['invoice_payload'] == 'order:10'
    assert tg.parse_successful_payment({'message': {}}) is None


def test_notification_helpers_and_pvz_coordinates():
    payload = OrderEmailPayload(
        to_email='buyer.secret@realmail.ru',
        order_id='99',
        customer_name='Ольга',
        total_amount=Decimal('1500.00'),
        tracking_number='TRK-99',
        order_url='https://shop.example/orders/99/?token=t',
    )
    ConsoleEmailNotifier().send_delivery_status(payload, status_display='В пути', provider='cdek')
    ConsoleEmailNotifier().send_seller_dispatch_reminder(
        to_email='seller@realmail.ru',
        seller_name='Мастер',
        order_id='99',
        sub_order_ref='#99-1',
        items_summary='• Ваза × 1',
        total_amount=Decimal('1500.00'),
        warehouse_info='Нальчик, ПВЗ NLCH9',
    )

    with patch('django.core.mail.send_mail') as send_mail_mock:
        DjangoEmailNotifier().send_delivery_status(payload, status_display='В пути', provider='cdek')
        DjangoEmailNotifier().send_seller_dispatch_reminder(
            to_email='seller@realmail.ru',
            seller_name='Мастер',
            order_id='99',
            sub_order_ref='#99-1',
            items_summary='• Ваза × 1',
            total_amount=Decimal('1500.00'),
            warehouse_info='Нальчик, ПВЗ NLCH9',
        )
        assert send_mail_mock.call_count == 2
        assert 'TRK-99' in send_mail_mock.call_args_list[0].args[1]
        assert '#99-1' in send_mail_mock.call_args_list[1].args[1]

    for pts in (
        FakeDeliveryProvider().get_pickup_points('Москва', country_code='RU'),
        FakeDeliveryProvider().get_pickup_points('Минск', country_code='BY'),
        RussianPostProvider().get_pickup_points('Нальчик', country_code='RU'),
        OzonDeliveryProvider().get_pickup_points('Москва', country_code='RU'),
    ):
        assert pts
        for pt in pts:
            assert isinstance(pt.get('lat'), float)
            assert isinstance(pt.get('lon'), float)
