# Pull Request: `feat/delivery-payments-integrations-phases` (Фаза 1)

## Заголовок (Title)

`feat(integrations): Фаза 1 — доставка (СДЭК RU/BY, Почта России, Ozon) и оплаты (реестр шлюзов, Robokassa СМЗ, YooKassa tax_mode)`

## Описание (Description)

Реализует **Фазу 1** из `artmarket/docs/ru/integrations-implementation-spec.md` в переиспользуемой базовой библиотеке **Base Store Layer (BSL)** (`marketbase`). Дата: `2027-01-02`.

### Мотивация

Подготовка платформы к продажам для 1 самозанятого продавца (НПД, 422-ФЗ) с доставкой по РФ и Беларуси, автоматизацией чеков НПД через «Робочеки СМЗ» (Robokassa), отказом от закрытой сети ПВЗ Boxberry и усилением безопасности платёжных вебхуков.

### Основные изменения по модулям

- **Базовые DTO (`src/market_base/core/types.py`)**:
  - Расширен `Address` полями `pvz_code` и `is_pvz`.
  - Расширен `Parcel` полями `declared_value` (нормализация в `Decimal`) и `is_fragile`.
- **Протокол доставки, реестр и провайдеры (`src/market_base/delivery/`)**:
  - Добавлен `DeliveryWebhookEvent` и расширен протокол `DeliveryProvider` (`supported_countries`, `get_label`, `cancel_shipment`, `parse_webhook`, параметр `country_code`).
  - `factory.py` переведён на динамический реестр (`register_delivery_provider`, `unregister_delivery_provider`, `get_enabled_delivery_providers`, `get_delivery_provider_override`, `DEFAULT_ENABLED_DELIVERY_PROVIDERS = ('cdek', 'russian_post', 'ozon_delivery')`).
  - `BoxberryProvider` помечен как `deprecated = True` и исключён из списка активных провайдеров по умолчанию (сеть ПВЗ закрыта `2025-10-01`).
  - `FivePostProvider` и `FakeDeliveryProvider` адаптированы под обновлённый протокол (в `FakeDeliveryProvider` добавлены города и ПВЗ Беларуси `BY`).
  - `CdekProvider` доработан для `RU`/`BY`: снят хардкод `'RU'` в `autocomplete_cities`, `get_pickup_points` (без обращения к РФ-only `pvzlist` для `BY`), `calculate_rates`, `create_shipment` (`delivery_point`, услуги `INSURANCE` и `FRAGILE_CARGO`), добавлены `get_label`, `cancel_shipment`, `parse_webhook`.
  - Добавлен `RussianPostProvider` (`russian_post.py`): расчёт через `otpravka-api.pochta.ru` с fallback на публичный `tariff.pochta.ru`, направление `RU` и `RU -> BY` (код страны `112`), объявленная ценность, отметка «Осторожно / Хрупкое», поиск ОПС, создание отправления в backlog (ШПИ), PDF-формы `f7pdf` / `f103pdf`, отмена, трекинг и вебхуки.
  - Добавлен `OzonDeliveryProvider` (`ozon_delivery.py`): только РФ, OAuth 2.0 `client_credentials` с потокобезопасным кэшем и повтором при `401`, проверка доступности ПВЗ (`/v1/delivery-point/check-availability`), строгий режим только ПВЗ без аккаунта Ozon, габариты в мм, создание отправления, этикетки, отмена, трекинг и вебхуки.
- **Протокол оплаты, реестр и провайдеры (`src/market_base/payments/`)**:
  - Добавлен `SplitTransfer`, расширены `PaymentCreateResult`, `WebhookEvent` (`provider`, `event_id`, `signature_verified`, `ack_body`, `ack_content_type`) и `PaymentProvider` (`verify_webhook`, `refund`).
  - `factory.py` переведён на мульти-шлюзовый реестр с одновременной поддержкой `yookassa`, `robokassa` и `fake` и изолированной передачей `config` без мутации глобального `Configuration`.
  - В `YooKassaProvider` убран хардкод ОСНО `tax_system_code=1`: добавлена параметризация `tax_mode` (`npd_manual | yookassa_checks | fz54`), поддержка алиаса `YOOKASSA_WEBHOOK_CHECK_IP`, `verify_webhook()`, `refund()` и `payment_method_hint='sbp'`.
  - Добавлен `RobokassaProvider` (`robokassa.py`): подпись `SHA-256` (`SignatureValue`), компактный JSON-чек **«Робочеки СМЗ»**, проверка `ResultURL` по `Password#2` через `hmac.compare_digest` (с опциональным фильтром IP), строгий ответ `OK{InvId}` (`text/plain`), опрос статуса `OpStateExt` (XML).
  - В `SeparatePaymentsRouting` добавлен проброс позиций (`receipt_items`) для «Робочеков СМЗ» при сохранении отказа от чеков 54-ФЗ в ЮKassa для продавцов на НПД.
- **Абстрактные модели Django и демо-магазин (`src/market_base/django_app/`, `examples/demo_shop/`)**:
  - В `AbstractProduct` добавлены `length_mm`, `width_mm`, `height_mm`, `is_fragile`; в `AbstractOrder` и `AbstractOrderPayment` — `payment_provider`.
  - Добавлены `AbstractWebhookEventLog` и `BaseWebhookEventLogAdmin`.
  - Значения по умолчанию в `AbstractWarehouse` / `AbstractProduct` переведены на `get_enabled_delivery_providers()`.
  - Добавлена миграция `examples/demo_shop/shop/migrations/0003_*`.
- **OpenSpec 1.x и тесты**:
  - Обновлены `openspec/spec-map.json` и спецификации `core-tax`, `delivery`, `payments`, `django-app`.
  - Обновлён `tests/test_delivery.py`; добавлены offline unit-тесты `test_cdek_belarus_unit.py`, `test_russian_post_unit.py`, `test_ozon_delivery_unit.py`, `test_robokassa_unit.py`.

### Чеклист проверки (`2027-01-02`)

- [x] `python scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=69/69`, `152 passed, 2 deselected`, 0 ошибок, 0 предупреждений
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] `ruff check --select E,F --ignore E501` — `All checks passed!`
