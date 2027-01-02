# MarketBase — базовый слой онлайн-магазина (BSL)

> 🌐 **Языки:** [English](README.md) | **Русский**

> **Base Store Layer (BSL): базовый фреймворк, абстракции провайдеров и серверное ядро для омниканальных маркетплейс-платформ**

`marketbase` — расширяемая базовая библиотека для создания собственных интернет-магазинов и ботов-маркетплейсов (веб, Telegram Mini Apps, MAX Messenger). Она включает разделение заказов между несколькими продавцами, стратегии налоговых режимов и чеков РФ (422-ФЗ НПД без 54-ФЗ + учёт доходов в «Мой налог»; 54-ФЗ для ИП и ООО с актуальными ставками НДС 2027 года), платёжный провайдер и маршрутизацию ЮKassa, адаптеры доставки СДЭК / Boxberry / 5Post, переиспользуемые абстрактные модели Django и сервисы уведомлений. Пакеты совместимости `bsl_*` (`bsl_core`, `bsl_delivery`, `bsl_messengers`, `bsl_notifications`, `bsl_payments`) расшифровываются как **Base Store Layer** и реэкспортируют канонические модули `market_base.*` для обратной совместимости.

> **Важное руководство перед боевым запуском:** см. [docs/ru/legal-and-yookassa-guide.md](docs/ru/legal-and-yookassa-guide.md) — пошаговое подключение боевой ЮKassa и чеков самозанятого («Мой налог»), обзор требований законодательства РФ (54-ФЗ, 422-ФЗ, 152-ФЗ, ЗоЗПП, ПП РФ № 2463, 38-ФЗ) и подробный аудит готовности каналов **Сайт / MAX / Telegram**.

---

## Что на самом деле означает BSL?

- **Base Store Layer** *(основное официальное значение — базовый слой онлайн-магазина)*
- **Busy Seller Lab** *(для занятых продавцов и мастеров, которым нужен готовый инструмент без рутины)*
- **Base Shop Library** *(переиспользуемая библиотека-конструктор для витрин)*
- **Business Store Launchpad** *(стартовая площадка для быстрого запуска магазина на сайте и в мессенджерах)*
- **Boutique Seller Lab** *(для авторских и камерных магазинов вроде ArtMarket)*

---

## 📦 Архитектура и модули

- **`market_base.core`**: универсальные DTO (`Money`, `Address`, `Parcel`), перечисление `TaxRegime`, актуальные для 2027 года ставки НДС ЮKassa `VatRate` / `DEFAULT_YOOKASSA_VAT_CODES`, `SellerType`, `BuyerType`, `PaymentSubjectType` и валидатор контрольной суммы российского ИНН 10/12 цифр (`validate_inn`).
- **`market_base.payments`**:
  - Протокол `PaymentProvider` и `build_idempotency_key(order_id, part_id, attempt)`
  - `YooKassaProvider`: изолированная мультимагазинная интеграция с SDK ЮKassa (учётные данные под блокировкой, обязательный `PAYMENT_RETURN_URL`, детерминированные ключи идемпотентности, вебхуки с перепроверкой через API и опциональной проверкой официальных IP ЮKassa, `payment.waiting_for_capture` / `payment.canceled` / `refund.succeeded`, `POST /v3/payments` с `transfers` и `POST /v3/receipts` с `on_behalf_of`)
  - Стратегии формирования чеков (`ReceiptStrategy`):
    - `NpdReceiptStrategy` + `ManualNpdRegistrar` / `MoyNalogStubRegistrar` — **чек 54-ФЗ не передаётся в ЮKassa** для самозанятых (НПД); фиксирует полную сумму дохода для «Мой налог» после `payment.succeeded` и помечает аннулирование при возврате
    - `Fz54ReceiptStrategy` — фискальные чеки 54-ФЗ для ИП и ООО с `tax_system_code`, настраиваемым `vat_code` (1..12, актуально на 2027 год), строгой сверкой суммы перед вызовом API и **только реальными контактами покупателя** (без подставных email/телефонов)
  - Разделение заказов (`split_order_by_seller`, `compute_order_status_from_parts`, `cancel_order_part`, `refund_order_part`)
  - Маршрутизация платежей (`PaymentRouting`):
    - `SeparatePaymentsRouting` (**по умолчанию**, вариант A — один платёж на каждого продавца)
    - `SplitPaymentsRouting` (**выключен по умолчанию**, вариант B — `transfers` ЮKassa и `POST /v3/receipts` `on_behalf_of` для площадок в статусе ИП/ООО)
  - `FakePaymentProvider`: провайдер в памяти с дедупликацией по ключу идемпотентности, возвратами, чеками и проверкой вебхуков
  - Кэшируемая фабрика по продавцу (`get_payment_provider(seller=None)`, `set_payment_provider()`)
- **`market_base.delivery`**:
  - Протокол `DeliveryProvider`, `CdekProvider`, `BoxberryProvider`, `FivePostProvider`, `FakeDeliveryProvider`, `DispatchSchedule`
- **`market_base.messengers`**:
  - Протокол `MessengerPlatform`, `TelegramPlatform`, `MaxPlatform` (с доверенными корневыми TLS-сертификатами Минцифры РФ)
- **`market_base.notifications`**:
  - Протокол `EmailNotifier` и `OrderEmailPayload`, `DjangoEmailNotifier`, `ConsoleEmailNotifier`
- **`market_base.django_app`**:
  - Абстрактные модели: `AbstractSeller`, `AbstractWarehouse`, `AbstractCategory`, `AbstractProduct`, `AbstractOrder`, `AbstractOrderItem`, `AbstractOrderPayment` (`AbstractSellerSubOrder`), `AbstractNpdIncomeRecord`, `AbstractMessengerCart`
  - `BaseCart`, базовые классы `ModelAdmin` (`BaseSellerAdmin`, `BaseProductAdmin`, `BaseOrderAdmin`, `BaseOrderPaymentInline`, `BaseNpdIncomeRecordAdmin` и др.), переиспользуемые представления (views)
- **Обратно совместимые пакеты-прослойки Base Store Layer (BSL):** `src/bsl_core/`, `src/bsl_payments/`, `src/bsl_delivery/`, `src/bsl_messengers/`, `src/bsl_notifications/` (тонкие реэкспорты `market_base.*`)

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

Краткий итог аудита (полная версия — в [docs/ru/legal-and-yookassa-guide.md](docs/ru/legal-and-yookassa-guide.md#блок-в-аудит-готовности-каналов-продаж-сайт-web-max-и-telegram)):
- **Готово на уровне `marketbase`:** сценарий 1-го этапа (1 продавец НПД) и расширение на N продавцов (`SeparatePaymentsRouting`), генерация клавиатур для Telegram и MAX, строгая валидация реальных контактов без фейков, верифицированные вебхуки ЮKassa, частичная оплата (`partially_paid`), полная оплата (`paid`), частичные отмены/возвраты с аннулированием НПД, 100% совместимость `src/bsl_payments/`.
- **Требуется на стороне `artmarket` перед релизом:** перевести `create_order` с передачи `receipt_items` (где сейчас есть риск 54-ФЗ для НПД и умножение цены на количество) на `split_order_by_seller` + `SeparatePaymentsRouting`, обновить `yookassa_webhook`, убрать предвыбранный `checked` у чекбокса ПДн, добавить Публичную оферту и реквизиты продавца, перевести MAX-бота на HTTPS webhook и отключить тестовый `/testpay` с фейковым email в Telegram-боте.

---

## 🚀 Установка

### Из репозитория GitHub
```bash
pip install git+https://github.com/p-artman/marketbase.git
```

### Локальная разработка (editable-режим)
```toml
[tool.uv.sources]
marketbase = { path = "../marketbase", editable = true }
```

---

## 📚 Документация

- [Индекс всех аудитов (`docs/ru/audits/README.md`)](docs/ru/audits/README.md)
- [Руководство по боевой ЮKassa, чекам НПД и требованиям РФ (`docs/ru/legal-and-yookassa-guide.md`)](docs/ru/legal-and-yookassa-guide.md)
- [Аудит готовности к релизу (`docs/ru/audits/release-readiness-audit.md`)](docs/ru/audits/release-readiness-audit.md)
- [Руководство по управлению БД и миграциям (`docs/ru/database-management-and-migration-guide.md`)](docs/ru/database-management-and-migration-guide.md)
- [Отчёт по UX-аудиту (`docs/ru/audits/ux-audit.md`)](docs/ru/audits/ux-audit.md)
- [Аудит безопасности (`docs/ru/audits/security-audit.md`)](docs/ru/audits/security-audit.md)
- [Аудит производительности (`docs/ru/audits/performance-audit.md`)](docs/ru/audits/performance-audit.md)
- [Правовые пакеты по странам: RU / BY / KZ (`docs/ru/countries/README.md`)](docs/ru/countries/README.md)
- [Требования к Android-приложению (`docs/ru/android-app-requirements.md`)](docs/ru/android-app-requirements.md)
- [Руководство по SDD (OpenSpec 1.x) и TDD (`docs/ru/sdd-tdd-guide.md`)](docs/ru/sdd-tdd-guide.md)
- [Подключаемые темы витрины (`docs/ru/storefront-themes.md`)](docs/ru/storefront-themes.md)

---

## 🧪 Запуск тестов

```bash
uv run pytest -v
# Запуск помощника магазина и мастера продавца (:8092 -> /admin/seller-wizard/, авто-миграции включены)
# Windows (двойной клик): setup_assistant.bat | Linux/macOS: ./setup_assistant.sh
python run_setup_assistant.py --page wizard
# Запуск внешних тестов в песочнице (требуются YOOMONEY_SHOP_ID, YOOMONEY_SECRET_KEY, PAYMENT_RETURN_URL):
uv run pytest -m integration -v
```

---

## 📜 Лицензия

Лицензия MIT
