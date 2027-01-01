# Заголовок PR (Title)

`feat(release-readiness): Stage 1 audit report, mini-app auth/CSP hardening, webhook IP & NPD idempotency fixes`

# Описание PR (Body)

> **Ветка:** `feat/release-readiness-admin-db-audits-sdd-tdd` (база: `origin/main` `b95fdb1`, дата: `2027-01-01`).
> **Примечание:** Pull Request НЕ открывается автоматически без подтверждения владельца.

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

## Чеклист проверки

- [ ] `pytest -m "not integration"` в `marketbase` (см. вывод Orca-терминала)
- [ ] `examples/demo_shop/manage.py check`
- [ ] `ruff check` по изменённым файлам
- [ ] Миграции БД не требуются (обратная совместимость сохранена)
