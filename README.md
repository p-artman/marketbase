# MarketBase — Base Store Layer (BSL)

> **Base Store Layer (BSL): core framework, provider abstractions, and backend engine for omnichannel marketplace platforms**

`marketbase` is an extensible foundation library for building custom online stores and marketplace bots (Web, Telegram Mini Apps, MAX Messenger). It provides multi-seller order splitting, Russian tax regime & receipt strategies (422-FZ NPD without 54-FZ + My Tax income tracking; 54-FZ for IE/LLC with up-to-date 2027 VAT rates), YooKassa payment provider & routing, CDEK / Boxberry / 5Post delivery adapters, reusable Django abstract models, and notification services. The `bsl_*` compatibility shim packages (`bsl_core`, `bsl_delivery`, `bsl_messengers`, `bsl_notifications`, `bsl_payments`) stand for **Base Store Layer** and re-export canonical `market_base.*` modules for backwards compatibility.

> **Важное руководство перед боевым запуском:** см. [docs/legal-and-yookassa-guide.md](docs/legal-and-yookassa-guide.md) — пошаговое подключение боевой ЮKassa и чеков самозанятого («Мой налог»), обзор требований законодательства РФ (54-ФЗ, 422-ФЗ, 152-ФЗ, ЗоЗПП, ПП РФ № 2463, 38-ФЗ) и подробный аудит готовности каналов **Сайт / MAX / Telegram**.

---

## What is BSL actually?

- **Base Store Layer** *(основное официальное значение — базовый слой онлайн-магазина)*
- **Busy Seller Lab** *(для занятых продавцов и мастеров, которым нужен готовый инструмент без рутины)*
- **Base Shop Library** *(переиспользуемая библиотека-конструктор для витрин)*
- **Business Store Launchpad** *(стартовая площадка для быстрого запуска магазина на сайте и в мессенджерах)*
- **Boutique Seller Lab** *(для авторских и камерных магазинов вроде ArtMarket)*

---

## 📦 Architecture & Modules

- **`market_base.core`**: Universal DTOs (`Money`, `Address`, `Parcel`), `TaxRegime` enum, up-to-date 2027 YooKassa `VatRate` / `DEFAULT_YOOKASSA_VAT_CODES`, `SellerType`, `BuyerType`, `PaymentSubjectType`, and Russian 10/12-digit INN checksum validator (`validate_inn`).
- **`market_base.payments`**:
  - `PaymentProvider` protocol & `build_idempotency_key(order_id, part_id, attempt)`
  - `YooKassaProvider`: multi-shop isolated YooKassa SDK integration (lock-protected credentials, mandatory `PAYMENT_RETURN_URL`, deterministic idempotency keys, API re-verified webhooks with optional official YooKassa IP check, `payment.waiting_for_capture` / `payment.canceled` / `refund.succeeded`, `POST /v3/payments` `transfers` & `POST /v3/receipts` `on_behalf_of`)
  - Receipt strategies (`ReceiptStrategy`):
    - `NpdReceiptStrategy` + `ManualNpdRegistrar` / `MoyNalogStubRegistrar` — **no 54-FZ receipt sent to YooKassa** for self-employed (NPD); records full gross income for «Мой налог» on `payment.succeeded` and marks annulment on refund
    - `Fz54ReceiptStrategy` — 54-FZ fiscal receipts for IE and LLC with `tax_system_code`, configurable `vat_code` (1..12, up to date for 2027), strict sum verification before API calls, and **real customer contacts only** (no placeholder email/phone fallbacks)
  - Order splitting (`split_order_by_seller`, `compute_order_status_from_parts`, `cancel_order_part`, `refund_order_part`)
  - Payment routing (`PaymentRouting`):
    - `SeparatePaymentsRouting` (**default**, Variant A — one payment per seller)
    - `SplitPaymentsRouting` (**disabled by default**, Variant B — YooKassa `transfers` + `POST /v3/receipts` `on_behalf_of` for IE/LLC platforms)
  - `FakePaymentProvider`: in-memory provider with idempotency deduplication, refunds, receipts, and webhook checks
  - Per-seller cached factory (`get_payment_provider(seller=None)`, `set_payment_provider()`)
- **`market_base.delivery`**:
  - `DeliveryProvider` protocol, `CdekProvider`, `BoxberryProvider`, `FivePostProvider`, `FakeDeliveryProvider`, `DispatchSchedule`
- **`market_base.messengers`**:
  - `MessengerPlatform` protocol, `TelegramPlatform`, `MaxPlatform` (with Ministry of Digital Development trusted root TLS certificates)
- **`market_base.notifications`**:
  - `EmailNotifier` protocol & `OrderEmailPayload`, `DjangoEmailNotifier`, `ConsoleEmailNotifier`
- **`market_base.django_app`**:
  - Abstract models: `AbstractSeller`, `AbstractWarehouse`, `AbstractCategory`, `AbstractProduct`, `AbstractOrder`, `AbstractOrderItem`, `AbstractOrderPayment` (`AbstractSellerSubOrder`), `AbstractNpdIncomeRecord`, `AbstractMessengerCart`
  - `BaseCart`, Base ModelAdmin classes (`BaseSellerAdmin`, `BaseProductAdmin`, `BaseOrderAdmin`, `BaseOrderPaymentInline`, `BaseNpdIncomeRecordAdmin`, etc.), reusable views
- **Backwards-compatible Base Store Layer (BSL) shims**: `src/bsl_core/`, `src/bsl_payments/`, `src/bsl_delivery/`, `src/bsl_messengers/`, `src/bsl_notifications/` (thin re-exports of `market_base.*`)

---

## 👥 Несколько продавцов и налоговые режимы

### Фокус 1-го этапа и масштабирование
На первом этапе площадка может работать с **одним продавцом — самозанятым на НПД**: сценарий работает из коробки без лишних шагов (`split_order_by_seller` возвращает 1 часть на 100% суммы, `SeparatePaymentsRouting` выдаёт одну ссылку на оплату без блока 54-ФЗ, а `ManualNpdRegistrar` фиксирует задачу на регистрацию дохода до подключения авточеков ЮKassa). По мере роста можно добавлять других самозанятых, ИП и ООО без переписывания архитектуры.

### Юридическое ограничение 422-ФЗ и три варианта маршрутизации платежей

> **Предупреждение (422-ФЗ):** самозанятый (плательщик НПД) **не вправе** перепродавать чужие товары, выступать агентом и принимать на свой счёт деньги за других продавцов в одном платеже. Поэтому **владелец площадки-самозанятый может использовать только `SeparatePaymentsRouting`**. Принимать единый платёж за нескольких продавцов вправе только площадка в статусе **ИП или ООО** по отдельному договору с ЮKassa.

1. **Вариант A — Отдельный платёж на каждого продавца (`SeparatePaymentsRouting`, основной, включён по умолчанию):**
   - Корзина разбивается по продавцам; для каждой части создаётся отдельный платёж в магазине ЮKassa этого продавца.
   - Не требует отдельного договора площадки с ЮKassa, рекомендуется для старта.
   - Для Telegram и MAX возвращает упорядоченные кнопки последовательной оплаты (`PaymentRoutingResult.build_messenger_keyboard(...)`).
2. **Вариант B — Сплитование платежей ЮKassa (`SplitPaymentsRouting`, выключен по умолчанию, заготовка на будущее):**
   - Один платёж покупателя (`POST /v3/payments` с `transfers`) и отдельные чеки по каждому получателю (`POST /v3/receipts` с `on_behalf_of`, до 50 чеков на платёж).
   - **Переход в будущем:** если владелец площадки перейдёт на **ИП или ООО** и заключит договор сплитования с ЮKassa, можно переключить приоритет (`YOOKASSA_SPLIT_PAYMENTS_ENABLED=true`, `PAYMENT_ROUTING_MODE=split`), оставив `SeparatePaymentsRouting` запасным. Перед переходом уточните условия договора у менеджера ЮKassa (включая допустимость самозанятых в роли получателей).
3. **Вариант C — «Безопасная сделка + выплаты» (архитектурная опция на будущее):**
   - Требует статуса ИП/ООО и отдельного соглашения с ЮKassa; условия вариантов B и C (включая участие самозанятых в роли получателей) уточняются у менеджера ЮKassa.

### Таблица налоговых режимов (`TaxRegime`) и формирования чеков

| `TaxRegime` | Описание | `tax_system_code` (ЮKassa) | Как формируется чек |
|---|---|---|---|
| `NPD` | Самозанятый (НПД, 422-ФЗ) | `None` (чек 54-ФЗ **не передаётся**) | Блок `receipt` в ЮKassa не отправляется. После `payment.succeeded` вызывается `NpdIncomeRegistrar` (полная сумма до комиссии, покупатель — физлицо); в проде рекомендуется услуга ЮKassa «Чеки для самозанятых» / «Мой налог». При возврате чек аннулируется. |
| `OSN` | Общая система (ОСН) | `1` | Чек 54-ФЗ через `Fz54ReceiptStrategy` (реальный email/телефон покупателя, точная сверка суммы). |
| `USN_INCOME` | УСН «Доходы» | `2` | Чек 54-ФЗ через `Fz54ReceiptStrategy` (включая ставки НДС УСН 5%/7% при необходимости). |
| `USN_INCOME_EXPENSE` | УСН «Доходы минус расходы» | `3` | Чек 54-ФЗ через `Fz54ReceiptStrategy`. |
| `ESHN` | ЕСХН | `5` | Чек 54-ФЗ через `Fz54ReceiptStrategy`. |
| `PATENT` | ПСН (Патент) | `6` | Чек 54-ФЗ через `Fz54ReceiptStrategy`. |

*(Код `4` в API ЮKassa — устаревший ЕНВД, не используется.)*

### Актуальные коды ставок НДС ЮKassa (`vat_code`, актуально на 2027 год)

Таблица конфигурируется через аргумент `vat_code_map` или настройку Django `YOOKASSA_VAT_CODE_MAP` (значения по умолчанию в `DEFAULT_YOOKASSA_VAT_CODES`):

| Ключ `VatRate` | `vat_code` | Ставка НДС |
|---|---:|---|
| `none` | `1` | Без НДС |
| `0` | `2` | НДС 0% |
| `10` | `3` | НДС 10% |
| `20` | `4` | НДС 20% (действовала до 1 января 2026 г.) |
| `10/110` | `5` | Расчётная ставка 10/110 |
| `20/120` | `6` | Расчётная ставка 20/120 (до 1 января 2026 г.) |
| `5` | `7` | НДС 5% (УСН) |
| `7` | `8` | НДС 7% (УСН) |
| `5/105` | `9` | Расчётная ставка 5/105 (УСН) |
| `7/107` | `10` | Расчётная ставка 7/107 (УСН) |
| `22` | `11` | **НДС 22% (основная ставка с 1 января 2026 г., действует в 2027 г.)** |
| `22/122` | `12` | **Расчётная ставка 22/122 (с 1 января 2026 г., действует в 2027 г.)** |

### Подключение `Seller` к `Product` в конкретном проекте

Связь товара с продавцом задаётся через `ForeignKey` в модели проекта — аналогично `category`. Базовая модель `AbstractProduct` автоматически использует `get_seller()` для проверок 422-ФЗ (запрет подакцизных, маркируемых и перепродаваемых товаров для НПД) и расчёта эффективной ставки НДС:

```python
from django.db import models
from market_base.django_app.models import (
    AbstractCategory,
    AbstractNpdIncomeRecord,
    AbstractOrder,
    AbstractOrderItem,
    AbstractOrderPayment,
    AbstractProduct,
    AbstractSeller,
)

class Seller(AbstractSeller):
    pass

class Category(AbstractCategory):
    pass

class Product(AbstractProduct):
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='products')
    seller = models.ForeignKey(Seller, on_delete=models.PROTECT, related_name='products')

class Order(AbstractOrder):
    pass

class OrderItem(AbstractOrderItem):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)

class OrderPayment(AbstractOrderPayment):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='payments')
    seller = models.ForeignKey(Seller, on_delete=models.SET_NULL, null=True, blank=True)

class NpdIncomeRecord(AbstractNpdIncomeRecord):
    pass
```

Полный рабочий пример с двумя продавцами (самозанятый НПД + ИП на УСН) и командой `manage.py seed_demo` смотрите в [`examples/demo_shop/`](examples/demo_shop/).

---

## 🔍 Готовность каналов: Сайт / MAX / Telegram

Краткий итог аудита (полная версия — в [docs/legal-and-yookassa-guide.md](docs/legal-and-yookassa-guide.md#блок-в-аудит-готовности-каналов-продаж-сайт-web-max-и-telegram)):
- **Готово на уровне `marketbase`:** сценарий 1-го этапа (1 продавец НПД) и расширение на N продавцов (`SeparatePaymentsRouting`), генерация клавиатур для Telegram и MAX, строгая валидация реальных контактов без фейков, верифицированные вебхуки ЮKassa, частичная оплата (`partially_paid`), полная оплата (`paid`), частичные отмены/возвраты с аннулированием НПД, 100% совместимость `src/bsl_payments/`.
- **Требуется на стороне `artmarket` перед релизом:** перевести `create_order` с передачи `receipt_items` (где сейчас есть риск 54-ФЗ для НПД и умножение цены на количество) на `split_order_by_seller` + `SeparatePaymentsRouting`, обновить `yookassa_webhook`, убрать предвыбранный `checked` у чекбокса ПДн, добавить Публичную оферту и реквизиты продавца, перевести MAX-бота на HTTPS webhook и отключить тестовый `/testpay` с фейковым email в Telegram-боте.

---

## 🚀 Installation

### From GitHub Repository
```bash
pip install git+https://github.com/p-artman/marketbase.git
```

### Local Development / Editable
```toml
[tool.uv.sources]
marketbase = { path = "../marketbase", editable = true }
```

---

## 📚 Documentation

- [Руководство по боевой ЮKassa, чекам НПД и требованиям РФ (`docs/legal-and-yookassa-guide.md`)](docs/legal-and-yookassa-guide.md)
- [Аудит готовности к релизу (`docs/release-readiness-audit.md`)](docs/release-readiness-audit.md)
- [Руководство по управлению БД и миграциям (`docs/database-management-and-migration-guide.md`)](docs/database-management-and-migration-guide.md)
- [Отчёт по UX-аудиту (`docs/ux-audit.md`)](docs/ux-audit.md)
- [Аудит безопасности (`docs/security-audit.md`)](docs/security-audit.md)
- [Аудит производительности (`docs/performance-audit.md`)](docs/performance-audit.md)
- [Правовые пакеты по странам: RU / BY / KZ (`docs/countries/README.md`)](docs/countries/README.md)
- [Требования к Android-приложению (`docs/android-app-requirements.md`)](docs/android-app-requirements.md)
- [Руководство по SDD (OpenSpec 1.x) и TDD (`docs/sdd-tdd-guide.md`)](docs/sdd-tdd-guide.md)

---

## 🧪 Running Tests

```bash
uv run pytest -v
# Run external sandbox tests (requires YOOMONEY_SHOP_ID, YOOMONEY_SECRET_KEY, PAYMENT_RETURN_URL):
uv run pytest -m integration -v
```

---

## 📜 License

MIT License
