# Заголовок PR (Title)

`feat(release-readiness): full release readiness, Admin DB UI, audits, OpenSpec 1.x SDD/TDD, BSL & EN/RU docs`

# Описание PR (Body)

> **Ветка:** `feat/release-readiness-admin-db-audits-sdd-tdd` (база: `origin/main` `b95fdb1`, дата: `2027-01-01`).
> **Pull Request:** [#4](https://github.com/p-artman/marketbase/pull/4).

## Мотивация

Подготовка ядра `marketbase` и витрины `artmarket` к релизу (Этап 1 из 5): аудит всех сервисов по актуальным API 2026/2027 гг. и устранение самодостаточных P0/P1 блокеров без миграций схемы БД.

## Основные изменения

- **Документация (`docs/release-readiness-audit.md`):**
  - Полный отчёт аудита готовности (Email, Telegram, MAX, ЮKassa 54-ФЗ/НПД 2027, СДЭК/Boxberry/5Post, Web/деплой).
  - Подробный чеклист модерации ЮKassa/ЮMoney и точный список скриншотов для Этапа 2.
  - Перекрёстные задачи для Этапов 2–4.
- **Мессенджеры и Mini Apps (`src/market_base/messengers/`):**
  - `factory.py`: `get_messenger_platform(name=None)` и именованные overrides для одновременной работы Telegram и MAX.
  - `telegram.py`: строгая проверка `auth_date` (присутствие, `int > 0`, истечение, защита от будущего сдвига `> 300с`), безопасный парсинг `user`, `verify_webhook_secret()`, `set_webhook()`, `reply_markup` и retry при HTTP `429`.
  - `max_platform.py`: убран двойной `unquote(v)`, строгая проверка `auth_date`/`user`, `verify_webhook_secret()`, `subscribe_webhook()`, `get_subscriptions()`, `unsubscribe_webhook()`, retry при `429/502/503/504`.
  - `max_ssl.py`: `atexit` очистка временного `.pem`-бандла.
- **Платежи и чеки (`src/market_base/payments/`, `src/market_base/django_app/models.py`):**
  - `yookassa.py`: защита `_extract_client_ip()` от спуфинга `X-Forwarded-For` на прямых публичных IP.
  - `models.py`: вычисляемое свойство `AbstractOrderPayment.total_amount` (без миграции БД).
  - `receipts.py`: совместимость `NpdReceiptStrategy.on_payment_succeeded()` с ORM `OrderPayment` (устранён баг с суммой `0.00`), идемпотентность `ManualNpdRegistrar.register_income()`.
- **Доставка (`src/market_base/delivery/`):**
  - `cdek.py`: `RLock` на OAuth-токен, retry при HTTP `401`, предупреждение при sandbox-ключах, необязательный `country_code='RU'`.
  - `boxberry.py`: статус `DEPRECATED` (сеть ПВЗ закрыта `01.10.2025` после покупки Яндексом) + warning.
  - `fivepost.py`: env `FIVEPOST_BASE_URL` и предупреждение о fallback-реализации.
- **Уведомления и Django-хелперы (`src/market_base/notifications/`, `src/market_base/django_app/`):**
  - `django_smtp.py`: пропуск пустого получателя и `logger.exception`.
  - `middleware.py` (новый модуль): `AdaptiveCookieMiddleware` и `MiniAppSecurityHeadersMiddleware` (CSP `frame-ancestors` для Telegram/MAX + `X-Frame-Options: DENY` для `/admin/`).
  - `views.py`: маршрутизация `bind_messenger` и `notify_order_paid` по платформе, разрешение провайдера продавца и идемпотентность в `yookassa_webhook_handler`.
- **Тесты (`tests/test_release_readiness_stage1.py`):** добавлены регрессионные тесты для всех исправленных P0/P1 блокеров.

## Изменения Этапа 2A (`2027-01-01`)

- **Движок и Admin DB UI (`src/market_base/django_app/db_tools.py`, `db_admin.py`, `templates/admin/market_base/`):**
  - Обзор СУБД, замаскированные URL (без утечки паролей), статус миграций, счётчики моделей, признак демо-режима.
  - Выгрузка переносимого JSON-снимка (без `contenttypes`, `auth.permission`, `sessions.session`, `admin.logentry`), сохранение копий на сервере, горячая копия SQLite (`sqlite3.Connection.backup`).
  - Строгая валидация и атомарное восстановление снимка с автоматической страховочной копией до загрузки.
  - Мастер смены провайдера (SQLite / PostgreSQL / MySQL) с проверкой драйвера/соединения, генерацией безопасного `.env` и переносом данных со сверкой строк.
  - Защита от перезаписи непустой БД при инициализации демо-режима (`DemoOverwriteProtectionError`).
  - Подключено в `examples/demo_shop/shop/admin.py`; в `pyproject.toml` добавлен `django_app/templates/**/*.html`.
- **Документация (`docs/database-management-and-migration-guide.md`, `docs/ux-audit.md`):**
  - Практическое руководство по управлению БД, бэкапам, миграциям и изолированной демо-БД.
  - Отчёт по интерактивному UX-аудиту в 5 режимах (`Desktop`, `Tablet`, `Mobile`, `Telegram Mini App`, `MAX Mini App`) с исправленными P1-дефектами.
- **Тесты (`tests/test_db_tools_and_admin.py`):** юнит- и view-тесты движка БД, безопасности, маскировки паролей, CSRF и прав суперпользователя.

## Изменения Этапов 2B/2C и 3A (`2027-01-01`)

- **Интегрированная документация:** `docs/security-audit.md`, `docs/performance-audit.md`, `docs/countries/` (`README.md`, `ru/legal.md`, `by/legal.md`, `kz/legal.md`, `country-onboarding-template.md`), `docs/android-app-requirements.md`; обновлены перекрёстные ссылки в `README.md` и `docs/legal-and-yookassa-guide.md`.
- **Безопасность и схема БД (`MB-SEC-01/02/03/05/06/07/10/12`):**
  - `models.py`: добавлены `generate_order_access_token()`, `AbstractOrder.access_token` (`unique=True, db_index=True, editable=False`), `verify_access_token()`, `db_index=True` на `payment_id` и `unique=True` на `AbstractNpdIncomeRecord.payment_id` (+ безопасная 3-шаговая миграция `examples/demo_shop/shop/migrations/0002_order_access_token_and_payment_indexes.py`).
  - `views.py`: `bind_messenger` вызывает `cycle_key()` и сбрасывает `bsl_messenger_cart_loaded`; `yookassa_webhook_handler` использует `transaction.atomic()` + `select_for_update()` и скрывает `str(exc)` при HTTP `403`; `notify_order_paid` не отправляет `shipping_address` в чат; `quote_delivery` валидирует `weight_grams` (`1..500000`) и скрывает `str(e)` при HTTP `502`.
  - `django_smtp.py` / `protocol.py` / `receipts.py`: `mask_email()` для 152-ФЗ логов, `order_url` в письмах, `get_or_create` + `IntegrityError` в `ManualNpdRegistrar`.
  - `yookassa.py`: `YOOKASSA_VERIFY_WEBHOOK_IP` по умолчанию `True` при `DEBUG=False`.
  - `middleware.py`: точная проверка `/admin/` и CSP `object-src 'none'; base-uri 'self'`.
- **Производительность:**
  - `cart.py`: устранена запись сессии на read-only GET, добавлен `cart_select_related` и ранний выход в `__iter__`.
  - `delivery/cdek.py`: пул соединений `requests.Session` + потокобезопасный TTL-кеш городов/ПВЗ (`clear_cache()`).
- **Отложено (`Deferred / Planned`):** `TRUSTED_PROXY_NETS`, replay-окно `TelegramPlatform`, fail-closed `MAX_SSL_VERIFY`, `CDEK_TEST` дефолт, allowlist `yookassa_secret_env_var`, `EMAIL_*` → `MAILERS`, Redis и замена Boxberry на Yandex Delivery.
- **Тесты:** добавлен `tests/test_security_and_perf_stage3a.py`.

## Изменения Этапа 3B — OpenSpec 1.x SDD, полные unit-тесты и верификатор (`2027-01-01`)

- **OpenSpec 1.x (`openspec/`):**
  - `openspec/config.yaml` (`schema: spec-driven`, контекст, налоговые/152-ФЗ/безопасностные инварианты, правила артефактов).
  - 8 доменных спецификаций (`openspec/specs/*/spec.md`): `core-tax`, `delivery`, `payments`, `messengers`, `notifications`, `django-app`, `admin-database-tools`, `compat-shims`.
  - `openspec/spec-map.json` — 100% привязка всех 66 `.py`-модулей под `src/` с графом зависимостей `depends_on` и маркерами `spec_*`.
- **Zero-Node верификатор (`scripts/verify_sdd_tdd.py`):** режимы `--validate-specs`, `--changed [--base <ref>]`, `--spec <domain>`, `--all` (stdlib + `pytest`, AST-инвентаризация и обратные зависимости).
- **Модульные тесты (`tests/conftest.py`, `tests/unit/*.py`, `tests/test_openspec_conformance.py`):**
  - `test_core_types.py`, `test_core_tax.py`, `test_delivery_unit.py`, `test_payments_unit.py`, `test_backend_payment_handler.py`, `test_messengers_unit.py`, `test_notifications_unit.py`, `test_django_app_unit.py`, `test_db_tools_unit.py`, `test_compat_shims.py`, `test_openspec_conformance.py`.
- **Документация и конфиги:** `docs/sdd-tdd-guide.md` (с готовым YAML для GitHub Actions CI), обновлены `AGENTS.md`, `README.md`, `pyproject.toml` (зарегистрированы маркеры `spec_*`).
- **Django 6.1+ `MAILERS` (`MB-SEC-11`):** `DjangoEmailNotifier` переведён на `using=` (без deprecated `fail_silently` при наличии `settings.MAILERS`); `examples/demo_shop/demo_project/settings.py` и `tests/conftest.py` настроены через `MAILERS`.

## Чеклист проверки

- [x] `python scripts/verify_sdd_tdd.py --all` в `marketbase`
- [x] `python scripts/verify_sdd_tdd.py --changed --base origin/main` в `marketbase`
- [x] `pytest -m "not integration" -v` в `marketbase`
- [x] `examples/demo_shop/manage.py check`
- [x] `examples/demo_shop/manage.py makemigrations --check --dry-run`
- [x] `ruff check --select E,F --ignore E501` по изменённым файлам
- [x] Миграция `demo_shop/0002` выполнена в 3 безопасных шага с автозаполнением `access_token`

## Документальная синхронизация Этапа 3C (`2027-01-01`)

- Обновлены ссылки на путь пакета `artmarket` (`src/bsl_tbot/` → `src/artmarket/`) в `docs/database-management-and-migration-guide.md`, `docs/legal-and-yookassa-guide.md` и `docs/release-readiness-audit.md`. Совместимые шимы `marketbase/src/bsl_*` не затрагивались.

## Документация Base Store Layer (BSL) — Этап 3D (`2027-01-01`)

- Зафиксировано официальное название **MarketBase — Base Store Layer (BSL)** и пояснение шимов `bsl_*` (`bsl_core`, `bsl_delivery`, `bsl_messengers`, `bsl_notifications`, `bsl_payments`) в `README.md` (включая раздел **`What is BSL actually?`** со всеми 5 вариантами расшифровки), `pyproject.toml`, `openspec/config.yaml`, `openspec/specs/compat-shims/spec.md` и `AGENTS.md`.
- Код в `marketbase/src/` не затрагивался.

## Двуязычное разделение документации (EN / RU) — `2027-01-01`

- Все 14 пользовательских документов (`README.md` и вся папка `docs/`, включая `docs/countries/**`) разделены на чистый английский (`README.md`, `docs/**/*.md`) и зеркальный чистый русский (`README.ru.md`, `docs/ru/**/*.md`) с переключателем языков в шапке каждого файла.
- Проверено автоматическим валидатором `verify_bilingual_docs.py`: **14/14 пар**, **0 ошибок**, **0 битых ссылок**, **100% паритет заголовков**, а также `scripts/verify_sdd_tdd.py --all` (`domains=8`, `modules=66/66`, **`127 passed, 2 deselected in 9.61s`**, **0 предупреждений**).
