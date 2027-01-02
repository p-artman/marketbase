# Proposal: Tools Hub UI, Seller Onboarding Wizard, Safe Demo Mode & First-Run Auto-Init

> **Change ID:** `setup-assistant-ui-and-seller-wizard`

## Why
Double-clicking `setup_assistant.bat` on a fresh database previously launched `runserver` without applying migrations, producing `500 OperationalError` errors, raw socket failures when the port was already occupied, and no guidance when no superuser existed. Non-technical sellers also lacked a single plain-Russian hub explaining how sellers, warehouses, categories, products, storefronts, payments, delivery, and receipts fit together.

## What Changes
- Add a unified 4-tab web-based **Tools Hub** (`_tools_shell.html`, `seller_wizard.py`, `seller_wizard_admin.py`) inside Django Admin with zero heavy desktop dependencies.
- Add Tab 1 (**Мастер нового продавца**): 8-step relationship chain, guided plain-Russian cards, and live 7-item readiness checklist with progress bar.
- Add Tab 2 (**Демо-режим (примеры)**): idempotent `[ДЕМО-МАСТЕР]` sample loader and safe non-destructive cleanup with explicit confirmation and foreign-key protection for real user records.
- Integrate Tab 3 (`/admin/service-setup/`, all 12 Phase 3 sections) and Tab 4 (`/admin/database-tools/`) into the shared tabbed shell.
- Upgrade `run_setup_assistant.py` and `setup_assistant.bat` / `setup_assistant.sh`: default auto-migrate (`--no-migrate` / `--skip-migrate`, `--auto-migrate` compat), non-destructive `--check-only`, interactive missing-superuser prompt (no hardcoded passwords), `--data-dir` / `local_settings.py` / env support, graceful already-running port exit, and interactive-only pause on error in `.bat`.
