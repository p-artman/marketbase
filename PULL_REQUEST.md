# Pull Request: `feat/storefront-themes-editorial-soul` (подключаемые темы витрины и `soul_editorial`)

## Заголовок (Title)

`feat(themes): подключаемый движок тем витрины, тема soul_editorial и выбор темы в админке`

## Описание (Description)

Добавляет переиспользуемый, не нагружающий БД и сессию движок подключаемых тем витрины в `marketbase` (`market_base.django_app.themes`). Существующий дизайн полностью сохранён как тема по умолчанию `classic` (для мгновенного безопасного отката), а новая тёплая редакционная бутик-тема `soul_editorial` («Тёплая галерея (SOUL)») зарегистрирована для сайта, Telegram и MAX Mini Apps. Дата: `2027-01-02`.

> **Парная ветка в `artmarket`:** `feat/storefront-themes-editorial-soul` (PR на GitHub намеренно не открыт — ожидает подтверждения владельца).

### Что вошло в PR

#### 1. Движок тем витрины (`src/market_base/django_app/themes.py` и `django_app/__init__.py`)
- Неизменяемый `ThemeDefinition` со строгой валидацией `slug` (`^[a-z][a-z0-9_-]{0,47}$`), шаблонами, статикой, палитрой и флагами поддержки Mini Apps.
- `ThemeRegistry` с защитой базовой темы `classic` от удаления, безопасным откатом на `classic` для любых неизвестных/некорректных слагов и методом `build_preview_cards()` для админки.
- Встроенные темы: `CLASSIC_THEME` (`classic`) и `SOUL_EDITORIAL_THEME` (`soul_editorial`, «Тёплая галерея (SOUL)»).
- Определение канала `detect_storefront_channel()` (`web`, `telegram`, `max`) по URL `/marketplace/max`, заголовкам `X-Max-Init-Data` / `X-Telegram-Init-Data`, параметрам `?channel=` / `tgWebApp*` и `Referer` — **0 SQL-запросов и 0 записей в сессию**.
- `resolve_storefront_theme()`: поддержка `STOREFRONT_THEME` (по умолчанию `classic`), опционального `MINIAPP_THEME` (пусто = наследует тему сайта) и безопасного live-предпросмотра `?theme=<slug>` (валидируется по реестру; некорректные значения игнорируются).
- `resolve_theme_template()` (возвращает `[f'{prefix}/{rel}', base_template]`) и контекст-процессор `storefront_theme()`.
- Ленивые экспорты всех символов движка тем в `market_base.django_app`.

#### 2. Выбор темы и предпросмотр в Tools Hub (`service_tools.py`, `service_admin.py`, `seller_wizard_admin.py`)
- В существующую секцию `general` добавлены `STOREFRONT_THEME` и `MINIAPP_THEME` (**сохранено `len(SERVICE_SECTIONS) == 12`**) с валидацией `validate_theme_config_updates()` и мгновенной синхронизацией `django.conf.settings` при сохранении.
- В `/admin/service-setup/` добавлена карточка `#section-storefront-theme` с палитрами, описаниями, ссылками предпросмотра для сайта, MAX и Telegram, и защищённым CSRF действием `action=save_storefront_theme`.
- В `/admin/seller-wizard/` добавлена компактная карточка активной темы оформления со ссылками предпросмотра и переходом к `#section-storefront-theme`.
- Миграции БД не требуются.

#### 3. Тесты, OpenSpec 1.x и документация
- Добавлены модульные тесты `tests/unit/test_themes_unit.py` (валидация `ThemeDefinition`, `ThemeRegistry`, определение канала, наследование/переопределение `MINIAPP_THEME`, безопасный fallback `?theme=`, контекст-процессор, права и сохранение в `/admin/service-setup/` и `/admin/seller-wizard/`).
- Обновлены `openspec/spec-map.json`, `openspec/specs/django-app/spec.md`, `openspec/specs/admin-database-tools/spec.md`, добавлен пакет `openspec/changes/storefront-themes-editorial-soul/`.
- Добавлена двуязычная документация [`docs/storefront-themes.md`](docs/storefront-themes.md) и [`docs/ru/storefront-themes.md`](docs/ru/storefront-themes.md), обновлены ссылки в `README.md` и `README.ru.md`.

### Результаты проверки (видимый терминал Orca `Verify marketbase themes`, `2027-01-02`)

- [x] `pytest -m "not integration" -v` — `191 passed, 2 deselected in 15.52s` (0 ошибок, 0 предупреждений)
- [x] `ruff check --select E,F --ignore E501 src tests examples scripts run_setup_assistant.py` — `All checks passed!`
- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=77/77 | public_funcs=107 | public_classes=130 | public_methods=253 | delta_specs=11`
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 67 files`
