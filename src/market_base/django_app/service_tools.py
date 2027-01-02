"""Deploy & Service Configuration Assistant engine (secrets, checks, webhooks, restart)."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shlex
import smtplib
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import requests
from django.core.checks import run_checks
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from market_base.core.secrets import decrypt_secret_fernet, encrypt_secret_fernet
from market_base.delivery.yandex_delivery import (
    YANDEX_DELIVERY_PROD_BASE_URL,
    YANDEX_DELIVERY_TEST_BASE_URL,
)
from market_base.django_app.db_tools import inspect_database, parse_and_mask_database_url
from market_base.django_app.themes import (
    DEFAULT_THEME_SLUG,
    default_theme_registry,
    normalize_theme_slug,
)
from market_base.messengers.max_ssl import ssl_verify_arg
from market_base.payments.prodamus import ProdamusProvider
from market_base.payments.robokassa import RobokassaProvider
from market_base.payments.tbank import TBankKassaProvider

ALLOWED_RESTART_EXECUTABLES: frozenset[str] = frozenset(
    {
        'systemctl',
        'supervisorctl',
        'docker',
        'docker-compose',
        'service',
        'kill',
        'touch',
    }
)

_URL_CREDS_RE = re.compile(r'([a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s@]+:)([^@\s/]+)(@)')
_ENV_LINE_RE = re.compile(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$')


class ServiceToolsError(Exception):
    """Raised on invalid configuration input, unsafe file writes, or disallowed operations."""


@dataclass(frozen=True)
class ConfigFieldSpec:
    key: str
    label: str
    field_type: str = 'text'  # text | secret | bool | select | url | number
    default: str = ''
    placeholder: str = ''
    help_text: str = ''
    options: tuple[tuple[str, str], ...] = ()
    required: bool = False


@dataclass(frozen=True)
class ServiceSectionSpec:
    key: str
    title: str
    description: str
    check_key: Optional[str]
    fields: tuple[ConfigFieldSpec, ...]


@dataclass(frozen=True)
class ServiceCheckResult:
    key: str
    label: str
    ok: bool
    status: str  # ok | warning | error | skipped
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0


@dataclass(frozen=True)
class ServiceActionResult:
    ok: bool
    status: str  # ok | warning | error
    message: str
    output: str = ''
    commands: list[str] = field(default_factory=list)


SERVICE_SECTIONS: tuple[ServiceSectionSpec, ...] = (
    ServiceSectionSpec(
        key='general',
        title='Основные настройки, домен и безопасность',
        description='Базовые URL Mini App, хосты Django, секретный ключ, ключ шифрования продавцов и подключение к БД.',
        check_key='django_deploy',
        fields=(
            ConfigFieldSpec(
                key='WEBAPP_URL',
                label='WEBAPP_URL (Telegram Mini App / основной HTTPS URL)',
                field_type='url',
                placeholder='https://shop.example/marketplace/',
                help_text='Обязателен публичный HTTPS для Telegram WebApp и автоформирования webhook URL.',
                required=True,
            ),
            ConfigFieldSpec(
                key='MAX_WEBAPP_URL',
                label='MAX_WEBAPP_URL (MAX Mini App URL)',
                field_type='url',
                placeholder='https://shop.example/marketplace/max/',
                help_text='URL мини-приложения в настройках MAX для бизнеса.',
            ),
            ConfigFieldSpec(
                key='ALLOWED_HOSTS',
                label='ALLOWED_HOSTS',
                default='localhost,127.0.0.1',
                placeholder='shop.example,www.shop.example',
                help_text='Список разрешённых доменов через запятую.',
            ),
            ConfigFieldSpec(
                key='CSRF_TRUSTED_ORIGINS',
                label='CSRF_TRUSTED_ORIGINS',
                placeholder='https://shop.example',
                help_text='Доверенные origin (со схемой https://) через запятую.',
            ),
            ConfigFieldSpec(
                key='DEBUG',
                label='DEBUG (только для разработки!)',
                field_type='bool',
                default='false',
                help_text='В продакшене обязательно должно быть выключено (false).',
            ),
            ConfigFieldSpec(
                key='DJANGO_SECRET_KEY',
                label='DJANGO_SECRET_KEY',
                field_type='secret',
                placeholder='Длинная случайная строка (≥ 50 символов)',
                help_text='Секретный ключ подписи сессий и CSRF. Не выводится обратно в UI.',
                required=True,
            ),
            ConfigFieldSpec(
                key='PAYMENT_RETURN_URL',
                label='PAYMENT_RETURN_URL',
                field_type='url',
                placeholder='https://shop.example/marketplace/orders/',
                help_text='Явный HTTPS URL возврата после оплаты (нельзя использовать https://t.me/).',
                required=True,
            ),
            ConfigFieldSpec(
                key='SELLER_CREDENTIALS_ENCRYPTION_KEY',
                label='SELLER_CREDENTIALS_ENCRYPTION_KEY (Fernet)',
                field_type='secret',
                placeholder='Ключ Fernet (base64, 32 байта)',
                help_text='Опциональный ключ шифрования учётных данных продавцов (fernet://) и vault-файла.',
            ),
            ConfigFieldSpec(
                key='DATABASE_URL',
                label='DATABASE_URL',
                field_type='secret',
                placeholder='postgresql://user:pass@host:5432/dbname',
                help_text='Подключение к БД. В UI отображается только в маскированном виде.',
            ),
            ConfigFieldSpec(
                key='STOREFRONT_THEME',
                label='STOREFRONT_THEME (тема оформления сайта)',
                field_type='select',
                default=DEFAULT_THEME_SLUG,
                options=default_theme_registry.choices(),
                help_text='Тема оформления веб-витрины. По умолчанию classic для безопасного отката.',
            ),
            ConfigFieldSpec(
                key='MINIAPP_THEME',
                label='MINIAPP_THEME (тема Telegram / MAX Mini App)',
                field_type='select',
                default='',
                options=default_theme_registry.choices(include_inherit_option=True),
                help_text='Необязательное переопределение темы для мини-приложений. Пусто — как на сайте.',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='telegram',
        title='Telegram Bot и нативные платежи',
        description='Токен бота, секрет webhook, опциональный прокси и флаг Telegram Payments (sendInvoice).',
        check_key='telegram',
        fields=(
            ConfigFieldSpec(
                key='MESSENGER_PLATFORM',
                label='MESSENGER_PLATFORM',
                field_type='select',
                default='telegram',
                options=(('telegram', 'Telegram'), ('max', 'MAX')),
            ),
            ConfigFieldSpec(
                key='TELEGRAM_BOT_TOKEN',
                label='TELEGRAM_BOT_TOKEN',
                field_type='secret',
                placeholder='123456:ABC...',
                help_text='Токен от @BotFather.',
            ),
            ConfigFieldSpec(
                key='TELEGRAM_BOT_USERNAME',
                label='TELEGRAM_BOT_USERNAME',
                placeholder='my_shop_bot',
                help_text='Имя бота без @.',
            ),
            ConfigFieldSpec(
                key='TELEGRAM_WEBHOOK_SECRET',
                label='TELEGRAM_WEBHOOK_SECRET',
                field_type='secret',
                help_text='Передаётся в заголовке X-Telegram-Bot-Api-Secret-Token.',
            ),
            ConfigFieldSpec(
                key='TELEGRAM_PROXY',
                label='TELEGRAM_PROXY (опционально)',
                field_type='url',
                placeholder='http://127.0.0.1:10809',
            ),
            ConfigFieldSpec(
                key='TELEGRAM_NATIVE_PAYMENTS_ENABLED',
                label='TELEGRAM_NATIVE_PAYMENTS_ENABLED',
                field_type='bool',
                default='false',
                help_text='Включает sendInvoice. По умолчанию выключено; основной путь — WebApp.',
            ),
            ConfigFieldSpec(
                key='TELEGRAM_PAYMENTS_PROVIDER_TOKEN',
                label='TELEGRAM_PAYMENTS_PROVIDER_TOKEN',
                field_type='secret',
                help_text='Провайдер-токен из BotFather → Payments (если включён sendInvoice).',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='max',
        title='MAX мессенджер',
        description='Токен бота MAX, секрет webhook и параметры TLS (Russian Trusted CA включён по умолчанию).',
        check_key='max',
        fields=(
            ConfigFieldSpec(key='MAX_BOT_TOKEN', label='MAX_BOT_TOKEN', field_type='secret'),
            ConfigFieldSpec(key='MAX_BOT_USERNAME', label='MAX_BOT_USERNAME', placeholder='my_max_bot'),
            ConfigFieldSpec(
                key='MAX_WEBHOOK_SECRET',
                label='MAX_WEBHOOK_SECRET',
                field_type='secret',
                help_text='Заголовок X-Max-Bot-Api-Secret для HTTPS webhook.',
            ),
            ConfigFieldSpec(
                key='MAX_API_BASE',
                label='MAX_API_BASE',
                field_type='url',
                default='https://platform-api2.max.ru',
                placeholder='https://platform-api2.max.ru',
            ),
            ConfigFieldSpec(
                key='MAX_SSL_VERIFY',
                label='MAX_SSL_VERIFY',
                field_type='bool',
                default='true',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='yookassa',
        title='Оплата: YooKassa',
        description='Настройки основного эквайринга YooKassa, режима фискализации и проверки IP webhook.',
        check_key='yookassa',
        fields=(
            ConfigFieldSpec(
                key='ENABLED_PAYMENT_PROVIDERS',
                label='ENABLED_PAYMENT_PROVIDERS',
                default='robokassa,yookassa',
                placeholder='robokassa,yookassa',
            ),
            ConfigFieldSpec(
                key='DEFAULT_PAYMENT_PROVIDER',
                label='DEFAULT_PAYMENT_PROVIDER',
                field_type='select',
                default='yookassa',
                options=(
                    ('yookassa', 'YooKassa'),
                    ('robokassa', 'Robokassa'),
                    ('prodamus', 'Prodamus'),
                    ('tbank', 'Т-Касса (ИП/ООО)'),
                    ('fake', 'Fake (только тесты)'),
                ),
            ),
            ConfigFieldSpec(key='YOOMONEY_SHOP_ID', label='YOOMONEY_SHOP_ID'),
            ConfigFieldSpec(key='YOOMONEY_SECRET_KEY', label='YOOMONEY_SECRET_KEY', field_type='secret'),
            ConfigFieldSpec(
                key='YOOKASSA_TAX_MODE',
                label='YOOKASSA_TAX_MODE',
                field_type='select',
                default='npd_manual',
                options=(
                    ('npd_manual', 'НПД (ручной чек Мой налог)'),
                    ('yookassa_checks', 'Чеки от ЮKassa (авто)'),
                    ('fz54', '54-ФЗ (ИП/ООО)'),
                ),
            ),
            ConfigFieldSpec(
                key='YOOKASSA_VERIFY_WEBHOOK_IP',
                label='YOOKASSA_VERIFY_WEBHOOK_IP',
                field_type='bool',
                default='false',
                help_text='В продакшене рекомендуется true.',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='robokassa',
        title='Оплата: Robokassa (НПД / Робочеки СМЗ)',
        description='Логин магазина, пароли #1 и #2, алгоритм подписи SHA-256 и авточеки СМЗ в ФНС.',
        check_key='robokassa',
        fields=(
            ConfigFieldSpec(key='ROBOKASSA_MERCHANT_LOGIN', label='ROBOKASSA_MERCHANT_LOGIN'),
            ConfigFieldSpec(key='ROBOKASSA_PASSWORD_1', label='ROBOKASSA_PASSWORD_1', field_type='secret'),
            ConfigFieldSpec(key='ROBOKASSA_PASSWORD_2', label='ROBOKASSA_PASSWORD_2', field_type='secret'),
            ConfigFieldSpec(
                key='ROBOKASSA_HASH_ALGO',
                label='ROBOKASSA_HASH_ALGO',
                field_type='select',
                default='sha256',
                options=(('sha256', 'SHA-256 (рекомендуется)'), ('sha512', 'SHA-512'), ('md5', 'MD5')),
            ),
            ConfigFieldSpec(key='ROBOKASSA_IS_TEST', label='ROBOKASSA_IS_TEST', field_type='bool', default='true'),
            ConfigFieldSpec(
                key='ROBOKASSA_SMZ_RECEIPT_ENABLED',
                label='ROBOKASSA_SMZ_RECEIPT_ENABLED',
                field_type='bool',
                default='true',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='prodamus',
        title='Оплата: Prodamus (зарубежные карты, опционально)',
        description='Адаптер для приёма Visa/Mastercard (BY / заграница). Выключен по умолчанию.',
        check_key='prodamus',
        fields=(
            ConfigFieldSpec(key='PRODAMUS_ENABLED', label='PRODAMUS_ENABLED', field_type='bool', default='false'),
            ConfigFieldSpec(
                key='PRODAMUS_SHOP_URL',
                label='PRODAMUS_SHOP_URL',
                field_type='url',
                placeholder='https://demo.payform.ru',
            ),
            ConfigFieldSpec(key='PRODAMUS_SECRET_KEY', label='PRODAMUS_SECRET_KEY', field_type='secret'),
            ConfigFieldSpec(key='PRODAMUS_SYS_CODE', label='PRODAMUS_SYS_CODE'),
        ),
    ),
    ServiceSectionSpec(
        key='cdek',
        title='Доставка: СДЭК и карта ПВЗ',
        description='Общие настройки служб доставки, стран, интерактивной карты ПВЗ (Web) и API СДЭК v2.',
        check_key='cdek',
        fields=(
            ConfigFieldSpec(
                key='ENABLED_DELIVERY_PROVIDERS',
                label='ENABLED_DELIVERY_PROVIDERS',
                default='cdek,russian_post,ozon_delivery',
            ),
            ConfigFieldSpec(key='SUPPORTED_COUNTRIES', label='SUPPORTED_COUNTRIES', default='RU,BY'),
            ConfigFieldSpec(key='CDEK_CLIENT_ID', label='CDEK_CLIENT_ID'),
            ConfigFieldSpec(key='CDEK_CLIENT_SECRET', label='CDEK_CLIENT_SECRET', field_type='secret'),
            ConfigFieldSpec(key='CDEK_TEST', label='CDEK_TEST (sandbox)', field_type='bool', default='true'),
            ConfigFieldSpec(key='CDEK_FROM_CITY_CODE', label='CDEK_FROM_CITY_CODE', field_type='number', default='44'),
            ConfigFieldSpec(key='PVZ_MAP_ENABLED', label='PVZ_MAP_ENABLED (карта Leaflet/OSM в Web)', field_type='bool', default='true'),
        ),
    ),
    ServiceSectionSpec(
        key='russian_post',
        title='Доставка: Почта России',
        description='Токены Отправка API (при наличии договора НПД) либо публичный тарифный расчёт с лимитом трекинга 100/день.',
        check_key='russian_post',
        fields=(
            ConfigFieldSpec(key='RUSSIAN_POST_ACCESS_TOKEN', label='RUSSIAN_POST_ACCESS_TOKEN', field_type='secret'),
            ConfigFieldSpec(key='RUSSIAN_POST_USER_KEY', label='RUSSIAN_POST_USER_KEY', field_type='secret'),
            ConfigFieldSpec(
                key='RUSSIAN_POST_TRACKING_API_KEY',
                label='RUSSIAN_POST_TRACKING_API_KEY',
                field_type='secret',
            ),
            ConfigFieldSpec(key='RUSSIAN_POST_FROM_INDEX', label='RUSSIAN_POST_FROM_INDEX', default='360000'),
            ConfigFieldSpec(
                key='RUSSIAN_POST_DAILY_TRACK_LIMIT',
                label='RUSSIAN_POST_DAILY_TRACK_LIMIT',
                field_type='number',
                default='100',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='ozon_delivery',
        title='Доставка: Ozon Delivery и секрет webhook доставки',
        description='OAuth-ключи Ozon Доставки для бизнеса (только РФ) и общий секрет входящих webhook доставки.',
        check_key='ozon_delivery',
        fields=(
            ConfigFieldSpec(key='OZON_DELIVERY_CLIENT_ID', label='OZON_DELIVERY_CLIENT_ID'),
            ConfigFieldSpec(
                key='OZON_DELIVERY_CLIENT_SECRET',
                label='OZON_DELIVERY_CLIENT_SECRET',
                field_type='secret',
            ),
            ConfigFieldSpec(key='OZON_DELIVERY_DROPOFF_POINT_ID', label='OZON_DELIVERY_DROPOFF_POINT_ID'),
            ConfigFieldSpec(
                key='DELIVERY_WEBHOOK_SECRET',
                label='DELIVERY_WEBHOOK_SECRET',
                field_type='secret',
                help_text='Передаётся в заголовке X-Webhook-Secret или Bearer.',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='tbank',
        title='Оплата: Т-Касса (ИП/ООО, СБП, Мультирасчёты)',
        description='Для режима ИП/ООО (агентские чеки 54-ФЗ и сплитование Shops). Секреты хранятся только в env/vault, не в БД.',
        check_key='tbank',
        fields=(
            ConfigFieldSpec(key='TBANK_TERMINAL_KEY', label='TBANK_TERMINAL_KEY'),
            ConfigFieldSpec(key='TBANK_PASSWORD', label='TBANK_PASSWORD', field_type='secret'),
            ConfigFieldSpec(key='TBANK_IS_TEST', label='TBANK_IS_TEST (тестовый терминал)', field_type='bool', default='true'),
            ConfigFieldSpec(
                key='TBANK_MULTICALC_ENABLED',
                label='TBANK_MULTICALC_ENABLED (Мультирасчёты / сплит)',
                field_type='bool',
                default='false',
            ),
            ConfigFieldSpec(
                key='TBANK_TAXATION',
                label='TBANK_TAXATION (система налогообложения 54-ФЗ)',
                field_type='select',
                default='',
                options=(
                    ('', 'Авто (из TaxRegime продавца)'),
                    ('osn', 'ОСН'),
                    ('usn_income', 'УСН доходы'),
                    ('usn_income_outcome', 'УСН доходы минус расходы'),
                    ('esn', 'ЕСХН'),
                    ('patent', 'ПСН (патент)'),
                ),
            ),
            ConfigFieldSpec(
                key='PAYMENT_ROUTING_MODE',
                label='PAYMENT_ROUTING_MODE (маршрутизация оплаты)',
                field_type='select',
                default='separate',
                options=(
                    ('separate', 'separate — отдельные платежи (НПД по умолчанию)'),
                    ('split', 'split — единый платёж со сплитованием (ИП/ООО)'),
                ),
            ),
            ConfigFieldSpec(
                key='YOOKASSA_SPLIT_PAYMENTS_ENABLED',
                label='YOOKASSA_SPLIT_PAYMENTS_ENABLED (сплит ЮKassa, ИП/ООО)',
                field_type='bool',
                default='false',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='yandex_delivery',
        title='Доставка: Яндекс Доставка ПВЗ / NDD (ИП/ООО, замена Boxberry)',
        description='Сеть ПВЗ Boxberry закрыта 01.10.2025, BoxberryProvider удалён и заменён на Яндекс Доставку B2B API (требуется договор ИП/ООО).',
        check_key='yandex_delivery',
        fields=(
            ConfigFieldSpec(key='YANDEX_DELIVERY_TOKEN', label='YANDEX_DELIVERY_TOKEN (Bearer OAuth)', field_type='secret'),
            ConfigFieldSpec(key='YANDEX_DELIVERY_SOURCE_STATION_ID', label='YANDEX_DELIVERY_SOURCE_STATION_ID'),
            ConfigFieldSpec(
                key='YANDEX_DELIVERY_TEST',
                label='YANDEX_DELIVERY_TEST (sandbox b2b.taxi.tst.yandex.net)',
                field_type='bool',
                default='true',
            ),
            ConfigFieldSpec(
                key='YANDEX_DELIVERY_WEBHOOK_SECRET',
                label='YANDEX_DELIVERY_WEBHOOK_SECRET (JWT / HMAC)',
                field_type='secret',
            ),
        ),
    ),
    ServiceSectionSpec(
        key='email',
        title='Уведомления: Email / SMTP',
        description='Уведомления покупателям и напоминания мастерам об отправке заказов.',
        check_key='email',
        fields=(
            ConfigFieldSpec(
                key='EMAIL_PROVIDER',
                label='EMAIL_PROVIDER',
                field_type='select',
                default='console',
                options=(('console', 'Console (лог)'), ('django', 'SMTP (Django MAILERS)')),
            ),
            ConfigFieldSpec(key='EMAIL_HOST', label='EMAIL_HOST', placeholder='smtp.yandex.ru'),
            ConfigFieldSpec(key='EMAIL_PORT', label='EMAIL_PORT', field_type='number', default='587'),
            ConfigFieldSpec(key='EMAIL_HOST_USER', label='EMAIL_HOST_USER'),
            ConfigFieldSpec(key='EMAIL_HOST_PASSWORD', label='EMAIL_HOST_PASSWORD', field_type='secret'),
            ConfigFieldSpec(key='EMAIL_USE_TLS', label='EMAIL_USE_TLS', field_type='bool', default='true'),
            ConfigFieldSpec(key='EMAIL_USE_SSL', label='EMAIL_USE_SSL', field_type='bool', default='false'),
            ConfigFieldSpec(
                key='DEFAULT_FROM_EMAIL',
                label='DEFAULT_FROM_EMAIL',
                placeholder='shop@your-domain.example',
            ),
        ),
    ),
)

ALL_FIELDS_BY_KEY: dict[str, ConfigFieldSpec] = {
    spec.key: spec for section in SERVICE_SECTIONS for spec in section.fields
}
SECRET_FIELD_KEYS: frozenset[str] = frozenset(
    spec.key for spec in ALL_FIELDS_BY_KEY.values() if spec.field_type == 'secret'
)
SECTION_BY_KEY: dict[str, ServiceSectionSpec] = {sec.key: sec for sec in SERVICE_SECTIONS}

CHECK_LABELS: dict[str, str] = {
    'django_deploy': 'Django и настройки деплоя',
    'database': 'База данных',
    'telegram': 'Telegram Bot API',
    'max': 'MAX Bot API',
    'yookassa': 'YooKassa API',
    'robokassa': 'Robokassa (подпись и конфиг)',
    'prodamus': 'Prodamus (HMAC-подпись)',
    'tbank': 'Т-Касса (SHA-256 Token и конфиг, ИП/ООО)',
    'cdek': 'СДЭК OAuth v2',
    'russian_post': 'Почта России',
    'ozon_delivery': 'Ozon Delivery OAuth',
    'yandex_delivery': 'Яндекс Доставка B2B API (ИП/ООО)',
    'email': 'Email / SMTP',
}


def _is_truthy(raw: str | bool | None, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    val = str(raw).strip().lower()
    if not val:
        return default
    return val in ('1', 'true', 'yes', 'on')


def _is_placeholder(value: str) -> bool:
    low = value.strip().lower()
    if not low:
        return True
    markers = (
        'your_telegram_bot_token',
        'your_bot_username',
        'your_shop_id',
        'your_secret_key',
        'your_cdek_client_id',
        'your_cdek_client_secret',
        'change-me-to-a-long-random-string',
        'your-domain.example',
    )
    return any(m in low for m in markers)


def mask_secret_value(value: str, *, key: str = '') -> str:
    """Return a masked display string for a secret value; never leaks plaintext."""
    raw = str(value or '').strip()
    if not raw:
        return ''
    if key == 'DATABASE_URL':
        try:
            return str(parse_and_mask_database_url(raw)['masked_url'])
        except Exception:
            return _URL_CREDS_RE.sub(r'\1****\3', raw)
    if raw.startswith('fernet://'):
        tail = raw[-4:] if len(raw) >= 13 else ''
        return f'fernet://••••{tail}' if tail else 'fernet://••••••'
    if raw.startswith(('env://', 'vault://')):
        return raw
    if len(raw) >= 8:
        return f'••••{raw[-4:]}'
    return '••••••'


def redact_secrets_in_text(text: str, secret_values: Iterable[str] = ()) -> str:
    """Strip plaintext secrets and URL credentials from diagnostic strings."""
    result = str(text or '')
    result = _URL_CREDS_RE.sub(r'\1****\3', result)
    for raw in sorted({str(s) for s in secret_values if s and len(str(s)) >= 4}, key=len, reverse=True):
        result = result.replace(raw, '****')
    return result


def _collect_secret_values(config: Mapping[str, str]) -> list[str]:
    vals: list[str] = []
    for k in SECRET_FIELD_KEYS:
        v = str(config.get(k) or '').strip()
        if not v:
            continue
        vals.append(v)
        if k == 'DATABASE_URL':
            try:
                parsed = urlparse(v)
                if parsed.password:
                    vals.append(parsed.password)
            except Exception:
                pass
    return vals


def resolve_env_file_path(explicit_path: Optional[str | Path] = None) -> Path:
    """Resolve the managed `.env` file path strictly from server-side config."""
    if explicit_path is not None and str(explicit_path).strip():
        return Path(explicit_path).expanduser().resolve()
    env_override = os.getenv('MARKETBASE_ENV_FILE', '').strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    try:
        from django.conf import settings

        if settings.configured:
            cfg_path = getattr(settings, 'MARKETBASE_ENV_FILE', None)
            if cfg_path and str(cfg_path).strip():
                return Path(cfg_path).expanduser().resolve()
            base_dir = getattr(settings, 'BASE_DIR', None)
            if base_dir:
                return (Path(base_dir) / '.env').resolve()
    except Exception:
        pass
    return (Path.cwd() / '.env').resolve()


def _unquote_env_value(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        inner = s[1:-1]
        if s[0] == '"':
            inner = inner.replace('\\"', '"').replace('\\\\', '\\')
        return inner
    return s


def _format_env_value(value: str) -> str:
    if any(ch in value for ch in ('\r', '\n', '\x00')):
        raise ServiceToolsError('Значение переменной окружения не может содержать переводы строк или NUL.')
    if value == '':
        return ''
    if any(ch in value for ch in (' ', '\t', '#', '"', "'", '=')):
        escaped = value.replace('\\', '\\\\').replace('"', '\\"')
        return f'"{escaped}"'
    return value


def load_env_file(env_path: Path) -> dict[str, str]:
    """Read key=value pairs from an existing `.env` file without executing shell syntax."""
    if not env_path.is_file():
        return {}
    data: dict[str, str] = {}
    for line in env_path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        data[match.group(1)] = _unquote_env_value(match.group(2))
    return data


def read_effective_service_config(env_path: Path) -> dict[str, str]:
    """Merge `.env` values with `os.environ` fallback for managed keys."""
    file_vals = load_env_file(env_path)
    effective: dict[str, str] = {}
    for key, spec in ALL_FIELDS_BY_KEY.items():
        if key in file_vals:
            effective[key] = file_vals[key]
        elif key in os.environ:
            effective[key] = os.environ[key]
        else:
            effective[key] = spec.default
    return effective


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def validate_theme_config_updates(updates: Mapping[str, Any]) -> None:
    """Validate STOREFRONT_THEME and MINIAPP_THEME updates against the theme registry."""
    if 'STOREFRONT_THEME' in updates:
        raw_web = normalize_theme_slug(updates.get('STOREFRONT_THEME'))
        if raw_web and not default_theme_registry.has(raw_web):
            allowed = ', '.join(t.slug for t in default_theme_registry.list_themes())
            raise ServiceToolsError(
                f'Неизвестная тема витрины {raw_web!r}. Допустимые значения: {allowed}.'
            )
    if 'MINIAPP_THEME' in updates:
        raw_mini = normalize_theme_slug(updates.get('MINIAPP_THEME'))
        if raw_mini and not default_theme_registry.has(raw_mini):
            allowed = ', '.join(t.slug for t in default_theme_registry.list_themes())
            raise ServiceToolsError(
                f'Неизвестная тема Mini App {raw_mini!r}. Допустимые значения: пусто или {allowed}.'
            )


def save_service_config(
    env_path: Path,
    updates: Mapping[str, str],
    *,
    clear_keys: Iterable[str] = (),
    backup_dir: Optional[Path] = None,
    apply_to_environ: bool = True,
) -> dict[str, Any]:
    """Atomically update managed keys in `.env`, preserving comments and never wiping blank secrets."""
    clear_set = {str(k).strip() for k in clear_keys if str(k).strip() in ALL_FIELDS_BY_KEY}
    to_set: dict[str, str] = {}

    validate_theme_config_updates(
        {k: v for k, v in updates.items() if str(k).strip() not in clear_set}
    )

    for raw_key, raw_val in updates.items():
        key = str(raw_key).strip()
        if key not in ALL_FIELDS_BY_KEY:
            continue
        val = '' if raw_val is None else str(raw_val).strip()
        if any(ch in val for ch in ('\r', '\n', '\x00')):
            raise ServiceToolsError(f'Недопустимые символы перевода строки в поле {key}.')
        spec = ALL_FIELDS_BY_KEY[key]
        if key in clear_set:
            to_set[key] = ''
            continue
        if spec.field_type == 'secret' and val == '':
            # Never wipe an existing secret when a password input is submitted blank.
            continue
        if key in ('STOREFRONT_THEME', 'MINIAPP_THEME'):
            val = normalize_theme_slug(val)
            if key == 'STOREFRONT_THEME' and not val:
                val = DEFAULT_THEME_SLUG
        to_set[key] = val

    for key in clear_set:
        to_set[key] = ''

    env_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Optional[Path] = None
    existing_lines: list[str] = []
    if env_path.is_file():
        existing_lines = env_path.read_text(encoding='utf-8').splitlines()
        target_backup_dir = Path(backup_dir) if backup_dir is not None else env_path.parent
        target_backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        backup_path = target_backup_dir / f'env-backup-{stamp}.bak'
        backup_path.write_text('\n'.join(existing_lines) + ('\n' if existing_lines else ''), encoding='utf-8')
        _chmod_private(backup_path)

    written_keys: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) in to_set:
            key = match.group(1)
            formatted = _format_env_value(to_set[key])
            new_lines.append(f'{key}={formatted}')
            written_keys.add(key)
        else:
            new_lines.append(line)

    missing_keys = [k for k in to_set if k not in written_keys]
    if missing_keys:
        if new_lines and new_lines[-1].strip():
            new_lines.append('')
        for key in missing_keys:
            formatted = _format_env_value(to_set[key])
            new_lines.append(f'{key}={formatted}')

    content = '\n'.join(new_lines) + '\n'
    fd, tmp_name = tempfile.mkstemp(prefix='.env.tmp.', dir=str(env_path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(content)
        _chmod_private(Path(tmp_name))
        os.replace(tmp_name, env_path)
        _chmod_private(env_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    if apply_to_environ:
        from django.conf import settings as django_settings

        for key, val in to_set.items():
            if key in clear_set:
                os.environ.pop(key, None)
                if key in ('STOREFRONT_THEME', 'MINIAPP_THEME') and django_settings.configured:
                    setattr(
                        django_settings,
                        key,
                        DEFAULT_THEME_SLUG if key == 'STOREFRONT_THEME' else '',
                    )
            else:
                os.environ[key] = val
                if key in ('STOREFRONT_THEME', 'MINIAPP_THEME') and django_settings.configured:
                    setattr(django_settings, key, val)

    return {
        'env_path': str(env_path),
        'updated_keys': sorted(k for k in to_set if k not in clear_set),
        'cleared_keys': sorted(clear_set),
        'backup_path': str(backup_path) if backup_path else None,
    }


def generate_fernet_key() -> str:
    """Generate a URL-safe base64-encoded 32-byte key compatible with Fernet."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('ascii')


def is_fernet_available() -> bool:
    """Return True when the optional `cryptography.fernet.Fernet` class is importable."""
    try:
        from cryptography.fernet import Fernet  # noqa: F401

        return True
    except ImportError:
        return False


def save_encrypted_secrets_vault(
    vault_path: Path,
    config: Mapping[str, str],
    *,
    encryption_key: str,
    fernet_cls: Optional[Any] = None,
) -> Path:
    """Encrypt all non-empty secret keys into a single Fernet-protected vault file."""
    payload = {
        k: str(config[k])
        for k in sorted(SECRET_FIELD_KEYS)
        if k != 'SELLER_CREDENTIALS_ENCRYPTION_KEY' and str(config.get(k) or '').strip()
    }
    token_ref = encrypt_secret_fernet(
        json.dumps(payload, ensure_ascii=False, separators=(',', ':')),
        encryption_key=encryption_key,
        fernet_cls=fernet_cls,
    )
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.vault.tmp.', dir=str(vault_path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(
                json.dumps(
                    {
                        'format': 'marketbase-fernet-vault-v1',
                        'updated_at': datetime.now(timezone.utc).isoformat(),
                        'keys_count': len(payload),
                        'cipher': token_ref,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + '\n'
            )
        _chmod_private(Path(tmp_name))
        os.replace(tmp_name, vault_path)
        _chmod_private(vault_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return vault_path


def load_encrypted_secrets_vault(
    vault_path: Path,
    *,
    encryption_key: str,
    fernet_cls: Optional[Any] = None,
) -> dict[str, str]:
    """Decrypt and load secret key/value pairs from a Fernet vault file."""
    raw = json.loads(vault_path.read_text(encoding='utf-8'))
    cipher = str(raw.get('cipher') or '')
    plaintext = decrypt_secret_fernet(
        cipher,
        encryption_key=encryption_key,
        fernet_cls=fernet_cls,
    )
    decoded = json.loads(plaintext)
    if not isinstance(decoded, dict):
        raise ServiceToolsError('Некорректный формат содержимого зашифрованного vault-файла.')
    return {str(k): str(v) for k, v in decoded.items()}


def export_masked_env_template(config: Mapping[str, str]) -> str:
    """Export `.env` template with every secret field replaced by safe placeholders."""
    lines = [
        '# Шаблон конфигурации сервиса (сформировано мастером /admin/service-setup/)',
        '# Все секретные ключи, токены и пароли заменены на <СЕКРЕТ>.',
        '',
    ]
    for section in SERVICE_SECTIONS:
        lines.append(f'# --- {section.title} ---')
        for spec in section.fields:
            raw = str(config.get(spec.key) or spec.default or '').strip()
            if spec.key == 'DATABASE_URL' and raw:
                try:
                    display = str(parse_and_mask_database_url(raw)['env_template_url'])
                except Exception:
                    display = '<СЕКРЕТ>'
            elif spec.field_type == 'secret':
                display = '<СЕКРЕТ>' if raw else ''
            else:
                display = raw
            lines.append(f'{spec.key}={display}')
        lines.append('')
    return '\n'.join(lines)


def build_webhook_urls(webapp_url: str, max_webapp_url: str = '') -> list[dict[str, str]]:
    """Build canonical webhook callback URLs from the configured public HTTPS base URL."""
    base_source = (webapp_url or max_webapp_url or '').strip()
    if not base_source:
        return []
    parsed = urlparse(base_source)
    if not parsed.scheme or not parsed.netloc:
        return []
    origin = f'{parsed.scheme}://{parsed.netloc}'
    prefix = '/marketplace'
    return [
        {'service': 'Telegram Bot Webhook', 'url': f'{origin}{prefix}/api/webhooks/telegram/'},
        {'service': 'MAX Bot Webhook', 'url': f'{origin}{prefix}/api/webhooks/max/'},
        {'service': 'YooKassa HTTP Notifications', 'url': f'{origin}{prefix}/api/webhooks/payment/yookassa/'},
        {'service': 'Robokassa ResultURL', 'url': f'{origin}{prefix}/api/webhooks/payment/robokassa/'},
        {'service': 'Prodamus Webhook', 'url': f'{origin}{prefix}/api/webhooks/payment/prodamus/'},
        {'service': 'Т-Касса NotificationURL (ИП/ООО)', 'url': f'{origin}{prefix}/api/webhooks/payment/tbank/'},
        {'service': 'СДЭК Webhook', 'url': f'{origin}{prefix}/api/webhooks/delivery/cdek/'},
        {'service': 'Почта России Webhook', 'url': f'{origin}{prefix}/api/webhooks/delivery/russian_post/'},
        {'service': 'Ozon Delivery Webhook', 'url': f'{origin}{prefix}/api/webhooks/delivery/ozon_delivery/'},
        {'service': 'Яндекс Доставка Webhook (ИП/ООО)', 'url': f'{origin}{prefix}/api/webhooks/delivery/yandex_delivery/'},
    ]


def build_deploy_checklist(config: Mapping[str, str]) -> list[dict[str, Any]]:
    """Compute a quick readiness checklist for production deploy."""
    webapp = str(config.get('WEBAPP_URL') or '').strip()
    ret_url = str(config.get('PAYMENT_RETURN_URL') or '').strip()
    secret_key = str(config.get('DJANGO_SECRET_KEY') or '').strip()
    debug_on = _is_truthy(config.get('DEBUG'), False)
    return [
        {
            'label': 'DEBUG выключен (false)',
            'ok': not debug_on,
            'hint': 'В продакшене DEBUG обязан быть false.' if debug_on else 'OK',
        },
        {
            'label': 'Сильный DJANGO_SECRET_KEY',
            'ok': bool(secret_key and len(secret_key) >= 32 and not _is_placeholder(secret_key)),
            'hint': 'Задайте случайную строку длиной не менее 32 символов.'
            if not (secret_key and len(secret_key) >= 32 and not _is_placeholder(secret_key))
            else 'OK',
        },
        {
            'label': 'Публичный HTTPS WEBAPP_URL',
            'ok': webapp.startswith('https://') and not _is_placeholder(webapp),
            'hint': 'Должен начинаться с https:// и указывать на ваш домен.'
            if not (webapp.startswith('https://') and not _is_placeholder(webapp))
            else 'OK',
        },
        {
            'label': 'Валидный PAYMENT_RETURN_URL',
            'ok': ret_url.startswith('https://') and not ret_url.startswith('https://t.me/') and not _is_placeholder(ret_url),
            'hint': 'Укажите HTTPS-страницу заказов вашего магазина, не https://t.me/.',
        },
        {
            'label': 'Настроен хотя бы один мессенджер (Telegram / MAX)',
            'ok': (
                (bool(config.get('TELEGRAM_BOT_TOKEN')) and not _is_placeholder(str(config.get('TELEGRAM_BOT_TOKEN'))))
                or (bool(config.get('MAX_BOT_TOKEN')) and not _is_placeholder(str(config.get('MAX_BOT_TOKEN'))))
            ),
            'hint': 'Заполните токен Telegram или MAX бота.',
        },
        {
            'label': 'Настроен хотя бы один платёжный провайдер (YooKassa / Robokassa / Т-Касса)',
            'ok': (
                (
                    bool(config.get('YOOMONEY_SHOP_ID'))
                    and bool(config.get('YOOMONEY_SECRET_KEY'))
                    and not _is_placeholder(str(config.get('YOOMONEY_SECRET_KEY')))
                )
                or (
                    bool(config.get('ROBOKASSA_MERCHANT_LOGIN'))
                    and bool(config.get('ROBOKASSA_PASSWORD_1'))
                    and bool(config.get('ROBOKASSA_PASSWORD_2'))
                )
                or (
                    bool(config.get('TBANK_TERMINAL_KEY'))
                    and bool(config.get('TBANK_PASSWORD'))
                )
            ),
            'hint': 'Заполните ключи YooKassa, Robokassa или Т-Кассы.',
        },
    ]


def _make_check_result(
    key: str,
    ok: bool,
    status: str,
    message: str,
    started: float,
    secrets_list: Iterable[str],
    details: Optional[dict[str, Any]] = None,
) -> ServiceCheckResult:
    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    safe_msg = redact_secrets_in_text(message, secrets_list)
    safe_details = {
        str(dk): redact_secrets_in_text(str(dv), secrets_list)
        for dk, dv in (details or {}).items()
    }
    return ServiceCheckResult(
        key=key,
        label=CHECK_LABELS.get(key, key),
        ok=ok,
        status=status,
        message=safe_msg,
        details=safe_details,
        duration_ms=duration_ms,
    )


def _check_django_deploy(config: Mapping[str, str], secrets_list: list[str]) -> ServiceCheckResult:
    started = time.monotonic()
    issues: list[str] = []
    warnings: list[str] = []
    try:
        sys_issues = run_checks()
        for item in sys_issues:
            if item.is_serious():
                issues.append(f'{item.id}: {item.msg}')
            else:
                warnings.append(f'{item.id}: {item.msg}')
    except Exception as exc:
        issues.append(f'Ошибка Django system check: {exc}')

    pending_count = 0
    try:
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        pending_count = len(executor.migration_plan(targets))
        if pending_count:
            warnings.append(f'Неприменённых миграций: {pending_count}')
    except Exception as exc:
        warnings.append(f'Не удалось проверить миграции: {exc}')

    if _is_truthy(config.get('DEBUG'), False):
        warnings.append('DEBUG=true (для продакшена нужно false).')
    secret_key = str(config.get('DJANGO_SECRET_KEY') or '').strip()
    if not secret_key or _is_placeholder(secret_key):
        warnings.append('DJANGO_SECRET_KEY не задан или содержит заглушку.')
    webapp_url = str(config.get('WEBAPP_URL') or '').strip()
    if webapp_url and not webapp_url.startswith('https://'):
        warnings.append('WEBAPP_URL должен использовать HTTPS для Mini App.')
    return_url = str(config.get('PAYMENT_RETURN_URL') or '').strip()
    if return_url.startswith('https://t.me/'):
        issues.append('PAYMENT_RETURN_URL не должен указывать на https://t.me/.')

    if issues:
        return _make_check_result(
            'django_deploy',
            False,
            'error',
            '; '.join(issues + warnings),
            started,
            secrets_list,
            {'pending_migrations': pending_count},
        )
    if warnings:
        return _make_check_result(
            'django_deploy',
            True,
            'warning',
            'Django check OK, есть замечания: ' + '; '.join(warnings),
            started,
            secrets_list,
            {'pending_migrations': pending_count},
        )
    return _make_check_result(
        'django_deploy',
        True,
        'ok',
        'Django check пройден, неприменённых миграций нет, базовые URL корректны.',
        started,
        secrets_list,
        {'pending_migrations': pending_count},
    )


def _check_database(config: Mapping[str, str], secrets_list: list[str]) -> ServiceCheckResult:
    del config
    started = time.monotonic()
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT 1')
            cur.fetchone()
        info = inspect_database()
        return _make_check_result(
            'database',
            True,
            'ok' if info.pending_migrations_count == 0 else 'warning',
            f'БД доступна ({info.provider.upper()}, записей: {info.total_rows}, ожидает миграций: {info.pending_migrations_count}).',
            started,
            secrets_list,
            {'provider': info.provider, 'pending_migrations': info.pending_migrations_count},
        )
    except Exception as exc:
        return _make_check_result('database', False, 'error', f'Ошибка подключения к БД: {exc}', started, secrets_list)


def _check_telegram(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    token = str(config.get('TELEGRAM_BOT_TOKEN') or '').strip()
    if not token or _is_placeholder(token):
        return _make_check_result('telegram', False, 'skipped', 'TELEGRAM_BOT_TOKEN не задан.', started, secrets_list)
    if ':' not in token:
        return _make_check_result('telegram', False, 'error', 'Некорректный формат TELEGRAM_BOT_TOKEN.', started, secrets_list)
    proxy = str(config.get('TELEGRAM_PROXY') or '').strip()
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        resp = requests.get(
            f'https://api.telegram.org/bot{token}/getMe',
            timeout=timeout,
            proxies=proxies,
        )
        data = resp.json() if resp.content else {}
        if resp.ok and data.get('ok'):
            bot_user = (data.get('result') or {}).get('username', '')
            webapp = str(config.get('WEBAPP_URL') or '').strip()
            suffix = '' if webapp.startswith('https://') else ' (Внимание: WEBAPP_URL не HTTPS).'
            return _make_check_result(
                'telegram',
                True,
                'ok' if webapp.startswith('https://') else 'warning',
                f'Telegram бот @{bot_user} отвечает.{suffix}',
                started,
                secrets_list,
                {'username': bot_user},
            )
        return _make_check_result(
            'telegram',
            False,
            'error',
            f'Telegram API вернул HTTP {resp.status_code}: {data.get("description") or "ошибка"}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('telegram', False, 'error', f'Ошибка связи с Telegram API: {exc}', started, secrets_list)


def _check_max(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    token = str(config.get('MAX_BOT_TOKEN') or '').strip()
    if not token or _is_placeholder(token):
        return _make_check_result('max', False, 'skipped', 'MAX_BOT_TOKEN не задан.', started, secrets_list)
    base = str(config.get('MAX_API_BASE') or 'https://platform-api2.max.ru').strip().rstrip('/')
    try:
        resp = requests.get(
            f'{base}/me',
            headers={'Authorization': token},
            timeout=timeout,
            verify=ssl_verify_arg(),
        )
        data = resp.json() if resp.content else {}
        if resp.ok:
            name = data.get('username') or data.get('name') or 'OK'
            return _make_check_result('max', True, 'ok', f'MAX API отвечает ({name}).', started, secrets_list)
        return _make_check_result(
            'max',
            False,
            'error',
            f'MAX API вернул HTTP {resp.status_code}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('max', False, 'error', f'Ошибка связи с MAX API: {exc}', started, secrets_list)


def _check_yookassa(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    shop_id = str(config.get('YOOMONEY_SHOP_ID') or '').strip()
    secret_key = str(config.get('YOOMONEY_SECRET_KEY') or '').strip()
    if not shop_id or not secret_key or _is_placeholder(shop_id) or _is_placeholder(secret_key):
        return _make_check_result(
            'yookassa',
            False,
            'skipped',
            'YOOMONEY_SHOP_ID или YOOMONEY_SECRET_KEY не заданы.',
            started,
            secrets_list,
        )
    return_url = str(config.get('PAYMENT_RETURN_URL') or '').strip()
    if return_url.startswith('https://t.me/'):
        return _make_check_result(
            'yookassa',
            False,
            'error',
            'PAYMENT_RETURN_URL не должен указывать на https://t.me/.',
            started,
            secrets_list,
        )
    try:
        resp = requests.get(
            'https://api.yookassa.ru/v3/me',
            auth=(shop_id, secret_key),
            timeout=timeout,
        )
        data = resp.json() if resp.content else {}
        if resp.ok:
            status = data.get('status') or 'ok'
            test_flag = data.get('test')
            mode = 'test' if test_flag else 'live'
            return _make_check_result(
                'yookassa',
                True,
                'ok',
                f'YooKassa API отвечает: status={status}, режим={mode}, tax_mode={config.get("YOOKASSA_TAX_MODE") or "npd_manual"}.',
                started,
                secrets_list,
                {'mode': mode, 'status': status},
            )
        return _make_check_result(
            'yookassa',
            False,
            'error',
            f'YooKassa API вернул HTTP {resp.status_code}: {data.get("description") or "проверьте ключи"}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('yookassa', False, 'error', f'Ошибка связи с YooKassa API: {exc}', started, secrets_list)


def _check_robokassa(config: Mapping[str, str], secrets_list: list[str]) -> ServiceCheckResult:
    started = time.monotonic()
    login = str(config.get('ROBOKASSA_MERCHANT_LOGIN') or '').strip()
    pw1 = str(config.get('ROBOKASSA_PASSWORD_1') or '').strip()
    pw2 = str(config.get('ROBOKASSA_PASSWORD_2') or '').strip()
    if not login or not pw1 or not pw2:
        return _make_check_result(
            'robokassa',
            False,
            'skipped',
            'Не заполнены логин и/или пароли #1/#2 Robokassa.',
            started,
            secrets_list,
        )
    try:
        provider = RobokassaProvider(
            merchant_login=login,
            password_1=pw1,
            password_2=pw2,
            hash_algo=str(config.get('ROBOKASSA_HASH_ALGO') or 'sha256'),
            is_test=_is_truthy(config.get('ROBOKASSA_IS_TEST'), True),
            smz_receipt_enabled=_is_truthy(config.get('ROBOKASSA_SMZ_RECEIPT_ENABLED'), True),
        )
        sig1 = provider.compute_payment_signature('100.00', '1')
        sig2 = provider.compute_result_signature('100.00', '1')
        if not sig1 or not sig2:
            raise ValueError('Пустая тестовая подпись.')
        mode = 'test' if provider.is_test else 'live'
        return _make_check_result(
            'robokassa',
            True,
            'ok',
            f'Конфигурация Robokassa валидна (algo={provider.hash_algo}, режим={mode}, SMZ={provider.smz_receipt_enabled}).',
            started,
            secrets_list,
            {'algo': provider.hash_algo, 'mode': mode},
        )
    except Exception as exc:
        return _make_check_result('robokassa', False, 'error', f'Ошибка проверки Robokassa: {exc}', started, secrets_list)


def _check_prodamus(config: Mapping[str, str], secrets_list: list[str]) -> ServiceCheckResult:
    started = time.monotonic()
    if not _is_truthy(config.get('PRODAMUS_ENABLED'), False):
        return _make_check_result(
            'prodamus',
            True,
            'skipped',
            'Prodamus отключён (PRODAMUS_ENABLED=false).',
            started,
            secrets_list,
        )
    shop_url = str(config.get('PRODAMUS_SHOP_URL') or '').strip()
    secret_key = str(config.get('PRODAMUS_SECRET_KEY') or '').strip()
    if not shop_url.startswith('https://') or not secret_key:
        return _make_check_result(
            'prodamus',
            False,
            'error',
            'Для Prodamus нужны HTTPS PRODAMUS_SHOP_URL и PRODAMUS_SECRET_KEY.',
            started,
            secrets_list,
        )
    try:
        provider = ProdamusProvider(
            shop_url=shop_url,
            secret_key=secret_key,
            enabled=True,
            sys_code=str(config.get('PRODAMUS_SYS_CODE') or ''),
        )
        sample = {'order_id': '1', 'sum': '100.00'}
        sig = provider.compute_signature(sample)
        if not provider.verify_webhook(payload=sample, headers={'Sign': sig}):
            raise ValueError('Самопроверка HMAC-SHA256 не сошлась.')
        return _make_check_result(
            'prodamus',
            True,
            'ok',
            'Конфигурация Prodamus и HMAC-SHA256 самопроверка пройдены.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('prodamus', False, 'error', f'Ошибка проверки Prodamus: {exc}', started, secrets_list)


def _check_cdek(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    cid = str(config.get('CDEK_CLIENT_ID') or '').strip()
    csec = str(config.get('CDEK_CLIENT_SECRET') or '').strip()
    if not cid or not csec or _is_placeholder(cid) or _is_placeholder(csec):
        return _make_check_result('cdek', False, 'skipped', 'Ключи СДЭК не заданы.', started, secrets_list)
    is_test = _is_truthy(config.get('CDEK_TEST'), True)
    base_url = 'https://api.edu.cdek.ru/v2/oauth/token' if is_test else 'https://api.cdek.ru/v2/oauth/token'
    try:
        resp = requests.post(
            base_url,
            data={'grant_type': 'client_credentials', 'client_id': cid, 'client_secret': csec},
            timeout=timeout,
        )
        data = resp.json() if resp.content else {}
        if resp.ok and data.get('access_token'):
            mode = 'sandbox' if is_test else 'production'
            return _make_check_result(
                'cdek',
                True,
                'ok',
                f'СДЭК OAuth токен получен (режим: {mode}).',
                started,
                secrets_list,
                {'mode': mode},
            )
        return _make_check_result(
            'cdek',
            False,
            'error',
            f'СДЭК OAuth вернул HTTP {resp.status_code}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('cdek', False, 'error', f'Ошибка связи со СДЭК API: {exc}', started, secrets_list)


def _check_russian_post(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    token = str(config.get('RUSSIAN_POST_ACCESS_TOKEN') or '').strip()
    user_key = str(config.get('RUSSIAN_POST_USER_KEY') or '').strip()
    from_index = str(config.get('RUSSIAN_POST_FROM_INDEX') or '').strip()
    try:
        if token and user_key:
            resp = requests.get(
                'https://otpravka-api.pochta.ru/1.0/settings/account',
                headers={
                    'Authorization': f'AccessToken {token}',
                    'X-User-Authorization': f'Basic {user_key}',
                },
                timeout=timeout,
            )
            if resp.ok:
                return _make_check_result(
                    'russian_post',
                    True,
                    'ok',
                    'Почта России Отправка API доступна (договор НПД).',
                    started,
                    secrets_list,
                )
            return _make_check_result(
                'russian_post',
                False,
                'error',
                f'Почта России Отправка API вернула HTTP {resp.status_code}.',
                started,
                secrets_list,
            )
        if not (len(from_index) == 6 and from_index.isdigit()):
            return _make_check_result(
                'russian_post',
                False,
                'error',
                'Для публичного расчёта укажите 6-значный RUSSIAN_POST_FROM_INDEX.',
                started,
                secrets_list,
            )
        resp = requests.get(
            'https://tariff.pochta.ru/v2/calculate/tariff',
            params={'json': '1', 'object': '23030', 'from': from_index, 'to': '101000', 'weight': '500'},
            timeout=timeout,
        )
        if resp.ok:
            return _make_check_result(
                'russian_post',
                True,
                'warning',
                'Токены Отправка API не заданы — работает публичный калькулятор tariff.pochta.ru.',
                started,
                secrets_list,
            )
        return _make_check_result(
            'russian_post',
            False,
            'error',
            f'Публичный калькулятор Почты России вернул HTTP {resp.status_code}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result(
            'russian_post',
            False,
            'error',
            f'Ошибка связи с Почтой России: {exc}',
            started,
            secrets_list,
        )


def _check_ozon_delivery(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    cid = str(config.get('OZON_DELIVERY_CLIENT_ID') or '').strip()
    csec = str(config.get('OZON_DELIVERY_CLIENT_SECRET') or '').strip()
    if not cid or not csec:
        return _make_check_result(
            'ozon_delivery',
            True,
            'skipped',
            'Ozon Delivery OAuth-ключи не заданы.',
            started,
            secrets_list,
        )
    try:
        resp = requests.post(
            'https://xapi.ozon.ru/oauth/token',
            json={
                'grant_type': 'client_credentials',
                'client_id': cid,
                'client_secret': csec,
                'scope': 'delivery:api',
            },
            timeout=timeout,
        )
        data = resp.json() if resp.content else {}
        if resp.ok and data.get('access_token'):
            return _make_check_result(
                'ozon_delivery',
                True,
                'ok',
                'Ozon Delivery OAuth токен получен.',
                started,
                secrets_list,
            )
        return _make_check_result(
            'ozon_delivery',
            False,
            'error',
            f'Ozon Delivery OAuth вернул HTTP {resp.status_code}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result(
            'ozon_delivery',
            False,
            'error',
            f'Ошибка связи с Ozon Delivery API: {exc}',
            started,
            secrets_list,
        )


def _check_tbank(config: Mapping[str, str], secrets_list: list[str]) -> ServiceCheckResult:
    started = time.monotonic()
    terminal_key = str(config.get('TBANK_TERMINAL_KEY') or '').strip()
    password = str(config.get('TBANK_PASSWORD') or '').strip()
    if not terminal_key or not password:
        return _make_check_result(
            'tbank',
            True,
            'skipped',
            'TBANK_TERMINAL_KEY или TBANK_PASSWORD не заданы (режим ИП/ООО).',
            started,
            secrets_list,
        )
    try:
        provider = TBankKassaProvider(
            terminal_key=terminal_key,
            password=password,
            is_test=_is_truthy(config.get('TBANK_IS_TEST'), True),
            multicalc_enabled=_is_truthy(config.get('TBANK_MULTICALC_ENABLED'), False),
            taxation=str(config.get('TBANK_TAXATION') or ''),
        )
        sample = {'TerminalKey': terminal_key, 'Amount': 10000, 'OrderId': '1', 'Success': True}
        tok = provider.compute_token(sample)
        if not provider.verify_webhook(payload={**sample, 'Token': tok}):
            raise ValueError('Самопроверка SHA-256 Token не сошлась.')
        mode = 'test' if provider.is_test else 'live'
        return _make_check_result(
            'tbank',
            True,
            'ok',
            f'Конфигурация Т-Кассы и SHA-256 Token самопроверка пройдены (режим={mode}, multicalc={provider.multicalc_enabled}).',
            started,
            secrets_list,
            {'mode': mode, 'multicalc': provider.multicalc_enabled},
        )
    except Exception as exc:
        return _make_check_result('tbank', False, 'error', f'Ошибка проверки Т-Кассы: {exc}', started, secrets_list)


def _check_yandex_delivery(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    token = str(config.get('YANDEX_DELIVERY_TOKEN') or '').strip()
    if not token:
        return _make_check_result(
            'yandex_delivery',
            True,
            'skipped',
            'YANDEX_DELIVERY_TOKEN не задан (замена Boxberry для ИП/ООО).',
            started,
            secrets_list,
        )
    is_test = _is_truthy(config.get('YANDEX_DELIVERY_TEST'), True)
    base = YANDEX_DELIVERY_TEST_BASE_URL if is_test else YANDEX_DELIVERY_PROD_BASE_URL
    try:
        resp = requests.post(
            f'{base.rstrip("/")}/pickup-points/list',
            headers={'Authorization': f'Bearer {token}'},
            json={'type': 'pickup_point', 'payment_methods': ['already_paid'], 'location': 'Москва'},
            timeout=timeout,
        )
        if resp.ok:
            mode = 'sandbox' if is_test else 'production'
            return _make_check_result(
                'yandex_delivery',
                True,
                'ok',
                f'Яндекс Доставка B2B API отвечает (режим: {mode}).',
                started,
                secrets_list,
                {'mode': mode},
            )
        return _make_check_result(
            'yandex_delivery',
            False,
            'error',
            f'Яндекс Доставка API вернула HTTP {resp.status_code}.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result(
            'yandex_delivery',
            False,
            'error',
            f'Ошибка связи с Яндекс Доставкой API: {exc}',
            started,
            secrets_list,
        )


def _check_email(config: Mapping[str, str], secrets_list: list[str], timeout: int) -> ServiceCheckResult:
    started = time.monotonic()
    provider = str(config.get('EMAIL_PROVIDER') or 'console').strip().lower()
    if provider != 'django':
        return _make_check_result(
            'email',
            True,
            'ok',
            'Email работает в режиме console (вывод в лог без отправки писем).',
            started,
            secrets_list,
        )
    host = str(config.get('EMAIL_HOST') or '').strip()
    if not host:
        return _make_check_result('email', False, 'error', 'Не указан EMAIL_HOST для SMTP.', started, secrets_list)
    try:
        port = int(str(config.get('EMAIL_PORT') or '587').strip())
    except ValueError:
        return _make_check_result('email', False, 'error', 'EMAIL_PORT должен быть числом.', started, secrets_list)
    use_ssl = _is_truthy(config.get('EMAIL_USE_SSL'), False)
    use_tls = _is_truthy(config.get('EMAIL_USE_TLS'), True)
    user = str(config.get('EMAIL_HOST_USER') or '').strip()
    password = str(config.get('EMAIL_HOST_PASSWORD') or '').strip()
    try:
        smtp_cls = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_cls(host, port, timeout=timeout) as client:
            if not use_ssl and use_tls:
                client.starttls()
            if user and password:
                client.login(user, password)
        return _make_check_result(
            'email',
            True,
            'ok',
            f'SMTP-подключение к {host}:{port} успешно проверено.',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result('email', False, 'error', f'Ошибка SMTP ({host}:{port}): {exc}', started, secrets_list)


def run_service_check(
    check_key: str,
    config: Mapping[str, str],
    *,
    timeout_seconds: int = 6,
) -> ServiceCheckResult:
    """Run a single integration health check with strict timeout and redacted diagnostics."""
    secrets_list = _collect_secret_values(config)
    timeout = max(1, min(int(timeout_seconds), 20))
    if check_key == 'django_deploy':
        return _check_django_deploy(config, secrets_list)
    if check_key == 'database':
        return _check_database(config, secrets_list)
    if check_key == 'telegram':
        return _check_telegram(config, secrets_list, timeout)
    if check_key == 'max':
        return _check_max(config, secrets_list, timeout)
    if check_key == 'yookassa':
        return _check_yookassa(config, secrets_list, timeout)
    if check_key == 'robokassa':
        return _check_robokassa(config, secrets_list)
    if check_key == 'prodamus':
        return _check_prodamus(config, secrets_list)
    if check_key == 'tbank':
        return _check_tbank(config, secrets_list)
    if check_key == 'cdek':
        return _check_cdek(config, secrets_list, timeout)
    if check_key == 'russian_post':
        return _check_russian_post(config, secrets_list, timeout)
    if check_key == 'ozon_delivery':
        return _check_ozon_delivery(config, secrets_list, timeout)
    if check_key == 'yandex_delivery':
        return _check_yandex_delivery(config, secrets_list, timeout)
    if check_key == 'email':
        return _check_email(config, secrets_list, timeout)
    raise ServiceToolsError(f'Неизвестная проверка сервиса: {check_key}')


def run_all_service_checks(
    config: Mapping[str, str],
    *,
    timeout_seconds: int = 6,
) -> dict[str, ServiceCheckResult]:
    """Run all configured integration checks and return results keyed by check name."""
    results: dict[str, ServiceCheckResult] = {}
    for key in CHECK_LABELS:
        results[key] = run_service_check(key, config, timeout_seconds=timeout_seconds)
    return results


def register_telegram_webhook(
    config: Mapping[str, str],
    *,
    timeout_seconds: int = 8,
) -> ServiceCheckResult:
    """Register `/marketplace/api/webhooks/telegram/` on Telegram Bot API (HTTPS only)."""
    started = time.monotonic()
    secrets_list = _collect_secret_values(config)
    token = str(config.get('TELEGRAM_BOT_TOKEN') or '').strip()
    webapp_url = str(config.get('WEBAPP_URL') or '').strip()
    if not token or _is_placeholder(token):
        return _make_check_result('telegram', False, 'error', 'TELEGRAM_BOT_TOKEN не задан.', started, secrets_list)
    if not webapp_url.startswith('https://') or _is_placeholder(webapp_url):
        return _make_check_result(
            'telegram',
            False,
            'error',
            'Для регистрации webhook нужен публичный HTTPS WEBAPP_URL.',
            started,
            secrets_list,
        )
    urls = build_webhook_urls(webapp_url)
    target_url = next((u['url'] for u in urls if u['service'] == 'Telegram Bot Webhook'), '')
    payload: dict[str, Any] = {'url': target_url}
    wh_secret = str(config.get('TELEGRAM_WEBHOOK_SECRET') or '').strip()
    if wh_secret:
        payload['secret_token'] = wh_secret
    proxy = str(config.get('TELEGRAM_PROXY') or '').strip()
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        resp = requests.post(
            f'https://api.telegram.org/bot{token}/setWebhook',
            json=payload,
            timeout=timeout_seconds,
            proxies=proxies,
        )
        data = resp.json() if resp.content else {}
        if resp.ok and data.get('ok'):
            return _make_check_result(
                'telegram',
                True,
                'ok',
                f'Telegram webhook зарегистрирован: {target_url}',
                started,
                secrets_list,
            )
        return _make_check_result(
            'telegram',
            False,
            'error',
            f'Не удалось зарегистрировать webhook: HTTP {resp.status_code} {data.get("description") or ""}',
            started,
            secrets_list,
        )
    except Exception as exc:
        return _make_check_result(
            'telegram',
            False,
            'error',
            f'Ошибка регистрации Telegram webhook: {exc}',
            started,
            secrets_list,
        )


def run_django_deploy_steps(
    *,
    run_migrate: bool = True,
    run_collectstatic: bool = False,
) -> ServiceActionResult:
    """Execute safe Django deployment management commands (`migrate`, `collectstatic`)."""
    import io

    buf = io.StringIO()
    done: list[str] = []
    try:
        if run_migrate:
            call_command('migrate', interactive=False, stdout=buf, stderr=buf)
            done.append('migrate')
        if run_collectstatic:
            call_command('collectstatic', interactive=False, stdout=buf, stderr=buf)
            done.append('collectstatic')
        return ServiceActionResult(
            ok=True,
            status='ok',
            message=f'Команды выполнены успешно: {", ".join(done) or "ничего не выбрано"}.',
            output=buf.getvalue().strip()[-4000:],
        )
    except Exception as exc:
        return ServiceActionResult(
            ok=False,
            status='error',
            message=f'Ошибка выполнения команд деплоя: {exc}',
            output=buf.getvalue().strip()[-4000:],
        )


def _default_restart_commands() -> list[str]:
    return [
        'docker compose -f deploy/docker-compose.yml restart web bot',
        'sudo systemctl restart artmarket-web artmarket-bot',
        'touch src/artmarket/frontend/django_project/lizart/wsgi.py',
    ]


def restart_service(
    *,
    restart_callback: Optional[Callable[[], Any]] = None,
) -> ServiceActionResult:
    """Trigger a safe service restart via callback, WSGI reload file, or allowlisted env command."""
    if restart_callback is not None:
        try:
            res = restart_callback()
            return ServiceActionResult(
                ok=True,
                status='ok',
                message='Перезапуск сервиса инициирован через обработчик проекта.',
                output=str(res) if res is not None else '',
            )
        except Exception as exc:
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Ошибка перезапуска сервиса: {exc}',
                commands=_default_restart_commands(),
            )

    reload_file = os.getenv('MARKETBASE_WSGI_RELOAD_FILE', '').strip()
    if reload_file:
        target = Path(reload_file).expanduser().resolve()
        if not target.is_file():
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Файл перезагрузки WSGI не найден: {target.name}',
                commands=_default_restart_commands(),
            )
        try:
            os.utime(target, None)
            return ServiceActionResult(
                ok=True,
                status='ok',
                message=f'Обновлено время файла перезагрузки WSGI ({target.name}) — воркеры перезагрузятся.',
            )
        except OSError as exc:
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Не удалось обновить файл перезагрузки WSGI: {exc}',
                commands=_default_restart_commands(),
            )

    raw_cmd = os.getenv('MARKETBASE_SERVICE_RESTART_CMD', '').strip()
    if raw_cmd:
        try:
            argv = shlex.split(raw_cmd)
        except ValueError as exc:
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Некорректный формат MARKETBASE_SERVICE_RESTART_CMD: {exc}',
                commands=_default_restart_commands(),
            )
        if not argv:
            return ServiceActionResult(
                ok=False,
                status='error',
                message='MARKETBASE_SERVICE_RESTART_CMD пуст.',
                commands=_default_restart_commands(),
            )
        exe_name = Path(argv[0]).name.lower()
        if exe_name.endswith('.exe'):
            exe_name = exe_name[:-4]
        if exe_name not in ALLOWED_RESTART_EXECUTABLES:
            return ServiceActionResult(
                ok=False,
                status='error',
                message=(
                    f'Команда {exe_name!r} не входит в белый список перезапуска '
                    f'({", ".join(sorted(ALLOWED_RESTART_EXECUTABLES))}).'
                ),
                commands=_default_restart_commands(),
            )
        try:
            completed = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            output = ((completed.stdout or '') + '\n' + (completed.stderr or '')).strip()[-4000:]
            if completed.returncode == 0:
                return ServiceActionResult(
                    ok=True,
                    status='ok',
                    message=f'Команда перезапуска завершилась успешно ({exe_name}).',
                    output=output,
                )
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Команда перезапуска завершилась с кодом {completed.returncode}.',
                output=output,
                commands=_default_restart_commands(),
            )
        except Exception as exc:
            return ServiceActionResult(
                ok=False,
                status='error',
                message=f'Не удалось выполнить команду перезапуска: {exc}',
                commands=_default_restart_commands(),
            )

    return ServiceActionResult(
        ok=True,
        status='warning',
        message=(
            'Автоматический перезапуск не настроен (задайте MARKETBASE_SERVICE_RESTART_CMD '
            'или MARKETBASE_WSGI_RELOAD_FILE в окружении сервера). '
            'Ниже приведены готовые команды.'
        ),
        commands=_default_restart_commands(),
    )
