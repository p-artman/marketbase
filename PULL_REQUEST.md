# Pull Request: `feat/phase3-ie-llc-integrations` (Фаза 3: программная база для ИП/ООО)

## Заголовок (Title)

`feat(integrations): Фаза 3 — Т-Касса (Мультирасчёты/54-ФЗ), агентские чеки ЮKassa, Яндекс Доставка B2B и удаление Boxberry`

## Описание (Description)

Реализует **программный фундамент Фазы 3 (режим ИП/ООО)** из спецификации `artmarket/docs/ru/integrations-implementation-spec.md` в библиотеке **Base Store Layer (BSL)** (`marketbase`), **полностью сохраняя дефолты Фаз 1–2 для самозанятых (НПД)** (`SeparatePaymentsRouting`, `NpdReceiptStrategy`, `DEFAULT_ENABLED_DELIVERY_PROVIDERS = ('cdek', 'russian_post', 'ozon_delivery')`). Дата: `2027-01-02`.

> **Парная ветка в `artmarket`:** `feat/phase3-ie-llc-integrations` (PR на GitHub намеренно не открыт — ожидает подтверждения владельца).

### Что вошло в PR

#### 1. `TBankKassaProvider` (Т-Касса / EACQ v2)
- Новый модуль `src/market_base/payments/tbank.py` (зарегистрирован как `tbank`, алиас `tinkoff` в `payments/factory.py`, реэкспорт в `payments/__init__.py`).
- Поддерживает `Init` (прямые платежи, СБП, **Мультирасчёты** `Shops`, агентские чеки 54-ФЗ `Receipt`), `GetState`, `GetQr` (СБП QR/NSPK), `Cancel`/возвраты.
- Точная подпись и проверка `Token` (SHA-256 по отсортированным корневым скалярным параметрам + `Password`, булевы значения в нижнем регистре, с исключением `Token`, `None` и вложенных словарей/списков `DATA`, `Receipt`, `Shops`).
- Таблица `resolve_tbank_tax` с поддержкой ставок УСН (`vat5`, `vat7`, `vat105`, `vat107`), НДС 2026+ (`vat22`, `vat122`) и кодов ЮKassa `1..12`.
- Входящие вебхуки возвращают `ack_body='OK'`, `ack_content_type='text/plain'`; поддельный `Token` вызывает `WebhookVerificationError`.
- Добавлена ветка `provider='tbank'` в `AbstractSellerPaymentAccount.build_provider_config()` (только ссылки на секреты `env://`, `vault://`, `fernet://`).

#### 2. ЮKassa Split / агентские чеки 54-ФЗ
- В `src/market_base/payments/receipts.py` добавлены `VALID_AGENT_TYPES` и frozen `SupplierInfo` (валидация ИНН, обязательность `agent_type` при наличии данных поставщика, `to_yookassa_dict()`, `to_tbank_dict()`).
- Расширены `Fz54ReceiptStrategy.build(..., agent_type=..., supplier_info=...)`, `YooKassaProvider` (`platform_fee_amount` на `SplitTransfer`, передача `agent_type` и `supplier`) и `SplitPaymentsRouting` (`agency_mode`, `agent_type`, `platform_tax_regime`, `TBANK_MULTICALC_ENABLED` / `YOOKASSA_SPLIT_PAYMENTS_ENABLED`).
- `OrderSellerPart` в `splitting.py` расширен опциональными полями `seller_phone`, `agent_type`, `supplier_info`, `tbank_shop_code`.
- `SeparatePaymentsRouting` и `NpdReceiptStrategy` (без блока `receipt`) остаются поведением по умолчанию для НПД.

#### 3. `YandexDeliveryProvider` (Яндекс Доставка ПВЗ / NDD B2B API)
- Новый модуль `src/market_base/delivery/yandex_delivery.py` и исключение `DeliveryWebhookVerificationError` в `delivery/protocol.py`.
- Поддерживает prod (`https://b2b-authproxy.taxi.yandex.net/api/b2b/platform/`) и sandbox (`https://b2b.taxi.tst.yandex.net/api/b2b/platform/`) с Bearer OAuth-авторизацией и ограничением направления `RU`.
- Реализованы `pickup-points/list` (с offline `YD_*` fallback и float `lat`/`lon`), `offers/create`, `offers/confirm`, `request/info`, `request/cancel`, `request/generate-labels` и проверка/разбор вебхука `ORDER_STATUS_UPDATED` (shared secret, Bearer, HS256 JWT, HMAC-SHA256).
- Зарегистрирован как `yandex_delivery` (алиасы `yandex`, `yandex-delivery`, `ya_delivery`) с меткой `Яндекс Доставка (ИП/ООО)`.

#### 4. Чистое удаление устаревшего `BoxberryProvider` (закрыт `2025-10-01`)
- Удалён файл `src/market_base/delivery/boxberry.py`, очищены `delivery/factory.py` и `delivery/__init__.py` (`get_available_providers(include_deprecated=True)` не содержит `boxberry`, `get_delivery_provider('boxberry')` вызывает `ValueError`).
- Исторические миграции `examples/demo_shop/shop/migrations/0001..0004` не изменены — добавлена прямая миграция `0005_alter_warehouse_supported_providers.py`.

#### 5. `/admin/service-setup/`, тесты, OpenSpec и документация
- `SERVICE_SECTIONS` расширен с 10 до 12 секций (`tbank` и `yandex_delivery` с явным указанием замены Boxberry), добавлены маскируемые проверки и webhook URL (`/api/webhooks/payment/tbank/`, `/api/webhooks/delivery/yandex_delivery/`).
- Добавлены `tests/unit/test_tbank_unit.py` и `tests/unit/test_yandex_delivery_unit.py`; обновлены `tests/unit/test_delivery_unit.py`, `tests/test_delivery.py` и `tests/unit/test_service_setup_unit.py`.
- Обновлены `openspec/spec-map.json`, спецификации доменов и добавлен пакет `openspec/changes/phase3-ie-llc-integrations/`.
- Обновлены двуязычные документы (`docs/legal-and-yookassa-guide.md`, `docs/countries/ru/legal.md`, `docs/countries/README.md` и RU-зеркала).

### Ограничения для боевой эксплуатации
- Для реальных платежей Т-Кассы, сплит-оплат ЮKassa и отправлений Яндекс Доставки B2B требуются действующие договоры ИП/ООО и добавление боевых ключей через `.env` / vault.
- В текущем PR намеренно оставлены вне скоупа `DpdProvider`, `MonetaSplitProvider`, `TochkaNominalAdapter`, `CloudPaymentsProvider`, `PayKeeperProvider` и прямой банковский `SbpDirectProvider`.

### Результаты проверки (видимый терминал Orca `Verify marketbase phase3`, `2027-01-02`)

- [x] `pytest -m "not integration"` — `180 passed, 2 deselected in 10.81s` (0 ошибок, 0 предупреждений)
- [x] `ruff check --select E,F --ignore E501 src tests examples run_setup_assistant.py` — `All checks passed!`
- [x] `ruff check src/market_base/payments/tbank.py src/market_base/delivery/yandex_delivery.py tests/unit/test_tbank_unit.py tests/unit/test_yandex_delivery_unit.py` — `All checks passed!`
- [x] `scripts/verify_sdd_tdd.py --all` — `OpenSpec validation: OK | domains=8 | modules=74/74 | public_funcs=88 | public_classes=122 | public_methods=243 | delta_specs=8` (`180 passed, 2 deselected in 11.16s`)
- [x] `python examples/demo_shop/manage.py check` — `System check identified no issues (0 silenced).`
- [x] `python examples/demo_shop/manage.py makemigrations --check --dry-run` — `No changes detected`
- [x] Проверка относительных ссылок Markdown — `LINKS OK: 56 files`
