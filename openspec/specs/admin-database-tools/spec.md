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
