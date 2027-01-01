"""Factory for MessengerPlatform instances selected by name or env."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

from market_base.messengers.protocol import MessengerPlatform

_override: Optional[MessengerPlatform] = None
_named_overrides: dict[str, MessengerPlatform] = {}


def set_messenger_platform(
    platform: Optional[MessengerPlatform],
    *,
    name: Optional[str] = None,
) -> None:
    """Override the default messenger platform or a specific platform by name (tests)."""
    global _override
    if name:
        key = name.strip().lower()
        if platform is None:
            _named_overrides.pop(key, None)
        else:
            _named_overrides[key] = platform
        _build_messenger_platform.cache_clear()
        return

    _override = platform
    if platform is None:
        _named_overrides.clear()
    _build_messenger_platform.cache_clear()


def get_messenger_platform(name: Optional[str] = None) -> MessengerPlatform:
    """Return messenger platform by explicit name, test override, or MESSENGER_PLATFORM env."""
    if name:
        key = name.strip().lower()
        if key in _named_overrides:
            return _named_overrides[key]
        return _build_messenger_platform(key)
    if _override is not None:
        return _override
    env_name = os.getenv('MESSENGER_PLATFORM', 'telegram').strip().lower()
    if env_name in _named_overrides:
        return _named_overrides[env_name]
    return _build_messenger_platform(env_name)


@lru_cache(maxsize=8)
def _build_messenger_platform(name: str) -> MessengerPlatform:
    if name == 'telegram':
        from market_base.messengers.telegram import TelegramPlatform

        return TelegramPlatform()
    if name == 'max':
        from market_base.messengers.max_platform import MaxPlatform

        return MaxPlatform()
    raise ValueError(f'Unknown MESSENGER_PLATFORM: {name}')
