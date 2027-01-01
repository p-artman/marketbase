# PR: feat(payments): add multi-seller support, Russian tax regimes (422-FZ/54-FZ, up to date for 2027), receipt strategies, payment routing, and YooKassaProvider fixes

## Мотивация

Библиотеке `marketbase` требовалась чистая поддержка нескольких продавцов с различными налоговыми режимами РФ (включая сценарий 1-го этапа — один продавец-самозанятый на НПД — работающий из коробки без лишних настроек), корректное разграничение чеков НПД и 54-ФЗ (включая актуальные на 2027 год ставки НДС: введённые с 1 января 2026 г. 22%/22/122 и УСН 5%/7%), отказ от подставных контактов покупателя, а также исправление уязвимостей и глобального состояния в `YooKassaProvider`.

---

## Что сделано по модулям

### Часть 1. Продавцы и налоговые режимы (`market_base.core.tax`, `market_base.django_app.models`)
- Добавлен enum `TaxRegime` (`NPD`, `OSN`, `USN_INCOME`, `USN_INCOME_EXPENSE`, `ESHN`, `PATENT`) с официальным маппингом `tax_system_code` ЮKassa (`NPD -> None`, `OSN -> 1`, `USN_INCOME -> 2`, `USN_INCOME_EXPENSE -> 3`, `ESHN -> 5`, `PATENT -> 6`).
- Добавлены `SellerType`, `BuyerType`, `PaymentSubjectType`, `VatRate` и конфигурируемая таблица `DEFAULT_YOOKASSA_VAT_CODES` (коды `1..12`, актуальные на 2027 год, включая УСН 5%/7%/5/105/7/107 и ставки 22%/22/122 с 1 января 2026 г.).
- Реализована валидация ИНН по контрольным суммам (`validate_inn`: 10 цифр для юрлиц, 12 цифр для физлиц/ИП/самозанятых) и проверка типа покупателя для НПД (`validate_buyer_for_tax_regime`).
- Добавлена абстрактная модель `AbstractSeller` (название, тип, ИНН с проверкой, `tax_regime`, ставка НДС по умолчанию, `is_active`, `email`, `yookassa_shop_id`, `yookassa_secret_env_var` / `yookassa_secret_ref` / `yookassa_account_id` — секретный ключ в БД открытым текстом не хранится).
- В `AbstractProduct` добавлены `vat_rate`, `payment_subject` (`commodity`/`service`/`job`), `get_seller()`, `get_effective_vat_rate()`, флаги 422-ФЗ (`is_excisable`, `requires_marking`, `is_resale`) и проверка в `clean()`/`save()`.
- В `AbstractOrderItem` добавлен неизменяемый снимок продавца на момент покупки (`seller_id`, `seller_name`, `seller_inn`, `tax_regime`, `vat_rate`, `payment_subject`).
- Исправлена ленивая загрузка экспортов в `market_base/django_app/__init__.py` (PEP 562 `__getattr__`) для полной совместимости с Django 6 `INSTALLED_APPS`.

### Часть 2. Разбиение заказа по продавцам (`market_base.payments.splitting`, `market_base.django_app.models`)
- Добавлены абстрактные модели `AbstractOrderPayment` (алиас `AbstractSellerSubOrder`) и `AbstractNpdIncomeRecord`, а также базовые классы админки (`BaseSellerAdmin`, `BaseWarehouseAdmin`, `BaseOrderPaymentInline`, `BaseNpdIncomeRecordAdmin`).
- В `AbstractOrder` добавлены статусы `partially_paid`, `partially_refunded`, `refunded`, поле `buyer_type` и метод `recalculate_status_from_parts()`.
- Реализован сервис `split_order_by_seller(order)`:
  - разбиение заказа по продавцам (включая гладкий 1-этапный сценарий с одним продавцом НПД);
  - распределение доставки по настраиваемому правилу (`proportional` с точным `Decimal`-округлением без потери копеек, `warehouse_seller` целиком на продавца склада отгрузки, а при разных складах — отдельный расчёт доставки через `DeliveryProvider`);
  - расчёт агрегированного статуса заказа (`paid` только при оплате всех частей, `partially_paid`, пошаговые отмены и возвраты через `cancel_order_part` / `refund_order_part`).

### Часть 3. Стратегии чеков (`market_base.payments.receipts`)
- Протокол `ReceiptStrategy`.
- `NpdReceiptStrategy`: не передаёт `receipt` в ЮKassa (`build()` -> `None`); после `payment.succeeded` формирует запись дохода НПД (наименование, полная сумма до комиссии, тип покупателя `individual`) через `NpdIncomeRegistrar`. Реализованы `ManualNpdRegistrar` (запись в админку + уведомление продавцу через `EmailNotifier`, аннулирование при возврате) и заглушка `MoyNalogStubRegistrar`.
- `Fz54ReceiptStrategy` для ИП/ООО: `tax_system_code` из режима продавца, конфигурируемый `vat_code` 1..12, `payment_subject` по товарам, отдельная позиция доставки (`payment_subject="service"`, `payment_mode="full_payment"`), строгая проверка равенства суммы позиций и суммы платежа ДО обращения к API (`ReceiptAmountMismatchError`).
- Полностью убраны подстановки фейковых контактов (`user_{id}@telegram.local`, `+70000000000`, `SELF_EMPLOYED_EMAIL`/`SELF_EMPLOYED_PHONE`); при отсутствии реального email/телефона для чека 54-ФЗ выбрасывается `ReceiptValidationError`.

### Часть 4. Маршрутизация платежей (`market_base.payments.routing`, `market_base.payments.factory`)
- Протокол `PaymentRouting` и фабрика `get_payment_routing()`.
- Вариант A (по умолчанию): `SeparatePaymentsRouting` — отдельный платёж на каждого продавца в его магазине ЮKassa + упорядоченные ссылки и клавиатуры для Telegram и MAX (`build_messenger_keyboard`).
- Вариант B (выключен по умолчанию): `SplitPaymentsRouting` — единый платёж `POST /v3/payments` с `transfers` и отдельные чеки `POST /v3/receipts` с `on_behalf_of` (лимит 50 чеков); включается флагом `YOOKASSA_SPLIT_PAYMENTS_ENABLED`, задокументированы требования договора ИП/ООО и 422-ФЗ, а также Вариант C (Безопасная сделка + выплаты).
- `get_payment_provider(seller=None)` кэширует провайдеры по `shop_id` и сохраняет 100% обратную совместимость без аргументов (`YOOMONEY_*`) и через адаптеры `src/bsl_payments/`.

### Часть 5. Исправления `YooKassaProvider` (`market_base.payments.yookassa`)
- Изоляция учётных данных магазинов: `Configuration.account_id`/`secret_key` не перезаписываются в `__init__` и выставляются только на время вызова SDK под `threading.RLock()`.
- Детерминированный ключ идемпотентности `f"{order_id}:{part_id}:{attempt}"` (`build_idempotency_key`).
- `parse_webhook` не доверяет телу запроса: перезапрашивает платёж/возврат через `get_status` / `get_refund_status`, сверяет статус, сумму, валюту и `metadata.order_id`, поддерживает опциональную проверку IP по официальным сетям ЮKassa (`YOOKASSA_WEBHOOK_IP_NETWORKS`).
- Поддержка событий `payment.succeeded`, `payment.waiting_for_capture`, `payment.canceled` (с `cancellation_details`) и `refund.succeeded`.
- Удалён дефолт `return_url = "https://t.me/"` — без заданного `PAYMENT_RETURN_URL` / `default_return_url` инициализация выбрасывает `ValueError`.
- Проверена кодировка UTF-8 и кириллица в `models.py` и `yookassa.py` (добавлены тесты против мойибаке).

### Часть 6. Пример, документация, миграции и аудит каналов
- Обновлён `examples/demo_shop`: модели `Seller`, `Warehouse`, `OrderPayment`, `NpdIncomeRecord`, связь `Product.seller`, команда `manage.py seed_demo` (2 продавца: НПД + ИП УСН), админка и миграция `shop/migrations/0001_initial.py`.
- Обновлён `README.md`: исправлена формулировка про 54-ФЗ для самозанятых, добавлены раздел «Несколько продавцов и налоговые режимы», таблицы `TaxRegime` и `vat_code` (актуальные на 2027 год), описание вариантов маршрутизации A/B/C и 422-ФЗ.
- Создан подробный гайд [`docs/legal-and-yookassa-guide.md`](docs/legal-and-yookassa-guide.md) (актуально на 2027 год): подключение боевой ЮKassa, автоматизация чеков «Мой налог», обзор законодательства РФ (54-ФЗ, порог НДС на УСН 20 млн ₽, 422-ФЗ, 152-ФЗ, ЗоЗПП и ПП РФ № 2463 с учётом КС РФ № 7-П и реестров Росаккредитации, 38-ФЗ по рекламе в Telegram с 01.01.2027) и аудит готовности каналов.

---

## Аудит готовности каналов: Сайт / MAX / Telegram

Полный аудит зафиксирован в [`docs/legal-and-yookassa-guide.md`](docs/legal-and-yookassa-guide.md#блок-в-аудит-готовности-каналов-продаж-сайт-web-max-и-telegram):

- **Сайт (Web):**
  - *Готово:* ядро `marketbase` (1 продавец НПД из коробки и расширение на N продавцов, `SeparatePaymentsRouting`, `ManualNpdRegistrar`, валидация контактов без фейков, верифицированные вебхуки ЮKassa, `partially_paid`/`paid`/возвраты, `src/bsl_payments/`).
  - *Нужно в `artmarket` до релиза:* перевести `create_order` с передачи `receipt_items` (сейчас формирует чек 54-ФЗ для НПД и умножает цену на количество) на `split_order_by_seller` + `SeparatePaymentsRouting`; убрать fallback `https://t.me/`; обновить `yookassa_webhook` (HTTP 403 при `WebhookVerificationError`, `waiting_for_capture`, `refund.succeeded`); убрать атрибут `checked` у чекбокса ПДн в `cart.html`; добавить Публичную оферту и реквизиты продавца; выполнить ручные настройки релиза (хостинг РФ, уведомление РКН, боевой магазин ЮKassa + подтверждение в «Мой налог»).
- **MAX Messenger:**
  - *Готово:* `MaxPlatform` (сертификаты Минцифры, `initData`), генерация последовательных `link`-кнопок `build_messenger_keyboard('max')`, общий Django WebApp checkout.
  - *Нужно в `artmarket` до релиза:* перевести `max_app.py` с long-polling на HTTPS webhook (`POST /subscriptions`), добавить отправку кнопок последовательной оплаты частей в чат MAX и ссылки на оферту/политику ПДн в `bot_started`, плюс общие правки чекаута.
- **Telegram (Bot + Mini App):**
  - *Готово:* `TelegramPlatform` (HMAC-SHA256 `initData`), `build_messenger_keyboard('telegram')`, запуск Mini App и общий WebApp checkout.
  - *Нужно в `artmarket` до релиза:* убрать/отключить в проде тестовые команды `/testpay` с `test_{user_id}@example.com` и `https://t.me/`, добавить отправку кнопок последовательной оплаты и статусов частей в чат, оценить подачу уведомления в РКН о трансграничной передаче ПДн (специфика серверов Telegram), минимизировать ПДн в текстах сообщений и добавить ссылки на оферту/политику ПДн в `/start`.

---

## Результаты проверок и тестов

- `uv run pytest -v`: **44 passed, 2 skipped** (интеграционные тесты `test_cdek_live_sandbox` и `test_yookassa_live_sandbox` корректно пропускаются без переменных окружения).
- `examples/demo_shop`:
  - `manage.py makemigrations shop` -> создана `shop/migrations/0001_initial.py`;
  - `manage.py migrate` -> все миграции применяются чисто;
  - `manage.py seed_demo` -> `Demo catalog seeded: sellers=2, products=3`;
  - `manage.py check` -> `System check identified no issues (0 silenced).`;
  - `manage.py makemigrations --check --dry-run` -> `No changes detected`.
- `src/bsl_payments/` и `src/bsl_core/`: проверены тестом `test_bsl_payments_and_bsl_core_backwards_compatibility`.

## Чеклист проверки
- [x] Секреты, токены, пароли и локальные БД не попадают в репозиторий
- [x] Полная обратная совместимость `src/bsl_payments/` и `src/bsl_core/`
- [x] Сценарий 1-го этапа (1 продавец НПД) и мульти-продавцовый сценарий покрыты тестами
- [x] `SplitPaymentsRouting` выключена по умолчанию и покрыта тестами на моках
- [x] Обновлены `README.md`, `docs/legal-and-yookassa-guide.md`, `examples/demo_shop` и `PULL_REQUEST.md`
