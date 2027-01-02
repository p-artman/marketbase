"""Unit tests for market_base.messengers (protocol, factory, telegram, max_platform, max_ssl)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

import pytest

from market_base.messengers.factory import get_messenger_platform, set_messenger_platform
from market_base.messengers.max_platform import MaxApiError, MaxPlatform
from market_base.messengers.max_ssl import ssl_verify_arg
from market_base.messengers.protocol import MessengerPlatform, MessengerUser
from market_base.messengers.telegram import TelegramPlatform

pytestmark = pytest.mark.spec_messengers


def _sign(params: dict[str, str], token: str) -> str:
    check = '\n'.join(f'{k}={v}' for k, v in sorted(params.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    signed = dict(params)
    signed['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(signed)


def test_factory_named_overrides_and_protocol():
    tg = TelegramPlatform(bot_token='123:TG', webapp_url='https://shop.example.ru/')
    mx = MaxPlatform(bot_token='MAXTOK', webapp_url='https://shop.example.ru/max/')
    assert isinstance(tg, MessengerPlatform)
    assert isinstance(mx, MessengerPlatform)
    set_messenger_platform(tg, name='telegram')
    set_messenger_platform(mx, name='max')
    try:
        assert get_messenger_platform('telegram') is tg
        assert get_messenger_platform('max') is mx
    finally:
        set_messenger_platform(None)


def test_telegram_platform_methods_mocked():
    tg = TelegramPlatform(bot_token='123:TG', webapp_url='https://shop.example.ru/')
    assert tg.webapp_url() == 'https://shop.example.ru/'
    raw = _sign({'auth_date': str(int(time.time())), 'user': json.dumps({'id': 12, 'first_name': 'Ann'})}, '123:TG')
    user = tg.validate_init_data(raw)
    assert isinstance(user, MessengerUser)
    assert user.user_id == '12'
    assert tg.verify_webhook_secret('abc', 'abc') is True
    assert tg.verify_webhook_secret('abc', 'def') is False
    assert tg.verify_webhook_secret('', '') is False

    ok = MagicMock(ok=True, status_code=200, content=b'{"ok":true}')
    ok.json.return_value = {'ok': True}
    with patch('market_base.messengers.telegram.requests.post', return_value=ok):
        assert tg.set_webhook('https://shop.example.ru/wh/', secret_token='sec') == {'ok': True}
        tg.notify_user('12', 'Hello')


def test_max_platform_methods_and_error(monkeypatch):
    mx = MaxPlatform(bot_token='MAXTOK', webapp_url='https://shop.example.ru/max/')
    assert mx.webapp_url() == 'https://shop.example.ru/max/'
    assert mx.verify_webhook_secret('s1', 's1') is True
    assert mx.verify_webhook_secret('', 's1') is False
    assert mx.shop_keyboard()
    assert mx.shop_keyboard_link_fallback()

    ok = MagicMock(ok=True, status_code=200, content=b'{"ok":true}')
    ok.json.return_value = {'ok': True}
    with patch('market_base.messengers.max_platform.requests.request', return_value=ok):
        assert mx.get_me() == {'ok': True}
        assert mx.get_updates() == {'ok': True}
        assert mx.send_message(user_id=1, text='Hi') == {'ok': True}
        mx.notify_user('1', 'Paid')
        assert mx.subscribe_webhook('https://shop.example.ru/max-wh/', secret='s') == {'ok': True}
        assert mx.get_subscriptions() == {'ok': True}
        assert mx.unsubscribe_webhook('https://shop.example.ru/max-wh/') == {'ok': True}

    err = MagicMock(ok=False, status_code=400, text='bad request')
    with patch('market_base.messengers.max_platform.requests.request', return_value=err):
        with pytest.raises(MaxApiError):
            mx.get_me()


def test_max_ssl_verify_arg_modes(monkeypatch, tmp_path):
    monkeypatch.setenv('MAX_SSL_VERIFY', 'false')
    assert ssl_verify_arg() is False

    custom = tmp_path / 'ca.pem'
    custom.write_text('dummy', encoding='utf-8')
    monkeypatch.setenv('MAX_SSL_VERIFY', 'true')
    monkeypatch.setenv('MAX_SSL_CA_BUNDLE', str(custom))
    assert ssl_verify_arg() == str(custom)

    monkeypatch.delenv('MAX_SSL_CA_BUNDLE', raising=False)
    bundle = ssl_verify_arg()
    assert isinstance(bundle, str) and bundle.endswith('.pem')
