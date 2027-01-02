# Pull Request: `feat/setup-assistant-ui-and-seller-wizard` (единый помощник магазина, мастер продавца и автозапуск)

## Заголовок (Title)

`feat(admin-ux): единый 4-вкладочный помощник магазина, мастер продавца, безопасный демо-режим и авто-миграции setup_assistant`

## Описание (Description)

Исправляет UX первого запуска `setup_assistant.bat` / `setup_assistant.sh` / `run_setup_assistant.py` и добавляет единый дружелюбный 4-вкладочный **Помощник магазина** (веб-интерфейс в Django Admin по мотивам UX `wb-sales-helper`, без Qt/PySide6) в библиотеке **Base Store Layer (BSL)** (`marketbase`). Дата: `2027-01-02`.

> **Парная ветка в `artmarket`:** `feat/setup-assistant-ui-and-seller-wizard` (PR на GitHub намеренно не открыт — ожидает подтверждения владельца).

### Что вошло в PR

#### 1. Единый 4-вкладочный помощник магазина (`_tools_shell.html`, `seller_wizard.py`, `seller_wizard_admin.py`)
- **Вкладка 1 — Мастер нового продавца (`/admin/seller-wizard/`):**
  - наглядная цепочка из 8 шагов («Продавец и налоги → Склад → Категории → Товары → Витрина → Оплата → Доставка → Заказы и чеки»);
  - пошаговые карточки на обычном русском языке («куда и как вносить данные», «где выкладывать товары», сворачиваемые подсказки и прямые кнопки в нужные разделы админки и на витрину);
  - живой чек-лист готовности магазина из 7 пунктов с прогресс-баром (продавец с ИНН, склад/ПВЗ, категории, активные товары с ценой и фото, платёжный шлюз, служба доставки, свежая резервная копия).
- **Вкладка 2 — Демо-режим (примеры) (`/admin/seller-wizard/?tab=demo`):**
  - безопасная идемпотентная загрузка учебных записей с явной меткой `[ДЕМО-МАСТЕР]`, отдельным валидным ИНН `500100732322` и `is_default=False` (продавец, склад, 2 категории, 3 товара, оплаченный заказ и запись НПД);
  - неразрушающая очистка «Убрать только демо-примеры» с обязательным подтверждением: удаляет ТОЛЬКО учебные записи и защищает реальные данные пользователя (включая реальные товары внутри демо-категорий и демо-товары, на которые ссылается реальный заказ).
- **Вкладка 3 — Настройка сервисов (`/admin/service-setup/`):** все 12 секций Фазы 3 (включая Т-Кассу и Яндекс Доставку, без Boxberry), маскирование секретов и панель быстрого перехода к разделам.
- **Вкладка 4 — База данных и перенос (`/admin/database-tools/`):** бэкапы, переносимые JSON-снимки, восстановление и мастер миграции СУБД в единой оболочке.
- Доступ строго для активных суперпользователей (`302` аноним, `403` обычный staff, `@csrf_protect`). Миграции БД не требуются.

#### 2. Безопасный первый запуск `setup_assistant.bat` / `setup_assistant.sh` / `run_setup_assistant.py`
- По умолчанию открывается `--page wizard` (поддерживаются `wizard`, `hub`, `demo`, `service-setup`, `database-tools`, `admin`).
- Миграции (`migrate --noinput`) запускаются автоматически по умолчанию; добавлены `--no-migrate` / `--skip-migrate` и сохранён `--auto-migrate` для совместимости.
- `--check-only` остаётся строго неразрушающим (без миграций, создания папок, вопросов и запуска сервера).
- Проверка наличия активного суперпользователя (без зашитых паролей): интерактивно предлагает `createsuperuser` (`[Y/n]`), в неинтерактивном режиме выводит точную команду для копирования.
- Поддержка `--data-dir`, `MARKETBASE_LOCAL_DATA_DIR`, `ARTMARKET_LOCAL_DATA_DIR`, автоподключения `local_settings.py` (с сохранением явно заданного `DJANGO_SETTINGS_MODULE`).
- Если целевой порт уже занят: печатает понятное сообщение, открывает браузер (кроме `--no-browser`) и завершается с кодом `0`.
- `setup_assistant.bat` ставит паузу при ошибке только в интерактивном запуске и не зависает в автоматизированных запусках / `--check-only`.

#### 3. Тесты, OpenSpec 1.x и документация
- Добавлен `tests/unit/test_seller_wizard_and_launcher_unit.py` (права, 4 вкладки, 12 секций Фазы 3, чек-лист готовности, неразрушающий демо-режим и защита пользовательских товаров в демо-категории, все флаги и режимы лаунчера, тест `setup_assistant.bat --check-only`).
- Обновлены `openspec/spec-map.json`, `openspec/specs/admin-database-tools/spec.md`, добавлен пакет `openspec/changes/setup-assistant-ui-and-seller-wizard/`.
- Обновлены двуязычные `README.md` / `README.ru.md`, `docs/database-management-and-migration-guide.md` / `docs/ru/database-management-and-migration-guide.md`.

### Результаты проверки (видимый терминал Orca `Verify marketbase wizard`, `2027-01-02`)

- [x] `pytest -m "not integration"` — `185 passed, 2 deselected in 15.58s` (0 ошибок, 0 предупреждений)
- [x] `ruff check --select E,F --ignore E501 src tests examples scripts run_setup_assistant.py` — `All checks passed!`
- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=76/76 | public_funcs=99 | public_classes=127 | public_methods=244 | delta_specs=9` (`185 passed, 2 deselected in 14.32s`)
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] `python run_setup_assistant.py --check-only --no-browser` — `Check OK (dry run, server not started).` (`http://127.0.0.1:8092/admin/seller-wizard/`)
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 59 files`
