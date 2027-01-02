"""Telegram Mini App messenger adapter."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl

import requests

from market_base.messengers.protocol import MessengerUser

logger = logging.getLogger(__name__)
_MAX_FUTURE_SKEW_SECONDS = 300


def is_telegram_native_payments_enabled() -> bool:
    """Return True when native Telegram Payments (`sendInvoice`) are enabled."""
    try:
        from django.conf import settings

        if settings.configured and hasattr(settings, 'TELEGRAM_NATIVE_PAYMENTS_ENABLED'):
            return bool(getattr(settings, 'TELEGRAM_NATIVE_PAYMENTS_ENABLED'))
    except Exception:
        pass
    return os.getenv('TELEGRAM_NATIVE_PAYMENTS_ENABLED', 'false').strip().lower() in (
        '1',
        'true',
        'yes',
        'on',
    )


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

    @staticmethod
    def _normalize_invoice_prices(prices: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for entry in prices:
            label = str(entry.get('label') or 'Товар')
            raw_amt = entry.get('amount')
            if isinstance(raw_amt, int) and not isinstance(raw_amt, bool):
                minor_amount = raw_amt
            elif 'price_rub' in entry and entry['price_rub'] is not None:
                minor_amount = int(
                    (Decimal(str(entry['price_rub'])) * Decimal('100')).quantize(
                        Decimal('1'),
                        rounding=ROUND_HALF_UP,
                    )
                )
            else:
                minor_amount = int(
                    (Decimal(str(raw_amt or 0)) * Decimal('100')).quantize(
                        Decimal('1'),
                        rounding=ROUND_HALF_UP,
                    )
                )
            normalized.append({'label': label, 'amount': minor_amount})
        return normalized

    def send_invoice(
        self,
        chat_id: str | int,
        *,
        title: str,
        description: str,
        payload: str,
        prices: list[dict[str, Any]],
        provider_token: Optional[str] = None,
        currency: str = 'RUB',
        start_parameter: str = '',
        need_email: bool = False,
        need_phone_number: bool = False,
        provider_data: Optional[str | Mapping[str, Any]] = None,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Send a native Telegram Payments invoice (`POST /sendInvoice`)."""
        resolved_token = (
            provider_token
            if provider_token is not None
            else os.getenv('TELEGRAM_PAYMENTS_PROVIDER_TOKEN', '')
        ).strip()
        if not resolved_token:
            raise ValueError('TELEGRAM_PAYMENTS_PROVIDER_TOKEN is required for Telegram sendInvoice.')
        body: dict[str, Any] = {
            'chat_id': chat_id,
            'title': str(title)[:32],
            'description': str(description)[:255],
            'payload': str(payload)[:128],
            'provider_token': resolved_token,
            'currency': str(currency or 'RUB').upper(),
            'prices': self._normalize_invoice_prices(prices),
        }
        if start_parameter:
            body['start_parameter'] = str(start_parameter)[:64]
        if need_email:
            body['need_email'] = True
        if need_phone_number:
            body['need_phone_number'] = True
        if provider_data is not None:
            body['provider_data'] = (
                provider_data
                if isinstance(provider_data, str)
                else json.dumps(dict(provider_data), ensure_ascii=False)
            )
        if reply_markup is not None:
            body['reply_markup'] = reply_markup
        api_url = f'https://api.telegram.org/bot{self.bot_token}/sendInvoice'
        response = requests.post(api_url, json=body, timeout=15)
        response.raise_for_status()
        return response.json() if response.content else {}

    def answer_pre_checkout_query(
        self,
        pre_checkout_query_id: str,
        *,
        ok: bool = True,
        error_message: str = '',
    ) -> dict[str, Any]:
        """Confirm or reject a Telegram pre-checkout query (`POST /answerPreCheckoutQuery`)."""
        payload: dict[str, Any] = {
            'pre_checkout_query_id': str(pre_checkout_query_id),
            'ok': bool(ok),
        }
        if not ok and error_message:
            payload['error_message'] = str(error_message)[:200]
        api_url = f'https://api.telegram.org/bot{self.bot_token}/answerPreCheckoutQuery'
        response = requests.post(api_url, json=payload, timeout=15)
        response.raise_for_status()
        return response.json() if response.content else {}

    @staticmethod
    def parse_successful_payment(update: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        """Extract normalized payment info from a Telegram ``successful_payment`` update."""
        msg = update.get('message') if isinstance(update.get('message'), Mapping) else None
        sp = msg.get('successful_payment') if isinstance(msg, Mapping) else None
        if not isinstance(sp, Mapping):
            return None
        total_minor = int(sp.get('total_amount') or 0)
        return {
            'currency': str(sp.get('currency') or 'RUB').upper(),
            'total_amount': (Decimal(total_minor) / Decimal('100')).quantize(Decimal('0.01')),
            'total_amount_minor': total_minor,
            'invoice_payload': str(sp.get('invoice_payload') or ''),
            'telegram_payment_charge_id': str(sp.get('telegram_payment_charge_id') or ''),
            'provider_payment_charge_id': str(sp.get('provider_payment_charge_id') or ''),
        }
