# Delta Spec: admin-database-tools (Deploy & Service Setup Assistant)

## ADDED Requirements

### Requirement: Superuser-Only Deploy and Service Setup Assistant
`service_tools.py` and `service_admin.py` MUST expose `/admin/service-setup/` strictly for active superusers with CSRF protection, masked secret fields, no-wipe blank secret handling, atomic `.env` writes with backup, optional Fernet vault export, per-service health checks with redacted diagnostics, Django deploy commands, HTTPS-only Telegram webhook registration, and allowlisted service restart hooks.

#### Scenario: Blank secret submission preserves existing token
- **GIVEN** an existing `TELEGRAM_BOT_TOKEN` in `.env`
- **WHEN** a superuser saves the Telegram section with an empty password field
- **THEN** the existing token MUST remain intact and MUST NOT be rendered in plaintext in HTML.
