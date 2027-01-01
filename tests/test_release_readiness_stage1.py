"""Stage 1 release-readiness regression tests for marketbase (2027-01-01)."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import quote, urlencode

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from market_base.delivery.cdek import CdekProvider
from market_base.django_app.middleware import MiniAppSecurityHeadersMiddleware
from market_base.django_app.views import bind_messenger, yookassa_webhook_handler
from market_base.messengers.factory import get_messenger_platform, set_messenger_platform
from market_base.messengers.max_platform import MaxAuthError, MaxPlatform
from market_base.messengers.telegram import TelegramAuthError, TelegramPlatform
from market_base.notifications.factory import set_email_notifier
from market_base.payments.fake import FakePaymentProvider
from market_base.payments.protocol import WebhookVerificationError
from market_base.payments.receipts import ManualNpdRegistrar
from market_base.payments.yookassa import YooKassaProvider

FAKE_TG_TOKEN = '123456:TG-TEST-TOKEN'
FAKE_MAX_TOKEN = 'max-test-secret-token'
VALID_INN_NPD = '500100732259'


def _sign_webapp_data(params: dict[str, str], token: str) -> str:
    check = '\n'.join(f'{k}={v}' for k, v in sorted(params.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    signed = dict(params)
    signed['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(signed)


class _RecordingNotifier:
    def __init__(self) -> None:
        self.confirmations = []
        self.receipts = []

    def send_order_confirmation(self, payload) -> None:
        self.confirmations.append(payload)

    def send_payment_receipt(self, payload, *, payment_id: str = '') -> None:
        self.receipts.append((payload, payment_id))


@pytest.mark.parametrize('platform_cls,error_cls,token', [
    (TelegramPlatform, TelegramAuthError, FAKE_TG_TOKEN),
    (MaxPlatform, MaxAuthError, FAKE_MAX_TOKEN),
])
def test_init_data_strict_auth_date_and_user_validation(platform_cls, error_cls, token):
    platform = platform_cls(bot_token=token, webapp_url='https://shop.example.ru/marketplace/')
    now = int(time.time())
    valid_user = json.dumps({'id': 42, 'first_name': 'Anna'}, separators=(',', ':'))

    # Missing auth_date
    raw_missing_date = _sign_webapp_data({'user': valid_user}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_missing_date)

    # Non-numeric auth_date
    raw_bad_date = _sign_webapp_data({'auth_date': 'not-a-number', 'user': valid_user}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_bad_date)

    # Zero auth_date
    raw_zero_date = _sign_webapp_data({'auth_date': '0', 'user': valid_user}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_zero_date)

    # Expired auth_date
    raw_expired = _sign_webapp_data({'auth_date': str(now - 90000), 'user': valid_user}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_expired)

    # Future auth_date (> 300s skew)
    raw_future = _sign_webapp_data({'auth_date': str(now + 600), 'user': valid_user}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_future)

    # Malformed user JSON
    raw_bad_json = _sign_webapp_data({'auth_date': str(now), 'user': '{bad-json'}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_bad_json)

    # Missing user id
    raw_no_uid = _sign_webapp_data({'auth_date': str(now), 'user': json.dumps({'first_name': 'NoId'})}, token)
    with pytest.raises(error_cls):
        platform.validate_init_data(raw_no_uid)


def test_max_init_data_preserves_literal_percent_in_user_name():
    platform = MaxPlatform(bot_token=FAKE_MAX_TOKEN, webapp_url='https://shop.example.ru/marketplace/max/')
    raw = _sign_webapp_data(
        {
            'auth_date': str(int(time.time())),
            'user': json.dumps({'id': 777, 'first_name': '100% Art'}, separators=(',', ':')),
        },
        FAKE_MAX_TOKEN,
    )
    fragment = f'https://shop.example.ru/marketplace/max/#WebAppData={quote(raw)}'
    user = platform.validate_init_data(fragment)
    assert user.user_id == '777'
    assert user.first_name == '100% Art'


def test_factory_resolves_telegram_and_max_simultaneously(monkeypatch):
    set_messenger_platform(None)
    monkeypatch.setenv('MESSENGER_PLATFORM', 'telegram')
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', FAKE_TG_TOKEN)
    monkeypatch.setenv('MAX_BOT_TOKEN', FAKE_MAX_TOKEN)

    tg = get_messenger_platform('telegram')
    mx = get_messenger_platform('max')
    default_p = get_messenger_platform()
    assert isinstance(tg, TelegramPlatform)
    assert isinstance(mx, MaxPlatform)
    assert isinstance(default_p, TelegramPlatform)
    assert tg is not mx
    set_messenger_platform(None)


def test_verify_webhook_secret_constant_time():
    assert TelegramPlatform.verify_webhook_secret('abc', 'abc') is True
    assert TelegramPlatform.verify_webhook_secret('abc', 'xyz') is False
    assert TelegramPlatform.verify_webhook_secret('', 'abc') is False
    assert MaxPlatform.verify_webhook_secret('sec', 'sec') is True
    assert MaxPlatform.verify_webhook_secret('sec', 'wrong') is False
    assert MaxPlatform.verify_webhook_secret(None, 'sec') is False


def test_max_subscribe_webhook_posts_json_and_requires_https():
    platform = MaxPlatform(bot_token=FAKE_MAX_TOKEN, webapp_url='https://shop.example.ru/marketplace/max/')
    with pytest.raises(ValueError):
        platform.subscribe_webhook('http://insecure.local/hook')

    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.status_code = 200
    mock_resp.content = b'{"success": true}'
    mock_resp.json.return_value = {'success': True}

    with patch('market_base.messengers.max_platform.requests.request', return_value=mock_resp) as mock_req:
        res = platform.subscribe_webhook(
            'https://shop.example.ru/marketplace/api/webhooks/max/',
            secret='max-secret',
        )
    assert res == {'success': True}
    assert mock_req.call_args.args[0] == 'POST'
    assert mock_req.call_args.args[1].endswith('/subscriptions')
    assert mock_req.call_args.kwargs['json']['secret'] == 'max-secret'


def test_yookassa_ip_verification_blocks_spoofed_xff_on_public_peer():
    provider = YooKassaProvider(
        shop_id='shop-ip',
        secret_key='secret-ip',
        default_return_url='https://shop.example.ru/marketplace/orders/',
        verify_webhook_ip=True,
    )

    # Reverse proxy (loopback remote_addr) + real YooKassa IP in XFF -> allowed
    provider.verify_sender_ip(
        headers={'X-Forwarded-For': '185.71.76.10'},
        remote_addr='127.0.0.1',
    )

    # Direct public attacker pretending to be YooKassa via XFF -> rejected
    with pytest.raises(WebhookVerificationError):
        provider.verify_sender_ip(
            headers={'X-Forwarded-For': '185.71.76.10'},
            remote_addr='1.2.3.4',
        )


def test_cdek_401_refreshes_token_and_forwards_country_code():
    provider = CdekProvider(client_id='cid', client_secret='csec', base_url='https://api.cdek.ru/v2/')
    auth_calls = []

    def fake_post(url, **kwargs):
        auth_calls.append(url)
        r = MagicMock()
        r.ok = True
        r.json.return_value = {'access_token': f'tok-{len(auth_calls)}', 'expires_in': 3600}
        return r

    r401 = MagicMock(status_code=401, ok=False, text='expired', content=b'expired')
    r200 = MagicMock(status_code=200, ok=True, content=b'[]')
    r200.json.return_value = [{'code': 44, 'full_name': 'Минск, Минская обл.'}]

    with (
        patch('market_base.delivery.cdek.requests.post', side_effect=fake_post),
        patch('market_base.delivery.cdek.requests.request', side_effect=[r401, r200]) as mock_req,
    ):
        cities = provider.autocomplete_cities('Мин', country_code='BY')

    assert len(auth_calls) == 2
    assert mock_req.call_count == 2
    assert mock_req.call_args.kwargs['params']['country_code'] == 'BY'
    assert cities[0]['city'] == 'Минск'


def test_miniapp_security_headers_middleware():
    mw = MiniAppSecurityHeadersMiddleware(lambda req: HttpResponse('ok'))
    rf = RequestFactory()

    admin_resp = mw(rf.get('/admin/login/'))
    assert admin_resp['X-Frame-Options'] == 'DENY'
    assert "frame-ancestors 'none'" in admin_resp['Content-Security-Policy']

    shop_resp = mw(rf.get('/marketplace/'))
    assert 'X-Frame-Options' not in shop_resp
    csp = shop_resp['Content-Security-Policy']
    assert 'https://web.telegram.org' in csp
    assert 'https://web.max.ru' in csp


@pytest.fixture(scope='module')
def demo_models_stage1():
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


def test_bind_messenger_view_routes_max_and_rejects_bad_sig(monkeypatch):
    set_messenger_platform(None)
    monkeypatch.setenv('MESSENGER_PLATFORM', 'telegram')
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', FAKE_TG_TOKEN)
    monkeypatch.setenv('MAX_BOT_TOKEN', FAKE_MAX_TOKEN)

    rf = RequestFactory()
    raw_max = _sign_webapp_data(
        {
            'auth_date': str(int(time.time())),
            'user': json.dumps({'id': 9001, 'first_name': 'Max'}, separators=(',', ':')),
        },
        FAKE_MAX_TOKEN,
    )
    ok_req = rf.post(
        '/api/messenger/bind/',
        data=json.dumps({'messenger_platform': 'max', 'init_data': raw_max}),
        content_type='application/json',
        HTTP_X_MAX_INIT_DATA=raw_max,
    )
    class _FakeSession(dict):
        modified = False

    ok_req.session = _FakeSession()
    ok_resp = bind_messenger(ok_req)
    assert ok_resp.status_code == 200
    assert json.loads(ok_resp.content)['platform'] == 'max'
    assert ok_req.session.modified is True

    bad_req = rf.post(
        '/api/messenger/bind/',
        data=json.dumps({'messenger_platform': 'max', 'init_data': 'auth_date=1&user=%7B%7D&hash=bad'}),
        content_type='application/json',
    )
    bad_req.session = _FakeSession()
    bad_resp = bind_messenger(bad_req)
    assert bad_resp.status_code == 401
    set_messenger_platform(None)


def test_webhook_handler_npd_amount_and_duplicate_idempotency(demo_models_stage1):
    from market_base.payments.factory import set_payment_provider

    Order = demo_models_stage1.Order
    OrderPayment = demo_models_stage1.OrderPayment
    NpdIncomeRecord = demo_models_stage1.NpdIncomeRecord

    fake = FakePaymentProvider(shop_id='shop-idem')
    notifier = _RecordingNotifier()
    set_payment_provider(fake)
    set_email_notifier(notifier)
    try:
        order = Order.objects.create(
            customer_name='Идемпотентность Тест',
            customer_phone='+79991112233',
            customer_email='buyer@example.com',
            messenger_platform='web',
            shipping_address='Москва',
            total_amount=Decimal('1000.00'),
        )
        created = fake.create_payment(
            amount=Decimal('1000.00'),
            description='Part 1',
            return_url='https://shop.example.ru/orders/',
            metadata={'order_id': str(order.id), 'part_id': '1'},
        )
        part = OrderPayment.objects.create(
            order=order,
            part_index=1,
            seller_id='1',
            seller_name='Мастер НПД',
            seller_inn=VALID_INN_NPD,
            tax_regime='npd',
            items_amount=Decimal('1000.00'),
            amount=Decimal('1000.00'),
            payment_id=created.payment_id,
        )
        assert part.total_amount == Decimal('1000.00')

        rf = RequestFactory()
        registrar = ManualNpdRegistrar(notifier=notifier, record_model=NpdIncomeRecord)
        payload = json.dumps(
            {
                'event': 'payment.succeeded',
                'object': {
                    'id': created.payment_id,
                    'amount': {'value': '1000.00', 'currency': 'RUB'},
                    'metadata': {'order_id': str(order.id)},
                },
            }
        )

        # First webhook
        r1 = yookassa_webhook_handler(
            rf.post('/api/webhook/', data=payload, content_type='application/json'),
            order_model=Order,
            order_payment_model=OrderPayment,
            npd_registrar=registrar,
        )
        assert r1.status_code == 200
        # Duplicate webhook
        r2 = yookassa_webhook_handler(
            rf.post('/api/webhook/', data=payload, content_type='application/json'),
            order_model=Order,
            order_payment_model=OrderPayment,
            npd_registrar=registrar,
        )
        assert r2.status_code == 200

        records = list(NpdIncomeRecord.objects.filter(payment_id=created.payment_id))
        assert len(records) == 1
        assert records[0].amount == Decimal('1000.00')
        # Buyer gets 1 receipt email (and seller gets at most 1 NPD reminder email); duplicate webhook sends 0 extra
        buyer_emails = [r for r in notifier.receipts if r[0].to_email == 'buyer@example.com']
        assert len(buyer_emails) == 1
        seller_emails = [r for r in notifier.receipts if r[0].to_email != 'buyer@example.com']
        assert len(seller_emails) <= 1
    finally:
        set_payment_provider(None)
        set_email_notifier(None)
