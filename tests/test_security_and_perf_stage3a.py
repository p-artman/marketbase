"""Stage 3A security and performance regression tests for marketbase (2027-01-01)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from market_base.delivery.cdek import CdekProvider
from market_base.django_app.cart import BaseCart
from market_base.django_app.middleware import MiniAppSecurityHeadersMiddleware
from market_base.django_app.views import bind_messenger, notify_order_paid, quote_delivery, yookassa_webhook_handler
from market_base.messengers.factory import set_messenger_platform
from market_base.messengers.telegram import TelegramPlatform
from market_base.notifications.django_smtp import DjangoEmailNotifier, mask_email
from market_base.notifications.protocol import OrderEmailPayload
from market_base.payments.factory import set_payment_provider
from market_base.payments.protocol import WebhookEvent, WebhookVerificationError
from market_base.payments.receipts import ManualNpdRegistrar, NpdIncomeRecordData

FAKE_TG_TOKEN = '123456:TG-STAGE3A-TOKEN'


def _sign_webapp_data(params: dict[str, str], token: str) -> str:
    check = '\n'.join(f'{k}={v}' for k, v in sorted(params.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    signed = dict(params)
    signed['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(signed)


class _CycleTrackingSession(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.modified = False
        self.cycled = 0

    def cycle_key(self) -> None:
        self.cycled += 1


@pytest.fixture(scope='module')
def demo_models_stage3a():
    demo_root = Path(__file__).resolve().parent.parent / 'examples' / 'demo_shop'
    if str(demo_root) not in sys.path:
        sys.path.insert(0, str(demo_root))

    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            SECRET_KEY='test-secret-key',
            DEBUG=True,
            ALLOWED_HOSTS=['*'],
            INSTALLED_APPS=[
                'django.contrib.admin',
                'django.contrib.auth',
                'django.contrib.contenttypes',
                'django.contrib.sessions',
                'django.contrib.messages',
                'market_base.django_app',
                'shop',
            ],
            DATABASES={
                'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
            },
            DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            TEMPLATES=[
                {
                    'BACKEND': 'django.template.backends.django.DjangoTemplates',
                    'APP_DIRS': True,
                    'OPTIONS': {'context_processors': []},
                }
            ],
        )
        django.setup()

    from django.core.management import call_command

    call_command('migrate', verbosity=0)
    from shop import models as shop_models

    return shop_models


def test_order_access_token_uniqueness_and_verify(demo_models_stage3a):
    from market_base.django_app.models import generate_order_access_token

    tokens = {generate_order_access_token() for _ in range(50)}
    assert len(tokens) == 50
    sample = next(iter(tokens))
    assert len(sample) >= 32

    order = demo_models_stage3a.Order(access_token=sample)
    assert order.verify_access_token(sample) is True
    assert order.verify_access_token(sample + 'x') is False
    assert order.verify_access_token('') is False
    assert order.verify_access_token(None) is False


def test_base_cart_readonly_get_does_not_mark_session_modified():
    session = _CycleTrackingSession()
    req = RequestFactory().get('/marketplace/')
    req.session = session

    cart = BaseCart(req)
    assert len(cart) == 0
    assert session.modified is False
    assert 'cart' not in session

    # Valid normalized cart dict also does not trigger write
    session['cart'] = {'1': {'quantity': 2, 'price': '500.00'}}
    session.modified = False
    cart2 = BaseCart(req)
    assert len(cart2) == 2
    assert session.modified is False


def test_bind_messenger_cycles_key_and_resets_cart_loaded_flag():
    set_messenger_platform(
        TelegramPlatform(bot_token=FAKE_TG_TOKEN, webapp_url='https://shop.example.ru/'),
        name='telegram',
    )
    try:
        rf = RequestFactory()
        now = int(time.time())
        session = _CycleTrackingSession(
            bsl_messenger_user={'messenger_platform': 'telegram', 'telegram_user_id': '111'},
            bsl_messenger_cart_loaded=True,
        )
        init_data = _sign_webapp_data(
            {'auth_date': str(now), 'user': json.dumps({'id': 222, 'first_name': 'Eva'})},
            FAKE_TG_TOKEN,
        )
        req = rf.post(
            '/api/messenger/bind/',
            data=json.dumps({'init_data': init_data}),
            content_type='application/json',
        )
        req.session = session
        resp = bind_messenger(req)
        assert resp.status_code == 200
        assert session.cycled == 1
        assert 'bsl_messenger_cart_loaded' not in session
        assert session['bsl_messenger_user']['telegram_user_id'] == '222'
    finally:
        set_messenger_platform(None)


def test_quote_delivery_validates_weight_and_hides_internal_error():
    rf = RequestFactory()
    for bad_weight in ('abc', 0, -10, 500_001):
        req = rf.post(
            '/api/delivery/quote/',
            data=json.dumps({'city': 'Москва', 'weight_grams': bad_weight}),
            content_type='application/json',
        )
        resp = quote_delivery(req)
        assert resp.status_code == 400

    failing_provider = MagicMock()
    failing_provider.calculate_rates.side_effect = RuntimeError('secret internal DSN leak')
    with patch('market_base.django_app.views.get_delivery_provider', return_value=failing_provider):
        req = rf.post(
            '/api/delivery/quote/',
            data=json.dumps({'city': 'Москва', 'weight_grams': 500}),
            content_type='application/json',
        )
        resp = quote_delivery(req)
    assert resp.status_code == 502
    assert 'secret internal DSN' not in resp.content.decode('utf-8')


def test_mask_email_and_smtp_logs_hide_plaintext_email(caplog):
    assert mask_email('buyer.name@example.com') == 'b***@example.com'
    assert mask_email('invalid') == '***'
    assert mask_email('') == '***'

    payload = OrderEmailPayload(
        to_email='secret.buyer@example.com',
        order_id='42',
        customer_name='Иван',
        total_amount=Decimal('1200.00'),
        payment_status='pending',
        shipping_address='г. Москва',
        order_url='https://shop.example.ru/marketplace/orders/42/?token=abc',
    )
    with patch('django.core.mail.send_mail') as mock_send, caplog.at_level(logging.INFO):
        DjangoEmailNotifier().send_order_confirmation(payload)

    assert mock_send.called
    assert 'https://shop.example.ru/marketplace/orders/42/?token=abc' in mock_send.call_args.args[1]
    assert 'secret.buyer@example.com' not in caplog.text
    assert 's***@example.com' in caplog.text


def test_yookassa_webhook_masks_403_and_is_idempotent_and_omits_address(demo_models_stage3a, caplog):
    Order = demo_models_stage3a.Order

    order = Order.objects.create(
        customer_name='Анна',
        customer_email='anna.secret@example.com',
        customer_phone='+79990001122',
        shipping_address='ул. Секретная, д. 7, кв. 99',
        total_amount=Decimal('1500.00'),
        status='pending',
        payment_status='pending',
        payment_id='pay-s3a-1',
        telegram_user_id=777,
        messenger_platform='telegram',
    )

    # 403 does not echo internal verification details
    rejecting = MagicMock()
    rejecting.parse_webhook.side_effect = WebhookVerificationError('internal IP table 10.0.0.5')
    set_payment_provider(rejecting)
    try:
        req = RequestFactory().post(
            '/webhooks/yookassa/',
            data=json.dumps({'object': {'id': 'pay-s3a-1'}}),
            content_type='application/json',
        )
        resp = yookassa_webhook_handler(req, Order)
        assert resp.status_code == 403
        assert 'internal IP table' not in resp.content.decode('utf-8')
    finally:
        set_payment_provider(None)

    # Atomic duplicate payment.succeeded triggers notification once & drops shipping_address
    accepting = MagicMock()
    accepting.parse_webhook.return_value = WebhookEvent(
        event='payment.succeeded',
        payment_id='pay-s3a-1',
        status='success',
        order_id=str(order.id),
    )
    fake_tg = MagicMock()
    set_payment_provider(accepting)
    set_messenger_platform(fake_tg, name='telegram')
    try:
        rf = RequestFactory()
        payload = json.dumps({'event': 'payment.succeeded', 'object': {'id': 'pay-s3a-1'}})
        assert yookassa_webhook_handler(rf.post('/webhooks/yookassa/', data=payload, content_type='application/json'), Order).status_code == 200
        assert yookassa_webhook_handler(rf.post('/webhooks/yookassa/', data=payload, content_type='application/json'), Order).status_code == 200
    finally:
        set_payment_provider(None)
        set_messenger_platform(None)

    assert fake_tg.notify_user.call_count == 1
    msg = fake_tg.notify_user.call_args.args[1]
    assert 'ул. Секретная' not in msg

    # Also verify direct notify_order_paid omits shipping_address
    fake_tg2 = MagicMock()
    set_messenger_platform(fake_tg2, name='telegram')
    try:
        notify_order_paid(order)
    finally:
        set_messenger_platform(None)
    assert 'ул. Секретная' not in fake_tg2.notify_user.call_args.args[1]


def test_manual_npd_registrar_uses_unique_payment_id_and_masks_email(demo_models_stage3a, caplog):
    NpdIncomeRecord = demo_models_stage3a.NpdIncomeRecord

    failing_notifier = MagicMock()
    failing_notifier.send_payment_receipt.side_effect = RuntimeError('smtp down')
    registrar = ManualNpdRegistrar(notifier=failing_notifier, record_model=NpdIncomeRecord)
    rec_data = NpdIncomeRecordData(
        order_id='10',
        part_id='1',
        payment_id='pay-npd-uniq-1',
        seller_id='1',
        seller_name='Мастер',
        seller_inn='500100732259',
        seller_email='npd.seller@example.com',
        service_name='Картина',
        amount=Decimal('500.00'),
        currency='RUB',
        buyer_type='individual',
    )
    with caplog.at_level(logging.WARNING):
        r1 = registrar.register_income(rec_data)
        r2 = registrar.register_income(rec_data)
    assert r1.record.pk == r2.record.pk
    assert NpdIncomeRecord.objects.filter(payment_id='pay-npd-uniq-1').count() == 1
    assert 'npd.seller@example.com' not in caplog.text
    assert 'n***@example.com' in caplog.text


def test_cdek_provider_uses_session_and_caches_city_and_pvz():
    provider = CdekProvider(client_id='cid', client_secret='sec', base_url='https://api.cdek.ru/v2/')
    provider.clear_cache()

    token_resp = MagicMock(ok=True, status_code=200, content=b'{"access_token":"tok","expires_in":3600}')
    token_resp.json.return_value = {'access_token': 'tok', 'expires_in': 3600}
    cities_resp = MagicMock(ok=True, status_code=200, content=b'[{"code":44}]')
    cities_resp.json.return_value = [{'code': 44, 'city': 'Москва', 'region': 'Москва', 'country_code': 'RU'}]
    pvz_resp = MagicMock(ok=True, status_code=200, content=b'[{"code":"MSK1"}]')
    pvz_resp.json.return_value = [{'code': 'MSK1', 'name': 'ПВЗ 1', 'location': {'city_code': 44, 'address': 'ул. Тверская'}}]

    def fake_request(method, url, **kwargs):
        if 'cities' in url:
            return cities_resp
        return pvz_resp

    with (
        patch.object(provider._session, 'post', return_value=token_resp) as mock_post,
        patch.object(provider._session, 'request', side_effect=fake_request) as mock_req,
    ):
        c1 = provider.autocomplete_cities('Москва')
        c2 = provider.autocomplete_cities('Москва')
        assert c1 == c2
        assert len(c1) == 1
        assert mock_post.call_count == 1
        assert mock_req.call_count == 1

        p1 = provider.get_pickup_points('Москва')
        p2 = provider.get_pickup_points('Москва')
        assert p1 == p2
        assert len(p1) == 1
        # Repeat PVZ call hits TTL cache with zero extra requests
        pvz_calls = [c for c in mock_req.call_args_list if 'deliverypoints' in c.args[1]]
        assert len(pvz_calls) == 1


def test_middleware_exact_admin_prefix_and_csp_directives():
    mw = MiniAppSecurityHeadersMiddleware(lambda request: HttpResponse('ok'))
    rf = RequestFactory()

    r_admin = mw(rf.get('/admin/database-tools/'))
    assert r_admin['X-Frame-Options'] == 'DENY'
    assert "frame-ancestors 'none'" in r_admin['Content-Security-Policy']
    assert "object-src 'none'" in r_admin['Content-Security-Policy']
    assert "base-uri 'self'" in r_admin['Content-Security-Policy']

    r_help = mw(rf.get('/administrator-help/'))
    assert r_help.get('X-Frame-Options') != 'DENY'
    assert "object-src 'none'" in r_help['Content-Security-Policy']
    assert "base-uri 'self'" in r_help['Content-Security-Policy']
