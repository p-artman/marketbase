# Pull Request: `feat/seller-ux-multiphoto-pvz-api` (фикс СДЭК «Нальчик», подсказки продавца и «Пункты отправки (ПВЗ)»)

## Заголовок (Title)

`feat(delivery,django-app): fix CDEK Nalchik PVZ lookup, add seller help_text, and clarify drop-off PVZ labels`

## Описание (Description)

Этап 1 глобального 10-пунктного обновления (`marketbase`, ветка на базе свежего `origin/main` `02b2c89`, включает PR #9 `fix/admin-dark-light-contrast`). Поддерживает соответствующую ветку `feat/seller-ux-multiphoto-pvz-api` в `artmarket` (GitHub PR ещё не создавался — ожидается Этап 2 Desktop Thin Client). Дата: `2027-01-02`.

### Что сделано

1. **Пункт 2 — Поиск ПВЗ СДЭК для города «Нальчик»:**
   - В `src/market_base/delivery/cdek.py` добавлены нормализация запросов (`_normalize_city_query`, `_city_key`: пробелы, префикс `г.` / `город `, суффикс региона, `ё -> е`), явный порядок запросов к API v2 (`/v2/deliverypoints` только с валидным параметром `city_code`, без невалидного `city`), резервный опрос `pvzlist/v1/json` только при пустом ответе v2 для `RU` и детерминированный некэшируемый резервный каталог городов/ПВЗ включая **«Нальчик»** (`1081`, `NLCH9`, `NLCH1`, `NLCH4`, `NLCH12` с `postal_code`, `city_code`, `lat`, `lon`).
   - В `src/market_base/delivery/fake.py` добавлены «Нальчик» (`1081`) и ПВЗ `NLCH9`/`NLCH1`.
2. **Пункты 3 и 5 — Разделение «Пункты отправки (ПВЗ)» и русскоязычные подсказки `AbstractSeller`:**
   - В `src/market_base/django_app/models.py` добавлены подробные русскоязычные `help_text` для `AbstractSeller.default_vat_rate` (НПД «Без НДС» vs УСН/ОСН) и `AbstractSeller.yookassa_shop_id` (где найти в кабинете ЮKassa и необязательность).
   - `AbstractWarehouse` переименован в **«Пункт отправки (ПВЗ)»** / **«Пункты отправки (ПВЗ)»** (с пояснением отличия от будущих «Складов отгрузки»).
   - В `src/market_base/django_app/seller_wizard.py` обновлены тексты шага 2 / чек-листа и добавлена опциональная безопасная ссылка `seller_requests` (`_safe_reverse`).
   - Сгенерирована forward-миграция `examples/demo_shop/shop/migrations/0006_alter_warehouse_options_and_more.py` (исторические миграции `0001`–`0005` не менялись).
3. **Тесты и OpenSpec 1.x:**
   - Добавлены `test_cdek_nalchik_lookup_live_and_offline_fallback` (`tests/unit/test_delivery_unit.py`) и `test_abstract_seller_help_texts_and_warehouse_dropoff_labels` (`tests/unit/test_django_app_unit.py`).
   - Обновлены `openspec/specs/delivery/spec.md`, `openspec/specs/django-app/spec.md`, создан пакет `openspec/changes/seller-ux-multiphoto-pvz-api/`.

### Результаты проверки (видимый терминал Orca `Verify marketbase stage1`, `2027-01-02`)

- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=77/77 | public_funcs=107 | public_classes=130 | public_methods=253 | delta_specs=14`
- [x] `pytest -m "not integration" -v` — `194 passed, 2 deselected in 21.53s`
- [x] `ruff check --select E,F --ignore E501,E402 src tests scripts` — `All checks passed!`
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 72 files, 96 relative links verified, 0 broken.`
