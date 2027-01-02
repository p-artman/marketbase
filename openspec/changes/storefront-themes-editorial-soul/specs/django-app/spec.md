# Delta Spec: Django App Storefront Themes

## ADDED Requirements

### Requirement: Pluggable Storefront Theme Engine and Channel Resolution
`market_base.django_app.themes` MUST expose `ThemeDefinition`, `ThemeRegistry`, built-in `classic` and `soul_editorial` themes, channel detection (`web`, `telegram`, `max`), independent `STOREFRONT_THEME` / `MINIAPP_THEME` resolution, safe `?theme=` preview, template fallback resolution, and a zero-write context processor.

#### Scenario: Context processor resolves without DB or session writes
- **GIVEN** a GET request to `/marketplace/?theme=soul_editorial`
- **WHEN** `storefront_theme(request)` executes
- **THEN** it MUST return theme metadata with `storefront_theme_slug == 'soul_editorial'` and `storefront_theme_is_preview is True`.
