# Design: `market_base.django_app.themes`

- Immutable `ThemeDefinition` dataclass with strict slug syntax validation (`^[a-z][a-z0-9_-]{0,47}$`).
- `ThemeRegistry` guaranteeing `classic` cannot be unregistered and unknown/malformed slugs safely fall back to `classic`.
- `detect_storefront_channel(request)` checks `/marketplace/max`, `X-Max-Init-Data`, `X-Telegram-Init-Data`, `?channel=`, `tgWebApp*`, and `Referer` with zero session/DB writes.
- `resolve_storefront_theme()` supports `STOREFRONT_THEME`, optional `MINIAPP_THEME` override, and registry-validated `?theme=` live preview.
- `resolve_theme_template()` returns `[f'{prefix}/{rel}', base_template]` so concrete apps override only needed templates and inherit safe fallbacks.
- Admin Tools Hub integration adds `#section-storefront-theme` in `service_setup.html` and a quick preview card in `seller_wizard.html` while keeping `len(SERVICE_SECTIONS) == 12`.
