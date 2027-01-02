# Design: Unified `--mb-*` Tokens & Specificity Scoping

- Define a single authoritative `--mb-*` custom-property palette in `_tools_shell.html` (and mirrored `--mb-banner-*` tokens in `index.html`) for:
  1. `:root, html[data-theme="light"]`
  2. `@media (prefers-color-scheme: dark) { html[data-theme="auto"], html:not([data-theme="light"]) { ... } }`
  3. `html[data-theme="dark"]`
- Scope shell rules under `#mb-hub-shell`, page content and shared components under `#mb-tools-main`, and the `/admin/` banner under `#mb-admin-hub-banner` so specificity exceeds Django 6.1 `base.css`'s `a:not([role="button"], #header a, #nav-sidebar a, #content-main.app-list a, .object-tools a)` `(1,1,2)`.
- Centralize `.mb-badge*`, `.mb-btn*` (including `a.mb-btn*:link` / `:visited`, `.mb-btn-secondary`, `.mb-btn-danger`, `.mb-btn-danger-outline`), `.mb-note*`, `.mb-table-scroll`, `.mb-table` (explicit `thead th`, `tbody tr:nth-child(odd/even)`, `tbody td`, `tbody tr:hover`), inline `code`, `pre.mb-code`, and form controls inside `_tools_shell.html`.
- Replace hardcoded inline light-only text colors across `seller_wizard.html`, `service_setup.html`, `db_manager.html`, and `index.html` with semantic classes mapped to `var(--mb-*)`.
- Add dedicated `.mb-svc-jump` styling for quick-jump anchor pills on `/admin/service-setup/` and cohesive dark/light styling for `#section-storefront-theme` and the wizard theme preview cards.
