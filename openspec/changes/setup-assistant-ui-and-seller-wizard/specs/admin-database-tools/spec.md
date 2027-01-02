# Delta Spec: admin-database-tools (Tools Hub UI, Seller Wizard & Setup Assistant UX)

## ADDED Requirements

### Requirement: Unified Tabbed Tools Hub, Seller Onboarding Wizard and Non-Destructive Demo Mode
`seller_wizard.py`, `seller_wizard_admin.py`, and `_tools_shell.html` MUST expose a 4-tab superuser-only Tools Hub (`/admin/seller-wizard/`, `/admin/seller-wizard/?tab=demo`, `/admin/service-setup/`, `/admin/database-tools/`) with live readiness checklist, plain-Russian guided cards, and safe tagged `[ДЕМО-МАСТЕР]` demo seed/cleanup that preserves all real user records.

#### Scenario: Demo cleanup preserves user-created records
- **GIVEN** real user records alongside loaded `[ДЕМО-МАСТЕР]` demo examples
- **WHEN** `action=clear_demo` is submitted with `confirm_clear_demo=on`
- **THEN** only tagged demo records are removed and all user-created records remain intact.

### Requirement: Setup Assistant First-Run Auto-Init UX
`run_setup_assistant.py` and `setup_assistant.bat` / `setup_assistant.sh` MUST default to `--page wizard`, run `migrate --noinput` automatically by default (with `--no-migrate` / `--skip-migrate` and `--auto-migrate` compat), stay non-destructive under `--check-only`, offer interactive `createsuperuser` when missing, support `--data-dir` / `local_settings.py`, handle already-running ports cleanly with exit `0`, and pause on `.bat` errors only in interactive terminals.

#### Scenario: Launcher skips migrations under --check-only and --no-migrate
- **GIVEN** `run_setup_assistant.py` invoked with `--check-only` or `--no-migrate`
- **WHEN** `main()` runs
- **THEN** `migrate --noinput` MUST NOT be executed.
