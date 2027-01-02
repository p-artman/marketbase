# Pluggable Storefront Themes (`market_base.django_app.themes`)

> 🌐 **Languages:** **English** | [Русский](ru/storefront-themes.md)

`marketbase` includes a zero-DB-query, zero-session-write storefront theme engine that lets concrete Django storefronts switch visual themes safely across **Web**, **Telegram Mini Apps**, and **MAX Mini Apps**.

## Built-in Themes

| Slug | Name | Purpose |
| :--- | :--- | :--- |
| `classic` *(default)* | Classic (ArtMarket) | Preserves the original high-contrast design verbatim for instant safe rollback. Cannot be unregistered. |
| `soul_editorial` | Warm Editorial Gallery (SOUL) | Warm ivory parchment palette (`#F7F3EE`, `#EFE7DE`, `#CBB1AB`, `#8B9474`, `#2B2420`), serif display headings, organic pebble frames, and compact safe-area Mini App adaptation. |

## Key Primitives

- `ThemeDefinition`: immutable dataclass describing slug (validated against `^[a-z][a-z0-9_-]{0,47}$`), names, descriptions, `base_template`, `template_prefix`, `css_files`, `js_files`, `body_class`, and palette swatches.
- `ThemeRegistry`: stores registered themes, prevents removing `classic`, safely falls back to `classic` on unknown or malformed slugs, and generates admin preview cards (`build_preview_cards()`).
- `detect_storefront_channel(request)`: detects `'web'`, `'telegram'`, or `'max'` from `/marketplace/max`, initData headers, `?channel=`, `tgWebApp*` params, or `Referer` without writing to the session or database.
- `resolve_storefront_theme(request)`: applies `STOREFRONT_THEME`, optional `MINIAPP_THEME` override (empty inherits `STOREFRONT_THEME`), and registry-validated `?theme=<slug>` live preview when `STOREFRONT_THEME_PREVIEW_ENABLED` is `True`.
- `resolve_theme_template(base_template, request)`: returns `[f'{prefix}/{rel}', base_template]` so themes only override templates they customize.
- `storefront_theme(request)`: Django context processor exposing `storefront_theme`, `storefront_theme_slug`, `storefront_channel`, `storefront_is_miniapp`, `storefront_base_template`, preview helpers, and `available_storefront_themes`.

## Configuration

```env
STOREFRONT_THEME=classic
# Optional override for Telegram / MAX Mini Apps (empty inherits STOREFRONT_THEME)
# MINIAPP_THEME=classic
```

In Django `settings.py`, add `'market_base.django_app.themes.storefront_theme'` to `TEMPLATES[0]['OPTIONS']['context_processors']`.

## Admin Controls

Superusers can switch themes and open live Web / MAX / Telegram previews directly in:
- `/admin/service-setup/#section-storefront-theme` (CSRF-protected `action=save_storefront_theme`, validates slugs against `default_theme_registry`, saves atomically to `.env`, and updates `django.conf.settings` in-process).
- `/admin/seller-wizard/` (compact active theme card with preview links and shortcut to `#section-storefront-theme`).

## Registering a Custom Theme

```python
from market_base.django_app.themes import ThemeDefinition, default_theme_registry

default_theme_registry.register(
    ThemeDefinition(
        slug='nordic_linen',
        name='Северный лён',
        name_en='Nordic Linen',
        description='Минималистичная светлая витрина.',
        base_template='marketplace/themes/nordic_linen/base.html',
        template_prefix='marketplace/themes/nordic_linen',
        css_files=('marketplace/css/themes/nordic_linen.css',),
        accent_swatches=('#F4F5F6', '#D8DEE4', '#263238'),
    )
)
```
