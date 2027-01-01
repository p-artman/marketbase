"""MAX messenger adapter (Bot API + Mini App initData validation).

Docs:
- https://dev.max.ru/docs/chatbots/bots-coding/prepare
- https://dev.max.ru/docs/webapps/introduction
- https://dev.max.ru/docs/webapps/validation
- https://dev.max.ru/docs-api/methods/POST/messages
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from collections.abc import Sequence
from typing import Any, Optional
from urllib.parse import parse_qsl

import requests

from market_base.messengers.max_ssl import ssl_verify_arg
from market_base.messengers.protocol import MessengerUser

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = 'https://platform-api2.max.ru'
_MAX_FUTURE_SKEW_SECONDS = 300
_TRANSIENT_STATUS_CODES = frozenset({502, 503, 504})


class MaxAuthError(ValueError):
    """Raised when Max WebApp initData is invalid."""


class MaxApiError(RuntimeError):
    """Raised when Max Bot API returns an error."""


class MaxPlatform:
    """MAX для бизнеса — messenger + mini-app contract implementation."""

    name = 'max'

    def __init__(
        self,
        bot_token: Optional[str] = None,
        webapp_url: Optional[str] = None,
        api_base: Optional[str] = None,
        auth_max_age_seconds: int = 3600,
    ) -> None:
        self.bot_token = bot_token or os.getenv('MAX_BOT_TOKEN', '')
        self._webapp_url = (
            webapp_url
            or os.getenv('MAX_WEBAPP_URL', '')
            or os.getenv('WEBAPP_URL', '')
        )
        self.api_base = (api_base or os.getenv('MAX_API_BASE', DEFAULT_API_BASE)).rstrip(
            '/'
        )
        self.auth_max_age_seconds = auth_max_age_seconds
        if not self.bot_token:
            raise ValueError('MAX_BOT_TOKEN is required for MaxPlatform')

    def webapp_url(self) -> str:
        url = (self._webapp_url or '').strip()
        if not url:
            raise ValueError(
                'MAX_WEBAPP_URL (or WEBAPP_URL) is required for Max mini-app'
            )
        # Prefer dedicated Max entry if only Telegram marketplace URL is set
        if url.rstrip('/').endswith('/marketplace') and '/max' not in url:
            url = url.rstrip('/') + '/max/'
        return url.rstrip('/') + '/'

    def validate_init_data(self, raw: str) -> MessengerUser:
        """Validate Max WebAppData / initData (HMAC-SHA256, same family as TG)."""
        app_data = self._extract_webapp_data(raw)
        if not app_data:
            raise MaxAuthError('Empty Max WebAppData / initData')

        params = dict(parse_qsl(app_data, keep_blank_values=True))
        received_hash = params.pop('hash', None)
        if not received_hash:
            raise MaxAuthError('Missing hash in Max initData')

        # parse_qsl already URL-decodes keys and values once; avoid double unquote
        # so literal '%' characters in signed values (e.g. names/queries) stay intact.
        launch_params = '\n'.join(f'{k}={v}' for k, v in sorted(params.items()))

        secret_key = hmac.new(
            b'WebAppData', self.bot_token.encode(), hashlib.sha256
        ).digest()
        calculated = hmac.new(
            secret_key, launch_params.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            raise MaxAuthError('Invalid Max initData signature')

        raw_auth_date = params.get('auth_date', '')
        if not raw_auth_date:
            raise MaxAuthError('Missing or invalid auth_date in Max initData')
        try:
            auth_date = int(raw_auth_date)
        except (TypeError, ValueError) as exc:
            raise MaxAuthError('Invalid auth_date in Max initData') from exc
        if auth_date <= 0:
            raise MaxAuthError('Missing or invalid auth_date in Max initData')

        now = time.time()
        if (now - auth_date) > self.auth_max_age_seconds:
            raise MaxAuthError('Max initData expired')
        if (auth_date - now) > _MAX_FUTURE_SKEW_SECONDS:
            raise MaxAuthError('Max initData auth_date is in the future')

        user_raw = params.get('user')
        if not user_raw:
            raise MaxAuthError('Missing user in Max initData')
        try:
            user = json.loads(user_raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise MaxAuthError('Invalid user JSON in Max initData') from exc
        if not isinstance(user, dict):
            raise MaxAuthError('Invalid user JSON in Max initData')
        user_id = str(user.get('id', '') or '').strip()
        if not user_id:
            raise MaxAuthError('Missing user id in Max initData')

        return MessengerUser(
            user_id=user_id,
            username=user.get('username') or '',
            first_name=user.get('first_name') or user.get('name') or '',
            last_name=user.get('last_name') or '',
            language_code=user.get('language_code') or 'ru',
            platform=self.name,
        )

    @staticmethod
    def verify_webhook_secret(
        received_secret: Optional[str],
        expected_secret: Optional[str],
    ) -> bool:
        """Constant-time validation for X-Max-Bot-Api-Secret."""
        if not received_secret or not expected_secret:
            return False
        return hmac.compare_digest(
            str(received_secret).encode('utf-8'),
            str(expected_secret).encode('utf-8'),
        )

    def subscribe_webhook(
        self,
        url: str,
        *,
        secret: Optional[str] = None,
        update_types: Optional[Sequence[str]] = None,
    ) -> dict[str, Any]:
        """Register production HTTPS webhook in MAX Bot API via POST /subscriptions."""
        clean_url = (url or '').strip()
        if not clean_url.startswith('https://'):
            raise ValueError('MAX webhook URL must start with https://')
        payload: dict[str, Any] = {
            'url': clean_url,
            'update_types': list(
                update_types or ['bot_started', 'message_created', 'message_callback']
            ),
        }
        if secret:
            payload['secret'] = secret
        return self._request('POST', '/subscriptions', json=payload)

    def get_subscriptions(self) -> dict[str, Any]:
        """List active MAX webhook subscriptions via GET /subscriptions."""
        return self._request('GET', '/subscriptions')

    def unsubscribe_webhook(self, url: str) -> dict[str, Any]:
        """Delete a MAX webhook subscription via DELETE /subscriptions."""
        return self._request('DELETE', '/subscriptions', params={'url': (url or '').strip()})

    def notify_user(self, user_id: str, text: str) -> None:
        """Send a message to a Max user via Bot API."""
        self.send_message(user_id=int(user_id), text=text)

    def get_me(self) -> dict[str, Any]:
        return self._request('GET', '/me')

    def get_updates(
        self,
        *,
        marker: Optional[int] = None,
        timeout: int = 30,
        limit: int = 100,
        types: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {'timeout': timeout, 'limit': limit}
        if marker is not None:
            params['marker'] = marker
        if types:
            params['types'] = ','.join(types)
        return self._request('GET', '/updates', params=params)

    def send_message(
        self,
        *,
        text: str,
        user_id: Optional[int] = None,
        chat_id: Optional[int] = None,
        attachments: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        if user_id is None and chat_id is None:
            raise ValueError('user_id or chat_id is required')
        params: dict[str, Any] = {}
        if user_id is not None:
            params['user_id'] = user_id
        if chat_id is not None:
            params['chat_id'] = chat_id
        body: dict[str, Any] = {'text': text}
        if attachments is not None:
            body['attachments'] = attachments
        return self._request('POST', '/messages', params=params, json=body)

    def shop_keyboard(self) -> list[dict[str, Any]]:
        """Inline keyboard that opens the Max mini-app (Bridge + initData)."""
        bot_username = (os.getenv('MAX_BOT_USERNAME') or '').lstrip('@').strip()
        button: dict[str, Any] = {
            'type': 'open_app',
            'text': 'Открыть магазин',
            'web_app': bot_username or self.webapp_url(),
        }
        return [
            {
                'type': 'inline_keyboard',
                'payload': {'buttons': [[button]]},
            }
        ]

    def shop_keyboard_link_fallback(self) -> list[dict[str, Any]]:
        """Fallback link button (no Bridge) if open_app is rejected by API."""
        return [
            {
                'type': 'inline_keyboard',
                'payload': {
                    'buttons': [
                        [
                            {
                                'type': 'link',
                                'text': 'Открыть магазин',
                                'url': self.webapp_url(),
                            }
                        ]
                    ]
                },
            }
        ]

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        url = f'{self.api_base}{path}'
        headers = {
            'Authorization': self.bot_token,
            'Content-Type': 'application/json',
        }
        timeout = max(35, int((params or {}).get('timeout', 30)) + 5)
        verify = ssl_verify_arg()
        response = requests.request(
            method,
            url,
            headers=headers,
            params=params,
            json=json,
            timeout=timeout,
            verify=verify,
        )
        if response.status_code == 429 or response.status_code in _TRANSIENT_STATUS_CODES:
            retry_after = 1.0
            if response.status_code == 429:
                try:
                    retry_after = float(response.headers.get('Retry-After', '1.0'))
                except (TypeError, ValueError):
                    retry_after = 1.0
            sleep_for = min(max(retry_after, 0.0), 5.0)
            logger.warning(
                'Max API %s %s returned %s; retrying once in %.2fs',
                method,
                path,
                response.status_code,
                sleep_for,
            )
            time.sleep(sleep_for)
            response = requests.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json,
                timeout=timeout,
                verify=verify,
            )
        if not response.ok:
            raise MaxApiError(
                f'Max API {method} {path}: {response.status_code} {response.text}'
            )
        if not response.content:
            return {}
        return response.json()

    @staticmethod
    def _extract_webapp_data(raw: str) -> str:
        raw = (raw or '').strip()
        if not raw:
            return ''
        if 'WebAppData=' in raw:
            fragment = raw.split('#', 1)[-1]
            parsed = dict(parse_qsl(fragment, keep_blank_values=True))
            return parsed.get('WebAppData', '') or ''
        return raw
