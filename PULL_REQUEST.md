# Pull Request: `feat/delivery-payments-integrations-phases` (Фазы 1–2 + опциональные улучшения + помощник настройки и деплоя)

## Заголовок (Title)

`feat(integrations): Фазы 1–2 (НПД RU/BY, мульти-продавец, секреты, SubOrder/ShipmentRecord), Prodamus, TG Payments и помощник деплоя /admin/service-setup/`

## Описание (Description)

Реализует **Фазу 1**, **Фазу 2 (мульти-продавец НПД без юрлица)**, **3 практичных опциональных улучшения**, консолидацию аудитов и **суперпользовательский помощник настройки и деплоя сервиса (`/admin/service-setup/`)** в библиотеке **Base Store Layer (BSL)** (`marketbase`). Дата: `2027-01-02`.

> В паре с PR ветки `feat/delivery-payments-integrations-phases` в репозитории `p-artman/artmarket`.

### Что вошло в PR

#### 1. Фаза 1 — MVP для 1 продавца НПД (РФ + Беларусь)
- Расширены DTO `Address` (`pvz_code`, `is_pvz`) и `Parcel` (`declared_value`, `is_fragile`) в `src/market_base/core/types.py`.
- Динамический реестр провайдеров доставки (`src/market_base/delivery/factory.py`), отключение устаревшего `BoxberryProvider` (`deprecated = True`, закрыта сеть ПВЗ `2025-10-01`).
- `CdekProvider` с поддержкой `RU`/`BY`, страхования и хрупких грузов, этикеток, отмены и webhook.
- `RussianPostProvider` (`otpravka-api.pochta.ru` + fallback `tariff.pochta.ru`, `RU`/`BY`).
- `OzonDeliveryProvider` (`api-delivery.ozon.ru`, OAuth 2.0 `client_credentials`, строго режим ПВЗ, `RU`).
- Мульти-шлюзовый реестр оплаты (`src/market_base/payments/factory.py`) с изолированной передачей `config=`.
- `YooKassaProvider` без хардкода ОСНО `tax_system_code=1` (параметризован `tax_mode`: `npd_manual | yookassa_checks | fz54`).
- `RobokassaProvider` (`SHA-256`, компактный JSON-чек «Робочеки СМЗ», проверка `ResultURL` через `hmac.compare_digest`, ответ `OK{InvId}`, `OpStateExt`).
- `AbstractWebhookEventLog`, `BaseWebhookEventLogAdmin`, габариты/хрупкость на `AbstractProduct` и миграция `demo_shop` `0003_*`.

#### 2. Фаза 2 — мульти-продавец НПД без юрлица
- **`src/market_base/core/secrets.py`:** валидация и разрешение ссылок на секреты `env://`, `vault://` и `fernet://` (опциональный `marketbase[crypto]`: `cryptography>=42.0.0`). Хранение plaintext-секретов в БД запрещено.
- **`src/market_base/payments/factory.py`:** поддержка `fernet://` и изолированного разрешения учётных данных через `seller.get_payment_account()`.
- **Абстрактные модели Django (`src/market_base/django_app/models.py`, `admin.py`):**
  - `AbstractSellerPaymentAccount` (`provider`, `merchant_id`, `secret_ref`, `secondary_secret_ref`, `tax_regime`, `inn`, защита `extra_config` от plaintext-секретов);
  - `AbstractSubOrder` (привязка к `Order`, `Seller` и `Warehouse`);
  - `AbstractShipmentRecord` (трек-номер, нормализованный и сырой статус, этикетка, объявленная ценность, хрупкость, `events_json`, `last_synced_at`);
  - конкретные модели/админки и миграция `0004_suborder_shipmentrecord_sellerpaymentaccount.py` в `examples/demo_shop`.
- **Уведомления (`src/market_base/notifications/`):** методы `send_delivery_status()` и `send_seller_dispatch_reminder()` в `ConsoleEmailNotifier` и `DjangoEmailNotifier`.

#### 3. Практичные опциональные улучшения (за флагами)
- **`ProdamusProvider` (`src/market_base/payments/prodamus.py`):** опциональный адаптер зарубежных карт Visa/Mastercard (BY / заграница), выключен по умолчанию (`PRODAMUS_ENABLED=false`), каноническая подпись HMAC-SHA256 `Sign`, разбор webhook.
- **Нативные `Telegram Payments` (`src/market_base/messengers/telegram.py`):** `send_invoice()`, `answer_pre_checkout_query()`, `parse_successful_payment()` за флагом `TELEGRAM_NATIVE_PAYMENTS_ENABLED=false` (основной путь остаётся WebApp).
- **Координаты ПВЗ (`lat`/`lon`):** добавлены во все провайдеры доставки (`cdek`, `russian_post`, `ozon_delivery`, `fake`) для интерактивной Web-карты Leaflet/OpenStreetMap.

#### 4. Помощник настройки и деплоя сервиса (`/admin/service-setup/`)
- Новые модули `src/market_base/django_app/service_tools.py`, `service_admin.py` и шаблон `templates/admin/market_base/service_setup.html`, подключаемые через `install_db_admin()`.
- Доступ строго для активных суперпользователей (`302` аноним, `403` обычный staff, `@csrf_protect`).
- 10 секций настроек (домен/Django/БД, Telegram, MAX, YooKassa, Robokassa, Prodamus, СДЭК/карта ПВЗ, Почта России, Ozon Delivery, SMTP).
- Маскирование и вырезание секретов в HTML, логах, ошибках проверок и скачиваемом шаблоне `.env`; пустое поле пароля не затирает сохранённый секрет; атомарная запись `.env` с бэкапом и правами `0600` (на POSIX); защита от CRLF/NUL-инъекции; опциональная генерация ключа Fernet и зашифрованный `service-secrets.vault.json`.
- 11 индивидуальных проверок сервисов + «Проверить все сервисы» (`django_deploy`, `database`, `telegram`, `max`, `yookassa`, `robokassa`, `prodamus`, `cdek`, `russian_post`, `ozon_delivery`, `email`).
- Действия деплоя (`migrate`, `collectstatic`), генерация URL входящих webhook, регистрация Telegram webhook (строго HTTPS) и безопасный перезапуск через `restart_service_callback`, `MARKETBASE_WSGI_RELOAD_FILE` или белый список `MARKETBASE_SERVICE_RESTART_CMD` (`shell=False`).
- Корневые скрипты запуска по образцу `wb-sales-helper/run.bat`: `setup_assistant.bat` (Windows), `setup_assistant.sh` (Linux/macOS) и `run_setup_assistant.py` (автопоиск `.venv`, порт `8092`, флаги `--port`, `--page`, `--auto-migrate`, `--no-browser`, `--check-only`).

#### 5. Аудиты, OpenSpec и документация
- Все аудиты перенесены в `docs/audits/` (EN) и `docs/ru/audits/` (RU) с двуязычными индексами `README.md`; обновлены перекрёстные ссылки.
- Добавлен пакет `openspec/changes/delivery-payments-integrations-phases/` (`proposal.md`, `design.md`, `tasks.md`, 5 delta-спецификаций).
- Обновлены `openspec/spec-map.json`, спецификации всех затронутых доменов и двуязычные руководства `docs/database-management-and-migration-guide.md` / `docs/ru/database-management-and-migration-guide.md`.

### Отложено на Фазу 3 (требуется ИП/ООО и B2B-договоры)
- `TBankKassaProvider`, `YandexDeliveryProvider` (и удаление `BoxberryProvider`), `DpdProvider`, `MonetaSplitProvider`, `TochkaNominalAdapter`, `CloudPaymentsProvider`, `PayKeeperProvider`, прямой банковский `SbpDirectProvider`.

### Результаты проверки (в видимом терминале Orca `Verify marketbase v3`, `2027-01-02`)

- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=73/73 | public_funcs=85 | public_classes=117 | public_methods=223 | delta_specs=5`
- [x] `pytest -m "not integration"` — `168 passed, 2 deselected in 10.92s` (0 ошибок, 0 предупреждений)
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] `ruff check --select E,F --ignore E501 src tests examples run_setup_assistant.py` — `All checks passed!`
- [x] `python run_setup_assistant.py --check-only --no-browser` — `Check OK` (`http://127.0.0.1:8092/admin/service-setup/`)
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 36 files`
