# Tasks: `fix-admin-dark-light-contrast`

- [x] Centralize unified Light/Auto-Dark/Dark `--mb-*` tokens and shared component rules in `_tools_shell.html`.
- [x] Migrate `seller_wizard.html`, `service_setup.html`, `db_manager.html`, and `index.html` to `var(--mb-*)` tokens with explicit link/table scoping and zero light-only inline text colors.
- [x] Add automated unit test `test_tools_hub_unified_light_dark_auto_css_tokens_and_contrast_scoping`.
- [x] Verify Dark + Light desktop (`1440x900`) screenshots across all 4 Tools Hub pages + `/admin/` banner.
- [x] Run `pytest`, `ruff`, `verify_sdd_tdd.py --all`, Django `check`, `makemigrations --check --dry-run`, and Markdown link checks.
