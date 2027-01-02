# Delta Spec: Admin Theme Selector

## ADDED Requirements

### Requirement: Admin Storefront Theme Selector and Live Preview Links
`/admin/service-setup/` and `/admin/seller-wizard/` MUST display registered storefront themes with palette swatches, live Web/MAX/Telegram preview links, and CSRF-protected persistence into `.env` with slug validation.

#### Scenario: Theme settings reject unregistered slugs
- **GIVEN** an unknown theme slug submitted to `save_service_config()`
- **WHEN** validation executes
- **THEN** it MUST raise `ServiceToolsError` without modifying `.env`.
