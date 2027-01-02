"""Django app integration for market_base with lazy model exports (Django 6 compatible)."""

from __future__ import annotations

from typing import Any

default_app_config = 'market_base.django_app.apps.MarketBaseConfig'

_MODEL_EXPORTS = frozenset(
    {
        'AbstractCategory',
        'AbstractMessengerCart',
        'AbstractNpdIncomeRecord',
        'AbstractOrder',
        'AbstractOrderItem',
        'AbstractOrderPayment',
        'AbstractProduct',
        'AbstractSeller',
        'AbstractSellerSubOrder',
        'AbstractWarehouse',
    }
)

_CART_EXPORTS = frozenset({'BaseCart', 'session_cart_count'})

_THEME_EXPORTS = frozenset(
    {
        'CLASSIC_THEME',
        'DEFAULT_THEME_SLUG',
        'SOUL_EDITORIAL_SLUG',
        'SOUL_EDITORIAL_THEME',
        'ResolvedStorefrontTheme',
        'ThemeDefinition',
        'ThemeRegistry',
        'default_theme_registry',
        'detect_storefront_channel',
        'get_available_themes',
        'resolve_storefront_theme',
        'resolve_theme_template',
        'storefront_theme',
    }
)

__all__ = sorted(_MODEL_EXPORTS | _CART_EXPORTS | _THEME_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _MODEL_EXPORTS:
        from market_base.django_app import models as _models

        return getattr(_models, name)
    if name in _CART_EXPORTS:
        from market_base.django_app import cart as _cart

        return getattr(_cart, name)
    if name in _THEME_EXPORTS:
        from market_base.django_app import themes as _themes

        return getattr(_themes, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
