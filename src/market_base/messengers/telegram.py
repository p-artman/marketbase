"""Telegram Mini App messenger adapter."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from typing import Any, Optional
from urllib.parse import parse_qsl

import requests

from market_base.messengers.protocol import MessengerUser

logger = logging.getLogger(__name__)
_MAX_FUTURE_SKEW_SECONDS = 300


class TelegramAuthError(ValueError):
    """Raised when Telegram WebApp initData is invalid."""


class TelegramPlatform:
    name = 'telegram'

    def __init__(
        self,
        bot_token: Optional[str] = None,
        webapp_url: Optional[str] = None,
        auth_max_age_seconds: int = 86400,
    ) -> None:
        self.bot_token = bot_token or os.getenv('TELEGRAM_BOT_TOKEN', '') or os.getenv('BOT_TOKEN', '')
        self._webapp_url = webapp_url or os.getenv('WEBAPP_URL', '')
        self.auth_max_age_seconds = auth_max_age_seconds
        if not self.bot_token:
            raise ValueError('TELEGRAM_BOT_TOKEN or BOT_TOKEN is required for TelegramPlatform')

    def webapp_url(self) -> str:
        if not self._webapp_url:
            raise ValueError('WEBAPP_URL is not configured')
        return self._webapp_url

    def validate_init_data(self, raw: str) -> MessengerUser:
        if not raw:
            raise TelegramAuthError('Empty initData')

        parsed = dict(parse_qsl(raw, keep_blank_values=True))
        received_hash = parsed.pop('hash', None)
        if not received_hash:
            raise TelegramAuthError('Missing hash in initData')

        data_check_string = '\n'.join(f'{k}={v}' for k, v in sorted(parsed.items()))
        secret_key = hmac.new(
            b'WebAppData', self.bot_token.encode(), hashlib.sha256
        ).digest()
        calculated = hmac.new(
            secret_key, data_check_string.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            raise TelegramAuthError('Invalid initData signature')

        raw_auth_date = parsed.get('auth_date', '')
        if not raw_auth_date:
            raise TelegramAuthError('Missing or invalid auth_date in initData')
        try:
            auth_date = int(raw_auth_date)
        except (TypeError, ValueError) as exc:
            raise TelegramAuthError('Invalid auth_date in initData') from exc
        if auth_date <= 0:
            raise TelegramAuthError('Missing or invalid auth_date in initData')

        now = time.time()
        if (now - auth_date) > self.auth_max_age_seconds:
            raise TelegramAuthError('initData expired')
        if (auth_date - now) > _MAX_FUTURE_SKEW_SECONDS:
            raise TelegramAuthError('initData auth_date is in the future')

        user_raw = parsed.get('user')
        if not user_raw:
            raise TelegramAuthError('Missing user in initData')
        try:
            user = json.loads(user_raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise TelegramAuthError('Invalid user JSON in initData') from exc
        if not isinstance(user, dict):
            raise TelegramAuthError('Invalid user JSON in initData')
        user_id = str(user.get('id', '') or '').strip()
        if not user_id:
            raise TelegramAuthError('Missing user id in initData')

        return MessengerUser(
            user_id=user_id,
            username=user.get('username') or '',
            first_name=user.get('first_name') or '',
            last_name=user.get('last_name') or '',
            language_code=user.get('language_code') or 'en',
            platform=self.name,
        )

    @staticmethod
    def verify_webhook_secret(
        received_secret: Optional[str],
        expected_secret: Optional[str],
    ) -> bool:
        """Constant-time validation for X-Telegram-Bot-Api-Secret-Token."""
        if not received_secret or not expected_secret:
            return False
        return hmac.compare_digest(
            str(received_secret).encode('utf-8'),
            str(expected_secret).encode('utf-8'),
        )

    def set_webhook(
        self,
        url: str,
        *,
        secret_token: Optional[str] = None,
        allowed_updates: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Configure Telegram Bot API webhook (requires public HTTPS URL)."""
        clean_url = (url or '').strip()
        if not clean_url.startswith('https://'):
            raise ValueError('Telegram webhook URL must start with https://')
        payload: dict[str, Any] = {'url': clean_url}
        if secret_token:
            payload['secret_token'] = secret_token
        if allowed_updates is not None:
            payload['allowed_updates'] = list(allowed_updates)
        api_url = f'https://api.telegram.org/bot{self.bot_token}/setWebhook'
        response = requests.post(api_url, json=payload, timeout=15)
        response.raise_for_status()
        return response.json() if response.content else {}

    def notify_user(
        self,
        user_id: str,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> None:
        url = f'https://api.telegram.org/bot{self.bot_token}/sendMessage'
        payload: dict[str, Any] = {'chat_id': user_id, 'text': text}
        if reply_markup is not None:
            payload['reply_markup'] = reply_markup
        response = requests.post(url, json=payload, timeout=15)
        if response.status_code == 429:
            retry_after = 1.0
            try:
                body = response.json()
                retry_after = float((body.get('parameters') or {}).get('retry_after', 1.0))
            except (ValueError, TypeError):
                retry_after = 1.0
            sleep_for = min(max(retry_after, 0.0), 5.0)
            logger.warning('Telegram sendMessage hit 429 for user_id=%s; retrying in %.2fs', user_id, sleep_for)
            time.sleep(sleep_for)
            response = requests.post(url, json=payload, timeout=15)
        if not response.ok:
            logger.warning(
                'Telegram sendMessage failed for user_id=%s: %s %s',
                user_id,
                response.status_code,
                response.text[:300],
            )
            response.raise_for_status()
