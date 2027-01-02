"""Registry and factory for PaymentProvider instances supporting simultaneous gateways and per-seller isolation."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from typing import Any, Optional

from market_base.payments.protocol import PaymentProvider

PAYMENT_PROVIDER_LABELS: dict[str, str] = {
    'yookassa': 'ЮKassa (карта / СБП / БЕЛКАРТ-МИР)',
    'robokassa': 'Robokassa (карта / СБП / Робочеки НПД)',
    'prodamus': 'Prodamus (зарубежные карты Visa/MC)',
    'tbank': 'Т-Касса (ИП/ООО: карты / СБП / Мультирасчёты)',
    'fake': 'Тестовый шлюз',
}

_ALIASES: dict[str, str] = {
    'yoomoney': 'yookassa',
    'tinkoff': 'tbank',
}


def _build_yookassa(**config: Any) -> PaymentProvider:
    from market_base.payments.yookassa import YooKassaProvider

    return YooKassaProvider(**config)


def _build_robokassa(**config: Any) -> PaymentProvider:
    from market_base.payments.robokassa import RobokassaProvider

    return RobokassaProvider(**config)


def _build_prodamus(**config: Any) -> PaymentProvider:
    from market_base.payments.prodamus import ProdamusProvider

    return ProdamusProvider(**config)


def _build_tbank(**config: Any) -> PaymentProvider:
    from market_base.payments.tbank import TBankKassaProvider

    return TBankKassaProvider(**config)


def _build_fake(**config: Any) -> PaymentProvider:
    from market_base.payments.fake import FakePaymentProvider

    return FakePaymentProvider(**config)


_PAYMENT_REGISTRY: dict[str, Callable[..., PaymentProvider]] = {
    'yookassa': _build_yookassa,
    'robokassa': _build_robokassa,
    'prodamus': _build_prodamus,
    'tbank': _build_tbank,
    'fake': _build_fake,
}

_override: Optional[PaymentProvider] = None
_provider_overrides: dict[str, PaymentProvider] = {}
_provider_cache: dict[str, PaymentProvider] = {}
_seller_overrides: dict[str, PaymentProvider] = {}
_seller_cache: dict[str, PaymentProvider] = {}
_cache_lock = threading.RLock()


def _normalize_name(name: str) -> str:
    clean = (name or '').strip().lower()
    return _ALIASES.get(clean, clean)


def register_payment_provider(
    name: str,
    builder: Callable[..., PaymentProvider],
    *,
    label: Optional[str] = None,
) -> None:
    """Register or replace a PaymentProvider builder in the runtime registry."""
    canonical = _normalize_name(name)
    if not canonical:
        raise ValueError('Payment provider name must not be empty.')
    with _cache_lock:
        _PAYMENT_REGISTRY[canonical] = builder
        PAYMENT_PROVIDER_LABELS[canonical] = label or canonical
        _provider_cache.pop(canonical, None)


def _extract_shop_id(seller: Any) -> str:
    return str(
        getattr(seller, 'yookassa_shop_id', '')
        or getattr(seller, 'shop_id', '')
        or ''
    ).strip()


def _extract_secret_key(
    seller: Any,
    secret_resolver: Optional[Callable[[str], str]] = None,
) -> str:
    if hasattr(seller, 'get_yookassa_secret_key'):
        return seller.get_yookassa_secret_key(secret_resolver=secret_resolver)

    env_var = str(getattr(seller, 'yookassa_secret_env_var', '') or '').strip()
    if env_var:
        val = os.getenv(env_var, '').strip()
        if val:
            return val
        raise ValueError(f'Environment variable {env_var!r} for seller secret key is empty.')

    ref = str(getattr(seller, 'yookassa_secret_ref', '') or '').strip()
    if ref:
        from market_base.core.secrets import resolve_secret_ref

        if ref.startswith(('env://', 'fernet://')):
            return resolve_secret_ref(ref, secret_resolver=secret_resolver)
        if secret_resolver is not None:
            val = (secret_resolver(ref) or '').strip()
            if val:
                return val

    raise ValueError(f'Seller {seller!r} does not define YooKassa secret credentials reference.')


def get_default_payment_provider_name() -> str:
    """Return configured default payment provider name from Django settings or env."""
    try:
        from django.conf import settings

        if settings.configured:
            val = getattr(settings, 'DEFAULT_PAYMENT_PROVIDER', None)
            if val:
                return _normalize_name(str(val))
    except Exception:
        pass
    raw = os.getenv('DEFAULT_PAYMENT_PROVIDER') or os.getenv('PAYMENT_PROVIDER', 'yookassa')
    return _normalize_name(raw)


def get_enabled_payment_providers(env_value: Optional[str] = None) -> list[str]:
    """Return ordered list of active payment provider identifiers."""
    raw: Any = env_value
    if raw is None:
        try:
            from django.conf import settings

            if settings.configured and hasattr(settings, 'ENABLED_PAYMENT_PROVIDERS'):
                configured = getattr(settings, 'ENABLED_PAYMENT_PROVIDERS')
                if configured:
                    raw = configured
        except Exception:
            pass
    if raw is None:
        env_raw = os.getenv('ENABLED_PAYMENT_PROVIDERS', '').strip()
        if env_raw:
            raw = env_raw

    if raw is None:
        default_name = get_default_payment_provider_name()
        return [default_name] if default_name in _PAYMENT_REGISTRY else ['yookassa']

    if isinstance(raw, str):
        items = [_normalize_name(p) for p in raw.split(',') if p.strip()]
    else:
        items = [_normalize_name(str(p)) for p in raw if str(p).strip()]
    from market_base.payments.prodamus import is_prodamus_enabled

    prodamus_active = is_prodamus_enabled()
    deduped = [
        p
        for p in dict.fromkeys(items)
        if p in _PAYMENT_REGISTRY and (p != 'prodamus' or prodamus_active)
    ]
    return deduped or [get_default_payment_provider_name()]


def set_payment_provider(
    provider: Optional[PaymentProvider],
    *,
    name: Optional[str] = None,
    seller: Optional[Any] = None,
    shop_id: Optional[str] = None,
) -> None:
    """Override the global provider, a named provider, or a seller/shop_id provider (tests)."""
    global _override
    with _cache_lock:
        if name:
            canonical = _normalize_name(name)
            if provider is None:
                _provider_overrides.pop(canonical, None)
            else:
                _provider_overrides[canonical] = provider
            _provider_cache.pop(canonical, None)
            return

        target_shop_id = shop_id or (_extract_shop_id(seller) if seller is not None else '')
        if target_shop_id:
            if provider is None:
                _seller_overrides.pop(target_shop_id, None)
            else:
                _seller_overrides[target_shop_id] = provider
            _seller_cache.pop(target_shop_id, None)
            return

        _override = provider
        if provider is None:
            _seller_overrides.clear()
            _provider_overrides.clear()
        _seller_cache.clear()
        _provider_cache.clear()


def clear_payment_provider_cache() -> None:
    """Clear all cached per-seller and named PaymentProvider instances."""
    with _cache_lock:
        _seller_cache.clear()
        _provider_cache.clear()


def get_payment_provider(
    name_or_seller: Optional[Any] = None,
    *,
    name: Optional[str] = None,
    seller: Optional[Any] = None,
    config: Optional[Mapping[str, Any]] = None,
    default_return_url: Optional[str] = None,
    secret_resolver: Optional[Callable[[str], str]] = None,
) -> PaymentProvider:
    """Return a PaymentProvider from the multi-gateway registry.

    Supports:
    - ``get_payment_provider()`` -> active default provider (or global override).
    - ``get_payment_provider('robokassa', config={...})`` -> isolated instance without global state.
    - ``get_payment_provider(seller=seller)`` -> cached per-seller YooKassa shop instance.
    """
    if isinstance(name_or_seller, str):
        resolved_name: Optional[str] = name or name_or_seller
        resolved_seller: Optional[Any] = seller
    else:
        resolved_name = name
        resolved_seller = seller if seller is not None else name_or_seller

    # Explicit config dict always constructs an isolated, uncached provider instance.
    if config is not None:
        canonical = _normalize_name(resolved_name or get_default_payment_provider_name())
        builder = _PAYMENT_REGISTRY.get(canonical)
        if builder is None:
            raise ValueError(f'Unknown PAYMENT_PROVIDER: {canonical}')
        return builder(**dict(config))

    if resolved_seller is not None:
        shop_id = _extract_shop_id(resolved_seller)
        target_hint = _normalize_name(resolved_name) if resolved_name else ''
        with _cache_lock:
            if shop_id and shop_id in _seller_overrides and target_hint in ('', 'yookassa'):
                return _seller_overrides[shop_id]
            if _override is not None and resolved_name is None:
                return _override
            if shop_id and shop_id in _seller_cache and resolved_name is None:
                return _seller_cache[shop_id]

            # Support sellers with isolated SellerPaymentAccount records
            if hasattr(resolved_seller, 'get_payment_account'):
                account = resolved_seller.get_payment_account(target_hint or None)
                if account is not None and hasattr(account, 'build_provider_config'):
                    acct_prov = _normalize_name(getattr(account, 'provider', '') or target_hint or 'yookassa')
                    if acct_prov in _PAYMENT_REGISTRY:
                        acct_cfg = account.build_provider_config(
                            secret_resolver=secret_resolver,
                            default_return_url=default_return_url,
                        )
                        return _PAYMENT_REGISTRY[acct_prov](**acct_cfg)

            target = _normalize_name(resolved_name or os.getenv('PAYMENT_PROVIDER', 'yookassa'))
            if target == 'fake':
                provider = _build_fake(shop_id=shop_id or 'fake-shop')
            elif target == 'yookassa':
                if not shop_id:
                    raise ValueError(f'Seller {resolved_seller!r} has no yookassa_shop_id configured.')
                secret_key = _extract_secret_key(resolved_seller, secret_resolver=secret_resolver)
                provider = _build_yookassa(
                    shop_id=shop_id,
                    secret_key=secret_key,
                    default_return_url=default_return_url,
                )
            elif target in _PAYMENT_REGISTRY:
                if target in _provider_overrides:
                    return _provider_overrides[target]
                provider = _PAYMENT_REGISTRY[target]()
            else:
                raise ValueError(f'Unknown PAYMENT_PROVIDER: {target}')

            if shop_id and resolved_name is None:
                _seller_cache[shop_id] = provider
            return provider

    if resolved_name is not None:
        canonical = _normalize_name(resolved_name)
        with _cache_lock:
            if canonical in _provider_overrides:
                return _provider_overrides[canonical]
            if canonical in _provider_cache:
                return _provider_cache[canonical]
            builder = _PAYMENT_REGISTRY.get(canonical)
            if builder is None:
                raise ValueError(f'Unknown PAYMENT_PROVIDER: {canonical}')
            provider = builder()
            _provider_cache[canonical] = provider
            return provider

    if _override is not None:
        return _override
    default_name = _normalize_name(os.getenv('PAYMENT_PROVIDER', 'yookassa'))
    with _cache_lock:
        if default_name in _provider_overrides:
            return _provider_overrides[default_name]
        if default_name in _provider_cache:
            return _provider_cache[default_name]
        builder = _PAYMENT_REGISTRY.get(default_name)
        if builder is None:
            raise ValueError(f'Unknown PAYMENT_PROVIDER: {default_name}')
        provider = builder()
        _provider_cache[default_name] = provider
        return provider
