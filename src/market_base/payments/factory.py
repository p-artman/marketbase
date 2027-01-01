"""Factory for PaymentProvider instances supporting per-seller shop caching and env fallback."""

from __future__ import annotations

import os
import threading
from functools import lru_cache
from typing import Any, Callable, Optional

from market_base.payments.protocol import PaymentProvider

_override: Optional[PaymentProvider] = None
_seller_overrides: dict[str, PaymentProvider] = {}
_seller_cache: dict[str, PaymentProvider] = {}
_cache_lock = threading.RLock()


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
    if ref and ref.startswith('env://'):
        val = os.getenv(ref[len('env://'):].strip(), '').strip()
        if val:
            return val
    if ref and secret_resolver is not None:
        val = (secret_resolver(ref) or '').strip()
        if val:
            return val

    raise ValueError(f'Seller {seller!r} does not define YooKassa secret credentials reference.')


def set_payment_provider(
    provider: Optional[PaymentProvider],
    *,
    seller: Optional[Any] = None,
    shop_id: Optional[str] = None,
) -> None:
    """Override the global provider or a specific seller/shop_id provider (tests). Pass None to clear."""
    global _override
    with _cache_lock:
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
        _seller_cache.clear()
        _build_payment_provider.cache_clear()


def clear_payment_provider_cache() -> None:
    """Clear all cached per-seller and default PaymentProvider instances."""
    with _cache_lock:
        _seller_cache.clear()
        _build_payment_provider.cache_clear()


def get_payment_provider(
    seller: Optional[Any] = None,
    *,
    default_return_url: Optional[str] = None,
    secret_resolver: Optional[Callable[[str], str]] = None,
) -> PaymentProvider:
    """Return a PaymentProvider cached by ``shop_id`` (or legacy global provider when ``seller=None``).

    Backwards compatibility:
    Calling ``get_payment_provider()`` with no arguments preserves existing behavior using
    ``PAYMENT_PROVIDER`` and ``YOOMONEY_SHOP_ID`` / ``YOOMONEY_SECRET_KEY`` env vars.
    """
    if seller is None:
        if _override is not None:
            return _override
        return _build_payment_provider()

    shop_id = _extract_shop_id(seller)
    with _cache_lock:
        if shop_id and shop_id in _seller_overrides:
            return _seller_overrides[shop_id]
        if _override is not None:
            return _override
        if shop_id and shop_id in _seller_cache:
            return _seller_cache[shop_id]

        name = os.getenv('PAYMENT_PROVIDER', 'yookassa').lower()
        if name == 'fake':
            from market_base.payments.fake import FakePaymentProvider

            provider: PaymentProvider = FakePaymentProvider(shop_id=shop_id or 'fake-shop')
        elif name in ('yookassa', 'yoomoney'):
            if not shop_id:
                raise ValueError(f'Seller {seller!r} has no yookassa_shop_id configured.')
            secret_key = _extract_secret_key(seller, secret_resolver=secret_resolver)
            from market_base.payments.yookassa import YooKassaProvider

            provider = YooKassaProvider(
                shop_id=shop_id,
                secret_key=secret_key,
                default_return_url=default_return_url,
            )
        else:
            raise ValueError(f'Unknown PAYMENT_PROVIDER: {name}')

        if shop_id:
            _seller_cache[shop_id] = provider
        return provider


@lru_cache(maxsize=1)
def _build_payment_provider() -> PaymentProvider:
    name = os.getenv('PAYMENT_PROVIDER', 'yookassa').lower()
    if name in ('yookassa', 'yoomoney'):
        from market_base.payments.yookassa import YooKassaProvider

        return YooKassaProvider()
    if name == 'fake':
        from market_base.payments.fake import FakePaymentProvider

        return FakePaymentProvider()
    raise ValueError(f'Unknown PAYMENT_PROVIDER: {name}')
