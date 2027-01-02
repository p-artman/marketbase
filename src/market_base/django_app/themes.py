"""Pluggable storefront theme engine with channel awareness (Web / Telegram / MAX)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.http import HttpRequest

DEFAULT_THEME_SLUG = 'classic'
SOUL_EDITORIAL_SLUG = 'soul_editorial'
THEME_QUERY_PARAM = 'theme'
CHANNEL_QUERY_PARAM = 'channel'
VALID_CHANNELS: frozenset[str] = frozenset({'web', 'telegram', 'max'})
_SLUG_RE = re.compile(r'^[a-z][a-z0-9_-]{0,47}$')


def normalize_theme_slug(raw: str | None) -> str:
    """Normalize a raw theme slug to lowercase stripped text."""
    if raw is None:
        return ''
    return str(raw).strip().lower()


def _is_valid_slug_syntax(slug: str) -> bool:
    return bool(slug and _SLUG_RE.match(slug))


@dataclass(frozen=True)
class ThemeDefinition:
    """Immutable metadata and template/asset specification for a storefront theme."""

    slug: str
    name: str
    name_en: str
    description: str
    description_en: str = ''
    base_template: str = 'base.html'
    template_prefix: str = ''
    css_files: tuple[str, ...] = ()
    js_files: tuple[str, ...] = ()
    body_class: str = ''
    html_data_theme: str = ''
    miniapp_supported: bool = True
    supports_compact_miniapp: bool = True
    accent_swatches: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized = normalize_theme_slug(self.slug)
        if not _is_valid_slug_syntax(normalized):
            raise ValueError(
                f'Invalid theme slug {self.slug!r}: must match {_SLUG_RE.pattern}'
            )
        object.__setattr__(self, 'slug', normalized)
        if not self.body_class:
            object.__setattr__(self, 'body_class', f'theme-{normalized.replace("_", "-")}')
        if not self.html_data_theme:
            object.__setattr__(self, 'html_data_theme', normalized)
        if not self.description_en:
            object.__setattr__(self, 'description_en', self.description)
        object.__setattr__(self, 'template_prefix', self.template_prefix.strip().strip('/'))
        object.__setattr__(self, 'css_files', tuple(self.css_files))
        object.__setattr__(self, 'js_files', tuple(self.js_files))
        object.__setattr__(self, 'accent_swatches', tuple(self.accent_swatches))


@dataclass(frozen=True)
class ResolvedStorefrontTheme:
    """Resolved storefront theme and channel metadata for a single request."""

    theme: ThemeDefinition
    channel: str
    is_miniapp: bool
    is_preview: bool
    preview_slug: str
    configured_web_theme: str
    configured_miniapp_theme: str

    @property
    def preview_query_suffix(self) -> str:
        """Return ``?theme=<slug>`` when live preview is active, otherwise empty string."""
        if not self.is_preview or not self.preview_slug:
            return ''
        return f'?{THEME_QUERY_PARAM}={self.preview_slug}'

    @property
    def preview_query_amp(self) -> str:
        """Return ``&theme=<slug>`` when live preview is active, otherwise empty string."""
        if not self.is_preview or not self.preview_slug:
            return ''
        return f'&{THEME_QUERY_PARAM}={self.preview_slug}'


def _append_query_params(url: str, extra_params: dict[str, str]) -> str:
    parts = urlsplit(url)
    query_items = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in extra_params]
    for key, val in extra_params.items():
        if val != '':
            query_items.append((key, val))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_items), parts.fragment))


class ThemeRegistry:
    """Registry of pluggable storefront themes with safe fallback to ``classic``."""

    def __init__(self, themes: Optional[Iterable[ThemeDefinition]] = None) -> None:
        self._themes: dict[str, ThemeDefinition] = {}
        if themes:
            for theme in themes:
                self.register(theme)

    def register(self, theme: ThemeDefinition, *, replace: bool = False) -> ThemeDefinition:
        """Register a ``ThemeDefinition``; reject duplicate slugs unless ``replace=True``."""
        if not isinstance(theme, ThemeDefinition):
            raise TypeError('theme must be a ThemeDefinition instance')
        if theme.slug in self._themes and not replace:
            raise ValueError(f'Theme {theme.slug!r} is already registered')
        self._themes[theme.slug] = theme
        return theme

    def unregister(self, slug: str) -> None:
        """Unregister a non-default theme slug."""
        normalized = normalize_theme_slug(slug)
        if normalized == DEFAULT_THEME_SLUG:
            raise ValueError(f'Cannot unregister default fallback theme {DEFAULT_THEME_SLUG!r}')
        self._themes.pop(normalized, None)

    def has(self, slug: str | None) -> bool:
        """Return True when the normalized slug is validly formatted and registered."""
        normalized = normalize_theme_slug(slug)
        return _is_valid_slug_syntax(normalized) and normalized in self._themes

    def get(self, slug: str | None, *, fallback: str = DEFAULT_THEME_SLUG) -> ThemeDefinition:
        """Safely retrieve a registered theme, falling back to ``fallback`` or ``classic``."""
        normalized = normalize_theme_slug(slug)
        if _is_valid_slug_syntax(normalized) and normalized in self._themes:
            return self._themes[normalized]
        fb = normalize_theme_slug(fallback)
        if _is_valid_slug_syntax(fb) and fb in self._themes:
            return self._themes[fb]
        if DEFAULT_THEME_SLUG in self._themes:
            return self._themes[DEFAULT_THEME_SLUG]
        if self._themes:
            return next(iter(self._themes.values()))
        raise LookupError('ThemeRegistry has no registered themes')

    def list_themes(self) -> list[ThemeDefinition]:
        """Return registered themes with ``classic`` always first."""
        ordered: list[ThemeDefinition] = []
        if DEFAULT_THEME_SLUG in self._themes:
            ordered.append(self._themes[DEFAULT_THEME_SLUG])
        for slug, theme in self._themes.items():
            if slug != DEFAULT_THEME_SLUG:
                ordered.append(theme)
        return ordered

    def choices(
        self,
        *,
        include_inherit_option: bool = False,
        inherit_label: str = 'Как на сайте (по умолчанию)',
    ) -> tuple[tuple[str, str], ...]:
        """Return ``(slug, label)`` pairs suitable for Django select inputs."""
        items: list[tuple[str, str]] = []
        if include_inherit_option:
            items.append(('', inherit_label))
        for theme in self.list_themes():
            items.append((theme.slug, f'{theme.name} ({theme.slug})'))
        return tuple(items)

    def build_preview_cards(
        self,
        storefront_url: str = '/marketplace/',
        *,
        miniapp_url: str = '',
    ) -> list[dict[str, Any]]:
        """Build admin-friendly theme preview card descriptors with safe preview URLs."""
        base_url = (storefront_url or '/marketplace/').strip() or '/marketplace/'
        if miniapp_url and miniapp_url.strip():
            max_base = miniapp_url.strip()
        else:
            parsed = urlsplit(base_url)
            clean_path = parsed.path.rstrip('/')
            if clean_path.endswith('/marketplace'):
                max_path = f'{clean_path}/max/'
                max_base = urlunsplit((parsed.scheme, parsed.netloc, max_path, '', ''))
            else:
                max_base = _append_query_params(base_url, {CHANNEL_QUERY_PARAM: 'max'})

        cards: list[dict[str, Any]] = []
        for theme in self.list_themes():
            cards.append(
                {
                    'slug': theme.slug,
                    'name': theme.name,
                    'name_en': theme.name_en,
                    'description': theme.description,
                    'description_en': theme.description_en,
                    'swatches': list(theme.accent_swatches),
                    'miniapp_supported': theme.miniapp_supported,
                    'web_preview_url': _append_query_params(base_url, {THEME_QUERY_PARAM: theme.slug}),
                    'miniapp_preview_url': _append_query_params(max_base, {THEME_QUERY_PARAM: theme.slug}),
                    'telegram_preview_url': _append_query_params(
                        base_url,
                        {THEME_QUERY_PARAM: theme.slug, CHANNEL_QUERY_PARAM: 'telegram'},
                    ),
                }
            )
        return cards


CLASSIC_THEME = ThemeDefinition(
    slug=DEFAULT_THEME_SLUG,
    name='Классическая (ArtMarket)',
    name_en='Classic (ArtMarket)',
    description=(
        'Исходный контрастный дизайн витрины ArtMarket с чёткими рамками, '
        'яркими акцентами и мгновенным откатом по умолчанию.'
    ),
    description_en=(
        'Original high-contrast ArtMarket storefront design preserved verbatim '
        'for safe default rendering and instant rollback.'
    ),
    base_template='base.html',
    template_prefix='',
    css_files=(),
    body_class='theme-classic',
    accent_swatches=('#FAFAF9', '#FFFFFF', '#0F172A', '#10B981', '#FACC15'),
)

SOUL_EDITORIAL_THEME = ThemeDefinition(
    slug=SOUL_EDITORIAL_SLUG,
    name='Тёплая галерея (SOUL)',
    name_en='Warm Editorial Gallery (SOUL)',
    description=(
        'Тёплая редакционная бутик-витрина: кремовый фон, органические рамки, '
        'антиква для заголовков, пастельный шалфей и пыльная роза. '
        'Компактный режим для Telegram и MAX Mini Apps.'
    ),
    description_en=(
        'Warm editorial boutique storefront with ivory parchment surfaces, organic pebble '
        'frames, Cyrillic serif display headings, dusty rose and muted sage accents, '
        'and compact safe-area layouts for Telegram and MAX Mini Apps.'
    ),
    base_template='marketplace/themes/soul_editorial/base.html',
    template_prefix='marketplace/themes/soul_editorial',
    css_files=('marketplace/css/themes/soul_editorial.css',),
    body_class='theme-soul-editorial',
    accent_swatches=('#F7F3EE', '#EFE7DE', '#CBB1AB', '#8B9474', '#2B2420'),
)

default_theme_registry = ThemeRegistry([CLASSIC_THEME, SOUL_EDITORIAL_THEME])


def get_available_themes(registry: Optional[ThemeRegistry] = None) -> list[ThemeDefinition]:
    """Return all registered storefront themes."""
    reg = registry if registry is not None else default_theme_registry
    return reg.list_themes()


def detect_storefront_channel(request: Optional[HttpRequest]) -> str:
    """Detect storefront channel (``web``, ``telegram``, or ``max``) without DB or session writes."""
    if request is None:
        return 'web'

    path = (getattr(request, 'path', '') or '').lower()
    clean_path = path.rstrip('/')
    if '/marketplace/max' in path or clean_path.endswith('/max'):
        return 'max'

    headers = getattr(request, 'headers', None) or {}
    if headers.get('X-Max-Init-Data'):
        return 'max'
    if headers.get('X-Telegram-Init-Data'):
        return 'telegram'

    get_params = getattr(request, 'GET', None)
    if get_params is not None:
        raw_channel = str(get_params.get(CHANNEL_QUERY_PARAM, '') or '').strip().lower()
        if raw_channel in VALID_CHANNELS:
            return raw_channel
        if any(str(k).startswith('tgWebApp') for k in get_params.keys()):
            return 'telegram'

    referer = str(headers.get('Referer', '') or '').lower()
    if 'web.max.ru' in referer or '//max.ru' in referer or '.max.ru' in referer:
        return 'max'
    if 'web.telegram.org' in referer or '//t.me' in referer or '.telegram.org' in referer:
        return 'telegram'

    return 'web'


def _read_theme_setting(name: str, default: str = '') -> str:
    if settings.configured and hasattr(settings, name):
        raw = getattr(settings, name)
        return normalize_theme_slug(raw) or default
    return normalize_theme_slug(os.getenv(name, default)) or default


def get_configured_theme_slugs() -> tuple[str, str]:
    """Return ``(storefront_theme_slug, miniapp_theme_slug)`` from Django settings / env."""
    web_slug = _read_theme_setting('STOREFRONT_THEME', DEFAULT_THEME_SLUG)
    miniapp_slug = _read_theme_setting('MINIAPP_THEME', '')
    return web_slug, miniapp_slug


def _preview_enabled() -> bool:
    if settings.configured and hasattr(settings, 'STOREFRONT_THEME_PREVIEW_ENABLED'):
        return bool(getattr(settings, 'STOREFRONT_THEME_PREVIEW_ENABLED'))
    return True


def resolve_storefront_theme(
    request: Optional[HttpRequest] = None,
    *,
    registry: Optional[ThemeRegistry] = None,
    channel: Optional[str] = None,
) -> ResolvedStorefrontTheme:
    """Resolve effective storefront theme for a request with safe fallback to ``classic``."""
    reg = registry if registry is not None else default_theme_registry
    resolved_channel = (
        channel.strip().lower()
        if channel and channel.strip().lower() in VALID_CHANNELS
        else detect_storefront_channel(request)
    )
    is_miniapp = resolved_channel in ('telegram', 'max')

    raw_web, raw_miniapp = get_configured_theme_slugs()
    web_theme = reg.get(raw_web, fallback=DEFAULT_THEME_SLUG)
    effective_miniapp_raw = raw_miniapp if raw_miniapp else web_theme.slug
    miniapp_theme = reg.get(effective_miniapp_raw, fallback=DEFAULT_THEME_SLUG)
    base_theme = miniapp_theme if is_miniapp else web_theme

    if request is not None and _preview_enabled():
        get_params = getattr(request, 'GET', None)
        raw_preview = get_params.get(THEME_QUERY_PARAM) if get_params is not None else None
        preview_slug = normalize_theme_slug(raw_preview)
        if preview_slug and reg.has(preview_slug):
            preview_theme = reg.get(preview_slug)
            return ResolvedStorefrontTheme(
                theme=preview_theme,
                channel=resolved_channel,
                is_miniapp=is_miniapp,
                is_preview=True,
                preview_slug=preview_theme.slug,
                configured_web_theme=web_theme.slug,
                configured_miniapp_theme=raw_miniapp,
            )

    return ResolvedStorefrontTheme(
        theme=base_theme,
        channel=resolved_channel,
        is_miniapp=is_miniapp,
        is_preview=False,
        preview_slug='',
        configured_web_theme=web_theme.slug,
        configured_miniapp_theme=raw_miniapp,
    )


def resolve_theme_template(
    base_template: str,
    theme_or_request: ThemeDefinition | ResolvedStorefrontTheme | HttpRequest | None = None,
    *,
    registry: Optional[ThemeRegistry] = None,
) -> list[str]:
    """Return ordered Django template candidates (theme override first, base fallback last)."""
    clean_base = str(base_template or '').strip().lstrip('/')
    if isinstance(theme_or_request, ThemeDefinition):
        theme = theme_or_request
    elif isinstance(theme_or_request, ResolvedStorefrontTheme):
        theme = theme_or_request.theme
    else:
        theme = resolve_storefront_theme(theme_or_request, registry=registry).theme

    prefix = theme.template_prefix.strip().strip('/')
    if not prefix or not clean_base:
        return [clean_base]

    rel = clean_base
    if prefix.startswith('marketplace/') and rel.startswith('marketplace/'):
        rel = rel[len('marketplace/'):]
    candidate = f'{prefix}/{rel}'
    if candidate == clean_base:
        return [clean_base]
    return [candidate, clean_base]


def storefront_theme(request: HttpRequest) -> dict[str, Any]:
    """Django template context processor exposing active storefront theme (0 DB/session writes)."""
    resolved = resolve_storefront_theme(request)
    return {
        'storefront_theme': resolved.theme,
        'storefront_theme_state': resolved,
        'storefront_theme_slug': resolved.theme.slug,
        'storefront_channel': resolved.channel,
        'storefront_is_miniapp': resolved.is_miniapp,
        'storefront_theme_is_preview': resolved.is_preview,
        'storefront_theme_preview_slug': resolved.preview_slug,
        'storefront_theme_preview_query': resolved.preview_query_suffix,
        'storefront_theme_preview_amp': resolved.preview_query_amp,
        'storefront_base_template': resolved.theme.base_template,
        'available_storefront_themes': default_theme_registry.list_themes(),
    }
