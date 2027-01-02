# Admin Database Tools & Migration Engine Specification

## Purpose
Defines the reusable database inspection, URL masking, connection testing, portable JSON snapshot export/validation/restore, SQLite hot backup, guided cross-provider migration, isolated demo DB guard (`db_tools.py`), and superuser-only `/admin/database-tools/` UI (`db_admin.py`).

## Requirements

### Requirement: Safe Database URL Parsing, Masking and Connection Testing
`build_database_url()`, `parse_and_mask_database_url()`, and `test_database_connection()` MUST support SQLite, PostgreSQL, and MySQL/MariaDB while NEVER echoing plaintext passwords in masked URLs or diagnostic messages.

#### Scenario: Password is always redacted in diagnostics
- **GIVEN** a PostgreSQL URL containing a secret password
- **WHEN** `parse_and_mask_database_url()` and `test_database_connection()` run
- **THEN** the raw password MUST NOT appear in any returned field or error message.

### Requirement: Portable Snapshot Validation, Hot Backup and Safe Restore
`export_portable_snapshot()` MUST exclude `contenttypes`, `auth.permission`, `sessions.session`, and `admin.logentry` by default. `validate_snapshot_payload()` MUST enforce size limits and allowed model labels. `restore_portable_snapshot()` MUST create an automatic pre-restore safety backup before loading data. `resolve_safe_backup_path()` MUST reject directory traversal.

#### Scenario: Path traversal and oversized snapshots are rejected
- **GIVEN** a filename `'../../etc/passwd'` or payload exceeding `max_bytes`
- **WHEN** `resolve_safe_backup_path()` or `validate_snapshot_payload()` is called
- **THEN** it MUST raise `DatabaseToolsError` or `SnapshotValidationError`.

### Requirement: Guided Migration and Demo Overwrite Protection
`migrate_data_to_target_database()` MUST export a portable snapshot, migrate the target DB, load the snapshot, and return a `MigrationReport` with per-model `ModelCountComparison`. `init_isolated_demo_db()` MUST raise `DemoOverwriteProtectionError` when the target DB already holds records unless `confirm_overwrite=True`.

#### Scenario: Non-empty demo DB cannot be overwritten silently
- **GIVEN** an existing SQLite DB containing rows in a checked model
- **WHEN** `init_isolated_demo_db()` is called without `confirm_overwrite=True`
- **THEN** it MUST raise `DemoOverwriteProtectionError`.

### Requirement: Superuser-Only Admin Database Management UI
`install_db_admin()` MUST mount `/admin/database-tools/` strictly for active superusers (`403` for non-superuser staff, redirect to login for anonymous), enforce CSRF on POST actions, and never leak credentials in rendered HTML.

#### Scenario: Non-superuser staff is denied access
- **GIVEN** an authenticated staff user with `is_superuser=False`
- **WHEN** GET `/admin/database-tools/` is requested
- **THEN** the response MUST be HTTP `403`.

### Requirement: Superuser-Only Deploy and Service Setup Assistant
`service_tools.py` and `service_admin.py` MUST expose `/admin/service-setup/` (mounted by `install_db_admin()`) strictly for active superusers (`302` for anonymous, `403` for non-superuser staff) with CSRF protection. The assistant MUST mask secret fields in rendered HTML, logs, diagnostics, and exported `.env` templates, preserve existing secrets when password inputs are submitted blank, support atomic `.env` updates with backup and newline-injection rejection, support optional Fernet encrypted vault export (`marketbase[crypto]`), run per-service and aggregate health checks with redacted errors, run safe Django deploy commands (`migrate`, `collectstatic`), register Telegram webhooks over HTTPS only, and trigger service restarts strictly via callback, WSGI reload file, or server-side allowlisted `MARKETBASE_SERVICE_RESTART_CMD` (`shell=False`).

#### Scenario: Secret values are never leaked or wiped accidentally
- **GIVEN** a superuser saving a Telegram bot token via `/admin/service-setup/` and later submitting the form with a blank password input
- **WHEN** the form is saved and checked
- **THEN** the plaintext token MUST NOT appear in the rendered HTML or masked `.env` template, and the saved token MUST remain intact in `.env`.

#### Scenario: Disallowed restart command is rejected
- **GIVEN** `MARKETBASE_SERVICE_RESTART_CMD` set to an executable outside `ALLOWED_RESTART_EXECUTABLES`
- **WHEN** `restart_service()` is invoked
- **THEN** it MUST refuse execution and return `ok=False` with manual fallback commands.

### Requirement: Phase 3 IE/LLC Sections in Service Setup Assistant
`SERVICE_SECTIONS` MUST expose 12 sections including `tbank` (T-Bank Kassa + routing flags) and `yandex_delivery` (noting Boxberry closed `2025-10-01` and is superseded), run offline/redacted checks for both keys, and include `/api/webhooks/payment/tbank/` and `/api/webhooks/delivery/yandex_delivery/` in `build_webhook_urls()`.

#### Scenario: T-Bank and Yandex Delivery checks redact secrets and skip when unconfigured
- **GIVEN** `run_service_check()` called for `'tbank'` and `'yandex_delivery'` with empty vs populated credentials
- **WHEN** checks execute (including a simulated connection error for Yandex Delivery)
- **THEN** empty credentials MUST return `status='skipped'`, populated mocked checks MUST return `ok=True`, and error messages MUST redact secret tokens.

### Requirement: Unified Tabbed Tools Hub, Seller Onboarding Wizard and Non-Destructive Demo Mode
`seller_wizard.py`, `seller_wizard_admin.py`, and `_tools_shell.html` MUST expose a unified 4-tab superuser-only Tools Hub spanning `/admin/seller-wizard/` (Tab 1: Onboarding Wizard with 8-step relationship chain, plain-Russian guided cards, and live 7-item readiness checklist), `/admin/seller-wizard/?tab=demo` (Tab 2: Safe Interactive Demo Mode), `/admin/service-setup/` (Tab 3: 12 Phase 3 integration sections), and `/admin/database-tools/` (Tab 4: DB backups and migration). Non-superuser staff MUST receive HTTP `403`, anonymous users MUST redirect to `/admin/login/`, and POST actions MUST enforce CSRF. Demo records MUST be tagged with `[ДЕМО-МАСТЕР]` / `DEMO_SELLER_INN` / `DEMO_PAYMENT_ID` without mutating default flags or real records, and safe cleanup MUST require explicit confirmation and preserve all user-created records (including real items referencing demo categories or demo products in real orders).

#### Scenario: Demo cleanup removes only tagged records and preserves user data
- **GIVEN** a database containing real user `Seller`, `Warehouse`, `Category`, `Product`, and `Order` records plus a real product placed inside a `[ДЕМО-МАСТЕР]` category
- **WHEN** a superuser loads demo examples via `action=load_demo` and removes them via `action=clear_demo` with `confirm_clear_demo=on`
- **THEN** tagged demo orders, products, sellers, warehouses, and empty demo categories MUST be removed while all user-created records and the referenced demo category MUST remain intact.

### Requirement: Setup Assistant First-Run Auto-Init UX
`run_setup_assistant.py` and `setup_assistant.bat` / `setup_assistant.sh` MUST default to `--page wizard`, run `migrate --noinput` automatically by default (with `--no-migrate` / `--skip-migrate` to disable and `--auto-migrate` accepted for compatibility), stay strictly non-destructive under `--check-only`, check for an active superuser and offer interactive `createsuperuser` (no hardcoded passwords!) or print a copy-paste command when non-interactive, honor `--data-dir` / `MARKETBASE_LOCAL_DATA_DIR` / `ARTMARKET_LOCAL_DATA_DIR` / explicit `DJANGO_SETTINGS_MODULE` (loading `local_settings.py` when present), exit `0` gracefully with browser launch when the target port is already listening, and pause on unexpected errors in `setup_assistant.bat` only when launched interactively.

#### Scenario: Dry-run and already-running port exit cleanly without side effects
- **GIVEN** `run_setup_assistant.py` invoked with `--check-only` or against an already-listening target port
- **WHEN** `main()` executes
- **THEN** `--check-only` MUST skip migrations, directory creation, prompts, and server launch; an already-running port MUST print a friendly message, open the browser unless `--no-browser`, and return exit code `0`.

### Requirement: Admin Storefront Theme Selector and Live Preview Links
`service_tools.py` MUST manage `STOREFRONT_THEME` and `MINIAPP_THEME` inside the existing `general` section (preserving `len(SERVICE_SECTIONS) == 12`) and validate slugs against `default_theme_registry` via `validate_theme_config_updates()`. `/admin/service-setup/` MUST render `#section-storefront-theme` with palette swatches, live Web/MAX/Telegram preview links, and CSRF-protected `action=save_storefront_theme`. `/admin/seller-wizard/` MUST display the active storefront theme card with preview links and a shortcut to `#section-storefront-theme`.

#### Scenario: Superuser saves valid theme pair and invalid slug is rejected
- **GIVEN** an authenticated superuser on `/admin/service-setup/`
- **WHEN** `action=save_storefront_theme` posts `soul_editorial` + `classic` and later posts `invalid_theme`
- **THEN** the valid selection MUST persist to `.env` while the invalid slug MUST be rejected with a clear error message and preserve the previous setting.

### Requirement: Unified Light, Dark, and Auto Theme Contrast for Admin Tools Hub
`_tools_shell.html`, `seller_wizard.html`, `service_setup.html`, `db_manager.html`, and `index.html` MUST share unified `--mb-*` CSS custom properties across `:root, html[data-theme="light"]`, `@media (prefers-color-scheme: dark)` (`html[data-theme="auto"]`, `html:not([data-theme="light"])`), and `html[data-theme="dark"]`. Link, tab, quick-jump pill, button, badge, card, form control, and `.mb-table` selectors MUST be explicitly scoped (`#mb-hub-shell`, `#mb-tools-main`, `#mb-admin-hub-banner`) with `:link`/`:visited` and `tbody tr:nth-child(odd/even)`/`tbody td` rules so Django Admin dark mode NEVER yields black-on-black table rows, pale-cyan-on-white links, or jarring stark white cards.

#### Scenario: All Tools Hub pages and /admin/ banner render unified theme tokens
- **GIVEN** an authenticated superuser with demo records loaded
- **WHEN** `/admin/`, `/admin/seller-wizard/`, `/admin/seller-wizard/?tab=demo`, `/admin/service-setup/`, and `/admin/database-tools/` are rendered
- **THEN** every Tools Hub page MUST define Light/Dark/Auto `--mb-*` tokens, explicit `a:link`/`a:visited` and `.mb-table tbody td` rules, quick-jump pill scoping (`mb-svc-jump`), and zero legacy light-only inline text colors (`color: #1e1b4b`, `color: #334155`, `color: #64748b`, `color: #475569`, `color: #1f2430`).
