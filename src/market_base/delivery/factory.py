"""Dynamic registry and factory for DeliveryProvider instances."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from typing import Any

from market_base.delivery.protocol import DeliveryProvider

# Boxberry standalone PVZ network closed on 2025-10-01 and was removed in Phase 3;
# Yandex Delivery B2B API supersedes it for IE/LLC contracts.
DEFAULT_ENABLED_DELIVERY_PROVIDERS: tuple[str, ...] = (
    'cdek',
    'russian_post',
    'ozon_delivery',
)

DELIVERY_PROVIDER_LABELS: dict[str, str] = {
    'cdek': 'СДЭК',
    'russian_post': 'Почта России',
    'ozon_delivery': 'Ozon Доставка',
    'yandex_delivery': 'Яндекс Доставка (ИП/ООО)',
    'fivepost': '5Post',
    'fake': 'Fake',
}

DELIVERY_PROVIDER_COUNTRIES: dict[str, tuple[str, ...]] = {
    'cdek': ('RU', 'BY'),
    'russian_post': ('RU', 'BY'),
    'ozon_delivery': ('RU',),
    'yandex_delivery': ('RU',),
    'fivepost': ('RU',),
    'fake': ('RU', 'BY'),
}

_ALIASES: dict[str, str] = {
    '5post': 'fivepost',
    'pochta': 'russian_post',
    'russian-post': 'russian_post',
    'ozon': 'ozon_delivery',
    'ozon-delivery': 'ozon_delivery',
    'yandex': 'yandex_delivery',
    'yandex-delivery': 'yandex_delivery',
    'ya_delivery': 'yandex_delivery',
}

_DEPRECATED_PROVIDERS: frozenset[str] = frozenset()

_override: DeliveryProvider | None = None
_provider_cache: dict[str, DeliveryProvider] = {}
_registry_lock = threading.RLock()


def _build_cdek(**config: Any) -> DeliveryProvider:
    from market_base.delivery.cdek import CdekProvider

    return CdekProvider(**config)


def _build_russian_post(**config: Any) -> DeliveryProvider:
    from market_base.delivery.russian_post import RussianPostProvider

    return RussianPostProvider(**config)


def _build_ozon_delivery(**config: Any) -> DeliveryProvider:
    from market_base.delivery.ozon_delivery import OzonDeliveryProvider

    return OzonDeliveryProvider(**config)


def _build_yandex_delivery(**config: Any) -> DeliveryProvider:
    from market_base.delivery.yandex_delivery import YandexDeliveryProvider

    return YandexDeliveryProvider(**config)


def _build_fivepost(**config: Any) -> DeliveryProvider:
    from market_base.delivery.fivepost import FivePostProvider

    return FivePostProvider(**config)


def _build_fake(**config: Any) -> DeliveryProvider:
    from market_base.delivery.fake import FakeDeliveryProvider

    del config
    return FakeDeliveryProvider()


_DELIVERY_REGISTRY: dict[str, Callable[..., DeliveryProvider]] = {
    'cdek': _build_cdek,
    'russian_post': _build_russian_post,
    'ozon_delivery': _build_ozon_delivery,
    'yandex_delivery': _build_yandex_delivery,
    'fivepost': _build_fivepost,
    'fake': _build_fake,
}


def _normalize_name(name: str) -> str:
    clean = (name or '').strip().lower()
    return _ALIASES.get(clean, clean)


def register_delivery_provider(
    name: str,
    builder: Callable[..., DeliveryProvider],
    *,
    label: str | None = None,
    supported_countries: tuple[str, ...] = ('RU',),
    deprecated: bool = False,
) -> None:
    """Register or replace a DeliveryProvider builder in the runtime registry."""
    canonical = _normalize_name(name)
    if not canonical:
        raise ValueError('Delivery provider name must not be empty.')
    with _registry_lock:
        _DELIVERY_REGISTRY[canonical] = builder
        DELIVERY_PROVIDER_LABELS[canonical] = label or canonical
        DELIVERY_PROVIDER_COUNTRIES[canonical] = supported_countries
        _provider_cache.pop(canonical, None)
    if deprecated:
        # Deprecated flag tracked via module constant rebuild for callers
        globals()['_DEPRECATED_PROVIDERS'] = _DEPRECATED_PROVIDERS | {canonical}


def unregister_delivery_provider(name: str) -> None:
    """Remove a custom DeliveryProvider from the runtime registry."""
    canonical = _normalize_name(name)
    with _registry_lock:
        _DELIVERY_REGISTRY.pop(canonical, None)
        _provider_cache.pop(canonical, None)


def set_delivery_provider(provider: DeliveryProvider | None) -> None:
    """Set or clear the global DeliveryProvider override (used in tests)."""
    global _override
    with _registry_lock:
        _override = provider
        _provider_cache.clear()


def get_delivery_provider_override() -> DeliveryProvider | None:
    """Return active global test override if installed, else ``None``."""
    return _override


def get_delivery_provider(
    name: str | None = None,
    *,
    config: Mapping[str, Any] | None = None,
) -> DeliveryProvider:
    """Return a DeliveryProvider by canonical name, alias, override, or env setting."""
    if name:
        canonical = _normalize_name(name)
        if config is not None:
            return _construct_delivery_provider(canonical, config=config)
        with _registry_lock:
            cached = _provider_cache.get(canonical)
            if cached is not None:
                return cached
            provider = _construct_delivery_provider(canonical)
            _provider_cache[canonical] = provider
            return provider
    if _override is not None:
        return _override
    env_name = _normalize_name(os.getenv('DELIVERY_PROVIDER', 'cdek'))
    with _registry_lock:
        cached = _provider_cache.get(env_name)
        if cached is not None:
            return cached
        provider = _construct_delivery_provider(env_name)
        _provider_cache[env_name] = provider
        return provider


def _construct_delivery_provider(
    canonical: str,
    *,
    config: Mapping[str, Any] | None = None,
) -> DeliveryProvider:
    builder = _DELIVERY_REGISTRY.get(canonical)
    if builder is None:
        raise ValueError(f'Unknown DELIVERY_PROVIDER: {canonical}')
    if config:
        return builder(**dict(config))
    return builder()


def get_available_providers(*, include_deprecated: bool = False) -> list[str]:
    """Return identifiers of registered non-fake delivery providers."""
    out: list[str] = []
    for name in _DELIVERY_REGISTRY:
        if name == 'fake':
            continue
        if not include_deprecated and name in _DEPRECATED_PROVIDERS:
            continue
        out.append(name)
    return out


def _read_configured_enabled_providers(env_value: str | None) -> tuple[list[str], bool]:
    explicit = env_value is not None
    raw: Any = env_value
    if raw is None:
        try:
            from django.conf import settings

            if settings.configured and hasattr(settings, 'ENABLED_DELIVERY_PROVIDERS'):
                raw = getattr(settings, 'ENABLED_DELIVERY_PROVIDERS')
                explicit = raw is not None
        except Exception:
            pass
    if raw is None:
        env_raw = os.getenv('ENABLED_DELIVERY_PROVIDERS')
        if env_raw is not None:
            raw = env_raw
            explicit = True
    if raw is None:
        return list(DEFAULT_ENABLED_DELIVERY_PROVIDERS), False
    if isinstance(raw, str):
        items = [_normalize_name(p) for p in raw.split(',') if p.strip()]
    else:
        items = [_normalize_name(str(p)) for p in raw if str(p).strip()]
    deduped = list(dict.fromkeys(items))
    return (deduped or list(DEFAULT_ENABLED_DELIVERY_PROVIDERS)), explicit


def get_enabled_delivery_providers(
    *,
    country_code: str | None = None,
    env_value: str | None = None,
    include_deprecated: bool = False,
) -> list[str]:
    """Return enabled delivery providers from config/env filtered by country and deprecation."""
    configured, explicit = _read_configured_enabled_providers(env_value)
    cc = (country_code or '').strip().upper() or None
    result: list[str] = []
    for name in configured:
        if name not in _DELIVERY_REGISTRY:
            continue
        if not include_deprecated and not explicit and name in _DEPRECATED_PROVIDERS:
            continue
        if cc is not None:
            countries = DELIVERY_PROVIDER_COUNTRIES.get(name, ('RU',))
            if cc not in countries:
                continue
        result.append(name)
    return result
