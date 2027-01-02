# Delta Spec: Unified Light, Dark & Auto Admin Tools Hub Contrast

## ADDED Requirements

### Requirement: Unified Light, Dark, and Auto Theme Contrast for Admin Tools Hub
All 4 Tools Hub templates (`_tools_shell.html`, `seller_wizard.html`, `service_setup.html`, `db_manager.html`) and the `/admin/` superuser banner (`index.html`) MUST render high-contrast unified Light, Dark, and Auto (`prefers-color-scheme: dark`) CSS custom properties with explicit `:link`/`:visited` and `.mb-table tbody tr`/`tbody td` scoping preventing Django Admin dark-mode readability regressions.

#### Scenario: Dark mode renders legible demo table rows, tabs, quick-jump pills, and buttons
- **GIVEN** an authenticated superuser viewing `/admin/seller-wizard/?tab=demo` and `/admin/service-setup/` under `data-theme="dark"`
- **WHEN** the pages render with Django Admin 6.1 `dark_mode.css` active
- **THEN** `[ДЕМО-МАСТЕР]` table rows, tabs, quick-jump pills (`mb-svc-jump`), status badges, cards, and action buttons (`mb-btn-secondary`) MUST use dark-mode `--mb-*` surfaces and light foreground text with zero pale-cyan-on-white or black-on-black contrast failures.
