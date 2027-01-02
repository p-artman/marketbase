# Pull Request: `fix/admin-dark-light-contrast` (исправление контрастности Tools Hub в светлой, тёмной и авто-теме)

## Заголовок (Title)

`fix(admin-ui): единые Light/Dark/Auto CSS-токены и контрастность всех страниц Tools Hub`

## Описание (Description)

Исправляет критические дефекты читаемости Django Admin Tools Hub в тёмной теме (`data-theme="dark"` и `prefers-color-scheme: dark` при `auto`), сохраняя аккуратную светлую тему (`data-theme="light"`). Ветка создана от свежего `main` после вливания [`p-artman/marketbase#8`](https://github.com/p-artman/marketbase/pull/8) (`7441a18`) и сопровождает [`p-artman/artmarket#13`](https://github.com/p-artman/artmarket/pull/13). Дата: `2027-01-02`.

### Исправленные дефекты

1. **Нечитаемые чёрные-на-чёрном строки таблиц** (`/admin/seller-wizard/?tab=demo` и аудит таблиц в `/admin/service-setup/` и `/admin/database-tools/`): Django Admin dark mode окрашивал `tr`/`td` в тёмный цвет, а старый CSS оставлял тёмно-угольный текст (`#1f2430`).
2. **Бледно-голубые ссылки Django Admin (`#81d4fa`) на белых вкладках, пилюлях и кнопках**: глобальные правила `a:link, a:visited` и `a:not(...)` из `base.css` перебивали классы `.mb-hub-tab`, `.mb-hub-pill-link`, quick-jump пилюли и `.mb-btn-secondary`.
3. **Резкие белые карточки и бейджи на тёмном фоне**: все 4 страницы Tools Hub (`_tools_shell.html`, `seller_wizard.html`, `service_setup.html`, `db_manager.html`) и баннер суперпользователя в `/admin/` (`index.html`) использовали захардкоженные светлые фоны и inline-цвета.

### Что сделано

- **`_tools_shell.html`:** введена единая система CSS-переменных `--mb-*` в порядке каскада `:root, html[data-theme="light"]` → `@media (prefers-color-scheme: dark)` (`html[data-theme="auto"]`, `html:not([data-theme="light"])`) → `html[data-theme="dark"]`. Централизованы общие стили бейджей, кнопок (включая `a.mb-btn*:link/:visited/:hover` и `.mb-btn-danger-outline`), заметок, `code`/`pre.mb-code`, полей ввода и таблиц (`.mb-table thead th`, `tbody tr:nth-child(odd/even)`, `tbody td`, `:hover`).
- **Повышена специфичность селекторов** через `#mb-hub-shell`, `#mb-tools-main` и `#mb-admin-hub-banner` (превосходит `a:not([role="button"], #header a, #nav-sidebar a, #content-main.app-list a, .object-tools a)` из Django 6.1).
- **`seller_wizard.html`, `service_setup.html`, `db_manager.html`, `index.html`:** удалены дублирующиеся общие стили и все захардкоженные светлые inline-цвета (`#1e1b4b`, `#334155`, `#64748b`, `#475569`, `#1f2430`); для quick-jump пилюль на `/admin/service-setup/` добавлен класс `.mb-svc-jump`; карточки `#section-storefront-theme` и выбора темы в мастере продавца приведены к единому стилю.
- **Тесты и OpenSpec 1.x:** добавлен модульный тест `test_tools_hub_unified_light_dark_auto_css_tokens_and_contrast_scoping`, обновлён `openspec/specs/admin-database-tools/spec.md`, добавлен пакет `openspec/changes/fix-admin-dark-light-contrast/`.

### Результаты проверки (видимые терминалы Orca `Verify marketbase contrast` и браузер `1440x900`, `2027-01-02`)

- [x] `pytest -m "not integration" -v` — `192 passed, 2 deselected in 20.26s` (0 ошибок, 0 предупреждений)
- [x] `ruff check --select E,F --ignore E501 src tests examples scripts run_setup_assistant.py` — `All checks passed!`
- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=77/77 | public_funcs=107 | public_classes=130 | public_methods=253 | delta_specs=12`
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 71 files, 96 relative links verified, 0 broken.`
- [x] Скриншоты Dark и Light (`1440x900`) — 14 PNG-файлов в `..\preview-screenshots\admin-theme-fix\` (проверены `/admin/`, `/admin/seller-wizard/`, `/admin/seller-wizard/?tab=demo`, `/admin/service-setup/`, `#section-storefront-theme`, `/admin/database-tools/` в обеих темах; временный сервер на `8096` остановлен).
