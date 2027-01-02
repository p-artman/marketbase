# MarketBase — Base Store Layer (BSL)

> 🌐 **Languages:** **English** | [Русский](README.ru.md)

> **Base Store Layer (BSL): core framework, provider abstractions, and backend engine for omnichannel marketplace platforms**

`marketbase` is an extensible foundation library for building custom online stores and marketplace bots (Web, Telegram Mini Apps, MAX Messenger). It provides multi-seller order splitting, Russian tax regime and receipt strategies (422-FZ NPD without 54-FZ + Moy Nalog income tracking; 54-FZ for IE/LLC with up-to-date 2027 VAT rates), YooKassa payment provider and routing, CDEK / Boxberry / 5Post delivery adapters, reusable Django abstract models, and notification services. The `bsl_*` compatibility shim packages (`bsl_core`, `bsl_delivery`, `bsl_messengers`, `bsl_notifications`, `bsl_payments`) stand for **Base Store Layer** and re-export canonical `market_base.*` modules for backwards compatibility.

> **Important pre-launch guide:** see [docs/legal-and-yookassa-guide.md](docs/legal-and-yookassa-guide.md) — step-by-step setup of production YooKassa and self-employed receipts (Moy Nalog / My Tax), an overview of Russian legal requirements (54-FZ, 422-FZ, 152-FZ, Consumer Protection Law, PP RF No. 2463, 38-FZ), and a detailed readiness audit of the **Website / MAX / Telegram** channels.

---

## What is BSL actually?

- **Base Store Layer** *(primary official meaning — the foundational layer of an online store)*
- **Busy Seller Lab** *(for busy sellers and makers who need a ready-to-use tool without routine overhead)*
- **Base Shop Library** *(a reusable building-block library for storefronts)*
- **Business Store Launchpad** *(a launchpad for quickly shipping a store on the web and in messengers)*
- **Boutique Seller Lab** *(for creator-led and boutique storefronts like ArtMarket)*

---

## 📦 Architecture & Modules

- **`market_base.core`**: Universal DTOs (`Money`, `Address`, `Parcel`), `TaxRegime` enum, up-to-date 2027 YooKassa `VatRate` / `DEFAULT_YOOKASSA_VAT_CODES`, `SellerType`, `BuyerType`, `PaymentSubjectType`, and Russian 10/12-digit INN checksum validator (`validate_inn`).
- **`market_base.payments`**:
  - `PaymentProvider` protocol & `build_idempotency_key(order_id, part_id, attempt)`
  - `YooKassaProvider`: multi-shop isolated YooKassa SDK integration (lock-protected credentials, mandatory `PAYMENT_RETURN_URL`, deterministic idempotency keys, API re-verified webhooks with optional official YooKassa IP check, `payment.waiting_for_capture` / `payment.canceled` / `refund.succeeded`, `POST /v3/payments` `transfers` & `POST /v3/receipts` `on_behalf_of`)
  - Receipt strategies (`ReceiptStrategy`):
    - `NpdReceiptStrategy` + `ManualNpdRegistrar` / `MoyNalogStubRegistrar` — **no 54-FZ receipt sent to YooKassa** for self-employed (NPD); records full gross income for Moy Nalog (My Tax) on `payment.succeeded` and marks annulment on refund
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

## 👥 Multi-Seller Support and Tax Regimes

### Stage 1 Focus and Scaling
At Stage 1, the platform can operate with **a single self-employed seller (NPD, 422-FZ)**: this scenario works out of the box with no extra steps (`split_order_by_seller` returns 1 part for 100% of the amount, `SeparatePaymentsRouting` issues a single payment link without a 54-FZ receipt block, and `ManualNpdRegistrar` logs an income registration task until YooKassa automated receipts are enabled). As the store grows, you can add more self-employed sellers, sole proprietors (IE), and LLCs without rewriting the architecture.

### 422-FZ Legal Restriction and Three Payment Routing Options

> **Warning (422-FZ):** A self-employed individual (NPD taxpayer) **may not** resell third-party goods, act as an agent, or collect money on behalf of other sellers in a single payment. Therefore, **a self-employed platform owner may only use `SeparatePaymentsRouting`**. Only a platform operating as an **IE or LLC** under a separate agreement with YooKassa may accept a single payment covering multiple sellers.

1. **Variant A — Separate payment per seller (`SeparatePaymentsRouting`, primary, enabled by default):**
   - The cart is split by seller, and a separate payment is created in each seller's own YooKassa shop.
   - Requires no separate platform agreement with YooKassa; recommended for launch.
   - For Telegram and MAX, returns ordered sequential payment buttons (`PaymentRoutingResult.build_messenger_keyboard(...)`).
2. **Variant B — YooKassa split payments (`SplitPaymentsRouting`, disabled by default, future-ready stub):**
   - A single buyer payment (`POST /v3/payments` with `transfers`) and separate receipts per recipient (`POST /v3/receipts` with `on_behalf_of`, up to 50 receipts per payment).
   - **Future migration path:** If the platform owner transitions to an **IE or LLC** and signs a split-payments agreement with YooKassa, you can flip the priority (`YOOKASSA_SPLIT_PAYMENTS_ENABLED=true`, `PAYMENT_ROUTING_MODE=split`) while keeping `SeparatePaymentsRouting` as a fallback. Confirm contract terms with your YooKassa account manager before switching (including whether self-employed sellers are eligible as recipients).
3. **Variant C — "Safe Deal + Payouts" (future architectural option):**
   - Requires IE/LLC status and a separate agreement with YooKassa; terms for Variants B and C (including participation of self-employed sellers as recipients) must be confirmed with your YooKassa account manager.

### Tax Regimes (`TaxRegime`) and Receipt Generation Table

| `TaxRegime` | Description | `tax_system_code` (YooKassa) | How the receipt is issued |
|---|---|---|---|
| `NPD` | Self-Employed (NPD, 422-FZ) | `None` (no 54-FZ receipt **sent**) | No `receipt` block is sent to YooKassa. After `payment.succeeded`, `NpdIncomeRegistrar` is invoked (full gross amount before fees; buyer must be an individual). In production, YooKassa's "Receipts for the Self-Employed" / Moy Nalog (My Tax) integration is recommended. On refund, the receipt is annulled. |
| `OSN` | General Tax System (OSN) | `1` | 54-FZ receipt via `Fz54ReceiptStrategy` (real buyer email/phone, exact sum verification). |
| `USN_INCOME` | Simplified Tax System "Income" (USN) | `2` | 54-FZ receipt via `Fz54ReceiptStrategy` (including 5%/7% USN VAT rates where applicable). |
| `USN_INCOME_EXPENSE` | Simplified Tax System "Income minus Expenses" (USN) | `3` | 54-FZ receipt via `Fz54ReceiptStrategy`. |
| `ESHN` | Unified Agricultural Tax (ESHN) | `5` | 54-FZ receipt via `Fz54ReceiptStrategy`. |
| `PATENT` | Patent Tax System (PSN) | `6` | 54-FZ receipt via `Fz54ReceiptStrategy`. |

*(Code `4` in the YooKassa API is the deprecated UTII/ENVD regime and is not used.)*

### Up-to-Date YooKassa VAT Codes (`vat_code`, valid for 2027)

This mapping is configurable via the `vat_code_map` argument or the Django setting `YOOKASSA_VAT_CODE_MAP` (defaults are defined in `DEFAULT_YOOKASSA_VAT_CODES`):

| `VatRate` key | `vat_code` | VAT rate |
|---|---:|---|
| `none` | `1` | No VAT |
| `0` | `2` | VAT 0% |
| `10` | `3` | VAT 10% |
| `20` | `4` | VAT 20% (applied through December 31, 2025) |
| `10/110` | `5` | Estimated rate 10/110 |
| `20/120` | `6` | Estimated rate 20/120 (through December 31, 2025) |
| `5` | `7` | VAT 5% (USN) |
| `7` | `8` | VAT 7% (USN) |
| `5/105` | `9` | Estimated rate 5/105 (USN) |
| `7/107` | `10` | Estimated rate 7/107 (USN) |
| `22` | `11` | **VAT 22% (standard rate from January 1, 2026; active in 2027)** |
| `22/122` | `12` | **Estimated rate 22/122 (from January 1, 2026; active in 2027)** |

### Connecting `Seller` to `Product` in a Concrete Project

A product is linked to its seller through a `ForeignKey` in your project model, just like `category`. `AbstractProduct` automatically uses `get_seller()` for 422-FZ validation (blocking excisable, marked, and resold goods for NPD) and effective VAT rate calculation:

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

See a complete working example with two sellers (self-employed NPD + IE on USN) and a `manage.py seed_demo` command in [`examples/demo_shop/`](examples/demo_shop/).

---

## 🔍 Channel Readiness: Website / MAX / Telegram

Audit summary (see the full version in [docs/legal-and-yookassa-guide.md](docs/legal-and-yookassa-guide.md#part-c-sales-channel-readiness-audit-website-web-max-and-telegram)):
- **Ready in `marketbase`:** Stage 1 single-seller NPD flow and scaling to N sellers (`SeparatePaymentsRouting`), keyboard generation for Telegram and MAX, strict validation of real customer contacts with no placeholders, API re-verified YooKassa webhooks, partial payment (`partially_paid`), full payment (`paid`), partial cancellations/refunds with NPD annulment, and 100% compatibility of `src/bsl_payments/`.
- **Required in `artmarket` before release:** migrate `create_order` away from passing `receipt_items` (which risks issuing 54-FZ receipts for NPD and multiplying unit price by quantity) to `split_order_by_seller` + `SeparatePaymentsRouting`, update `yookassa_webhook`, remove the pre-selected `checked` attribute from the personal data consent checkbox, add a Public Offer and seller details, move the MAX bot to HTTPS webhooks, and disable the test `/testpay` command with a fake email in the Telegram bot.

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

- [All Audits Index (`docs/audits/README.md`)](docs/audits/README.md)
- [Production YooKassa, NPD Receipts, and Russian Legal Requirements (`docs/legal-and-yookassa-guide.md`)](docs/legal-and-yookassa-guide.md)
- [Release Readiness Audit (`docs/audits/release-readiness-audit.md`)](docs/audits/release-readiness-audit.md)
- [Database Management and Migration Guide (`docs/database-management-and-migration-guide.md`)](docs/database-management-and-migration-guide.md)
- [UX Audit Report (`docs/audits/ux-audit.md`)](docs/audits/ux-audit.md)
- [Security Audit (`docs/audits/security-audit.md`)](docs/audits/security-audit.md)
- [Performance Audit (`docs/audits/performance-audit.md`)](docs/audits/performance-audit.md)
- [Country Legal Packages: RU / BY / KZ (`docs/countries/README.md`)](docs/countries/README.md)
- [Android App Requirements (`docs/android-app-requirements.md`)](docs/android-app-requirements.md)
- [SDD (OpenSpec 1.x) and TDD Guide (`docs/sdd-tdd-guide.md`)](docs/sdd-tdd-guide.md)
- [Pluggable Storefront Themes (`docs/storefront-themes.md`)](docs/storefront-themes.md)

---

## 🧪 Running Tests

```bash
uv run pytest -v
# Launch Tools Hub & Setup Assistant (:8092 -> /admin/seller-wizard/, auto-migrates by default)
# Windows double-click: setup_assistant.bat | Linux/macOS: ./setup_assistant.sh
python run_setup_assistant.py --page wizard
# Run external sandbox tests (requires YOOMONEY_SHOP_ID, YOOMONEY_SECRET_KEY, PAYMENT_RETURN_URL):
uv run pytest -m integration -v
```

---

## 📜 License

MIT License
