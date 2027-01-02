# Tasks: Tools Hub UI, Seller Onboarding Wizard & First-Run Auto-Init

- [x] Implement `seller_wizard.py` (model discovery, live 7-item readiness checklist, 8-step chain, guided cards, non-destructive `[ДЕМО-МАСТЕР]` seed/cleanup).
- [x] Implement `seller_wizard_admin.py` and templates (`_tools_shell.html`, `seller_wizard.html`) and harmonize `service_setup.html`, `db_manager.html`, and `index.html`.
- [x] Mount `/admin/seller-wizard/` inside `install_db_admin()` with optional `storefront_url` and wire `demo_shop`.
- [x] Update `run_setup_assistant.py`, `setup_assistant.bat`, and `setup_assistant.sh` (default auto-migrate, `--no-migrate`, `--auto-migrate` compat, `--check-only`, interactive superuser prompt, `--data-dir`, already-running port exit, interactive-only pause).
- [x] Add offline unit tests in `tests/unit/test_seller_wizard_and_launcher_unit.py`.
- [x] Update OpenSpec 1.x specs, `openspec/spec-map.json`, bilingual EN/RU docs, and `PULL_REQUEST.md`.
