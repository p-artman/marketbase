# Production YooKassa, Self-Employed Receipts (Moy Nalog), Russian Legal Requirements, and Channel Audit (Website / MAX / Telegram)

> 🌐 **Languages:** **English** | [Русский](ru/legal-and-yookassa-guide.md)

> **Last verified:** **2027** (with historical effective dates noted where applicable).
>
> **Legal disclaimer:** This document is provided strictly for **reference and technical guidance** and does not constitute legal, tax, or accounting advice. Russian legislation and YooKassa/FTS regulations change periodically. Before launching to production, have your final Public Offer, Personal Data Processing Policy, consent notices, and payment agreement terms reviewed by a qualified lawyer and your dedicated YooKassa account manager.
>
> **Multi-country documentation (`2027-01-01`):** The modular Russian legal package has been moved to [`countries/ru/legal.md`](./countries/ru/legal.md); for an overview of supported countries (RU / BY / KZ) and the onboarding template for new jurisdictions, see [`countries/README.md`](./countries/README.md).

---

## Table of Contents

- [Part A. Connecting Production YooKassa and Automating Self-Employed Receipts (Moy Nalog)](#part-a-connecting-production-yookassa-and-automating-self-employed-receipts-moy-nalog)
- [Part B. Russian Legal and Regulatory Requirements for an Online Store (Website, Telegram, and MAX)](#part-b-russian-legal-and-regulatory-requirements-for-an-online-store-website-telegram-and-max)
- [Part C. Sales Channel Readiness Audit: Website (Web), MAX, and Telegram](#part-c-sales-channel-readiness-audit-website-web-max-and-telegram)

---

## Part A. Connecting Production YooKassa and Automating Self-Employed Receipts (Moy Nalog)

### A.1. Production YooKassa Shop for the Self-Employed (NPD)

1. **Registration and document verification:**
   - Register in the YooKassa merchant dashboard as a **self-employed individual (NPD taxpayer)** (active registration in the FTS Moy Nalog (My Tax) app is required).
   - Complete the application, attach passport details, INN, bank details (account/card registered to the self-employed individual), and a link to a live storefront (website, bot, or Mini App with catalog, prices, offer, and contact information).
   - Wait for storefront moderation and execute/accept the agreement with OOO NKO "YooMoney" (YooKassa).
2. **Obtaining `shopId` and the secret key:**
   - In the YooKassa dashboard, open **Integration → API Keys**, copy your `shopId` (numeric ID of the production shop), and issue a **secret key** (`live_...`).
   - **Environment separation (test vs prod):** Use separate shops and separate environment-variable sets for test (`test_...`) and production (`live_...`). Never configure a production key on local or dev environments.
3. **Secure secret storage:**
   - It is **forbidden** to store the YooKassa secret key in plain text in the database or commit it to git (`.env` must always stay in `.gitignore`).
   - `AbstractSeller` stores only the public `yookassa_shop_id` and a **secret reference**: an environment variable name (`yookassa_secret_env_var`, e.g., `YOOKASSA_SELLER_1_SECRET`) or an external secret-manager URI (`yookassa_secret_ref`, e.g., `vault://...` / `env://...`).
4. **Mandatory `return_url`:**
   - `marketbase` removed the unsafe `https://t.me/` fallback. When initializing `YooKassaProvider`, `PAYMENT_RETURN_URL` (or `default_return_url`) is **mandatory**; otherwise a `ValueError` is raised.
   - Set it to a real HTTPS order-status page on your store (for example, `https://your-domain.ru/marketplace/orders/`).
5. **Configuring HTTP notifications (webhooks) and YooKassa IP verification:**
   - In the YooKassa dashboard, go to **Integration → HTTP Notifications** and configure your backend's public HTTPS endpoint (for example, `https://your-domain.ru/marketplace/api/webhooks/yookassa/`).
   - Enable the events: `payment.succeeded`, `payment.waiting_for_capture`, `payment.canceled`, `refund.succeeded`.
   - `YooKassaProvider.parse_webhook()` **does not trust the request payload**: it re-queries the YooKassa API by `payment_id` (and `refund_id` for refunds) via `get_status` / `get_refund_status` and verifies status, amount, currency, and `metadata.order_id`.
   - Additionally enable sender IP verification (`YOOKASSA_VERIFY_WEBHOOK_IP=true` in environment variables or Django settings). By default, `marketbase` checks the IP against official YooKassa subnets:
     - `185.71.76.0/27`
     - `185.71.77.0/27`
     - `77.75.153.0/25`
     - `77.75.156.11/32`
     - `77.75.156.35/32`
     - `77.75.154.128/25`
     - `2a02:5180::/32`
   - When running behind a reverse proxy (Nginx / Caddy), ensure the proxy overwrites `X-Real-IP` / `X-Forwarded-For` with the real client IP so external callers cannot spoof the header.

---

### A.2. Automating Self-Employed Receipts in FTS Moy Nalog (My Tax)

1. **Official YooKassa integration with FTS Moy Nalog ("Receipts for the Self-Employed"):**
   - Self-employed NPD taxpayers **do not use a 54-FZ online cash register**, so no `receipt` block is sent when creating a YooKassa payment (`NpdReceiptStrategy.build()` returns `None`).
   - To automate receipt issuance, enable YooKassa's official **"Receipts for the Self-Employed"** / Moy Nalog integration in the merchant dashboard.
   - Then open the **Moy Nalog (My Tax)** app (**Other → Partners**) and **confirm the request from OOO NKO "YooMoney" (YooKassa)** granting permission to register and annul receipts on your behalf.
   - Once enabled, YooKassa automatically registers a Moy Nalog receipt for the **full gross payment amount before YooKassa fees** and annuls the receipt upon refund.
2. **Interim workflow before automation (`ManualNpdRegistrar`):**
   - While YooKassa auto-registration is not yet enabled, `marketbase` defaults to `ManualNpdRegistrar`:
     - after a verified `payment.succeeded`, an admin record (`AbstractNpdIncomeRecord`) is created containing the item/order name, **full gross amount before fees**, and buyer type (`individual`);
     - the seller receives an email via the existing `EmailNotifier` reminding them to issue the receipt in Moy Nalog;
     - on refund (`refund_order_part` / `refund.succeeded`), the record transitions to `annulled` with a reason, and the seller is notified to annul the receipt in Moy Nalog.
3. **Direct Moy Nalog API limitations:**
   - The official FTS Moy Nalog programmatic API is available **only to accredited FTS partners** (banks, payment aggregators, major platforms). Unofficial clients violate FTS rules and are unreliable.
   - `marketbase` provides a pluggable `NpdIncomeRegistrar` interface and a `MoyNalogStubRegistrar` stub for future integration through an accredited partner or an expanded YooKassa receipts API.

---

### A.3. Future Migration to IE/LLC and Split Payments (`SplitPaymentsRouting`)

- **Variant A — `SeparatePaymentsRouting` (primary, enabled by default):**
  - The cart is split by seller (`split_order_by_seller`), and a separate payment is created for each seller inside that seller's own YooKassa shop.
  - Works immediately at Stage 1 (single self-employed seller) and when adding more sellers without a separate platform agreement with YooKassa.
- **Variant B — `SplitPaymentsRouting` (disabled by default, future-ready stub):**
  - A single buyer payment (`POST /v3/payments` with a `transfers` array) distributing funds across recipient `account_id`s, followed by separate 54-FZ receipts (`POST /v3/receipts` with `on_behalf_of`, up to 50 receipts per payment).
  - **What migration requires:**
    1. Converting the platform owner's legal status to an **IE or LLC** (under 422-FZ, a self-employed individual cannot collect funds on behalf of other sellers).
    2. Signing a separate split-payments agreement with YooKassa and onboarding each recipient seller (`yookassa_account_id`).
    3. Confirming current contract terms, fees, and whether self-employed (NPD) sellers may participate as recipients with your YooKassa account manager.
    4. Enabling `YOOKASSA_SPLIT_PAYMENTS_ENABLED=true` and switching `PAYMENT_ROUTING_MODE=split` (keeping `SeparatePaymentsRouting` available as a fallback).
- **Variant C — "Safe Deal + Payouts" (future architectural option):**
  - Holding funds and paying out sellers after order fulfillment; also requires IE/LLC status, a separate platform agreement, and confirmation of terms with your YooKassa account manager (including eligibility of payouts to self-employed sellers).

---

## Part B. Russian Legal and Regulatory Requirements for an Online Store (Website, Telegram, and MAX)

### B.1. 54-FZ (Online Cash Registers) and 422-FZ (NPD / Self-Employed)

1. **NPD exemption from 54-FZ:**
   - NPD taxpayers are exempt from using online cash registers (Part 2.2, Art. 2 of Federal Law No. 54-FZ).
   - **Critical:** When processing a payment for a self-employed seller, **never** send a fiscal `receipt` block with `tax_system_code=1` (OSN) to YooKassa — that submits inaccurate fiscal data. Self-employed receipts must be issued exclusively via Moy Nalog (manually or through YooKassa's official partner integration).
2. **54-FZ receipts and 2027 USN VAT thresholds (Art. 145 Tax Code RF, as amended by Federal Law No. 425-FZ and follow-up amendments):**
   - For IE and LLC sellers (OSN, USN, ESHN, PSN), a 54-FZ receipt is mandatory: `tax_system_code` comes from the seller's `TaxRegime` (`OSN=1`, `USN_INCOME=2`, `USN_INCOME_EXPENSE=3`, `ESHN=5`, `PATENT=6`), and `vat_code` comes from YooKassa's configurable `1..12` table (valid for 2027, including the **22% / 22/122** standard rate introduced on January 1, 2026 and the USN rates **5% / 7% / 5/105 / 7/107**; codes 4 and 6 represent historical 20% / 20/120 rates prior to January 1, 2026).
   - **2027 USN VAT thresholds:** Automatic VAT exemption under USN applies to revenue up to **20 million RUB** (threshold maintained for 2026 and 2027; the previously proposed reduction to 15 million RUB was revised). The reduced **5%** rate applies from **20 million to 250 million RUB**, and **7%** from **250 million to 450 million RUB** (thresholds are indexed by a deflator coefficient).
   - Delivery is listed as a separate line item with `payment_subject="service"` and `payment_mode="full_payment"`.
   - Buyer receipt contact details (email or phone) must be **real** — placeholder values (`user_123@telegram.local`, `+70000000000`) are forbidden and blocked by `ReceiptValidationError`.
3. **Key 422-FZ (NPD) restrictions for 2027:**
   - **No resale:** A self-employed individual may only sell self-made goods, original works, or their own services (`AbstractProduct` enforces this via `is_resale`, blocking saves for NPD sellers).
   - **No excisable or mandatory-marked goods (Chestny ZNAK):** `AbstractProduct` enforces `is_excisable` and `requires_marking` with automatic rejection in `clean()`/`save()`.
   - **No agency activity:** A self-employed individual may not operate under agency/commission agreements or collect payments for other sellers — therefore a self-employed platform uses **`SeparatePaymentsRouting` only**.
   - **2027 income cap and NPD rates:** Up to **2.4 million RUB per calendar year** (**4%** rate on sales to individuals, **6%** on sales to IEs/legal entities; the experiment runs through **December 31, 2028**; exceeding the cap terminates NPD eligibility).
   - **Storefront buyers:** `marketbase` validates buyer type for NPD sellers (only individuals are permitted: `buyer_type='individual'`).

---

### B.2. 152-FZ On Personal Data

1. **Notify Roskomnadzor (RKN) BEFORE collecting data:**
   - Before accepting orders and collecting full names, phone numbers, emails, and addresses, submit a notice of intent to process personal data to RKN (personal data operators registry at `pd.rkn.gov.ru`).
2. **Public Personal Data Processing Policy across all 3 channels:**
   - A link to the Policy must remain accessible on the website (footer and checkout form), in the Telegram bot (`/start` and bot description), and in the MAX bot (`bot_started` and menu).
   - The Policy must state: full operator details (full name and INN for self-employed, or IE/LLC details), processing purposes, data categories, retention periods, third parties (YooKassa / T-Bank Kassa in IE/LLC mode, delivery providers CDEK / Russian Post / Ozon Delivery / Yandex Delivery for IE/LLC / 5Post — Boxberry retired 2025-10-01, email/SMTP provider), and a contact for withdrawing consent and requesting deletion.
3. **Separate explicit consent (unchecked checkbox by default!):**
   - Consent to personal data processing must be a **separate action** (checkbox **unchecked by default** — no `checked` attribute, separate from accepting the Public Offer!) with logging of the consent fact, timestamp, and document version.
   - Consent to promotional/marketing mailings must use a **separate independent checkbox**.
4. **Data localization in Russia and cross-border transfer (especially critical for Telegram!):**
   - Under Part 5, Art. 18 of 152-FZ, primary recording, systematization, accumulation, and storage of Russian citizens' personal data must occur in databases **physically located in Russia** (Russian hosting/VPS/data center).
   - When using **Telegram** (servers outside Russia), assess cross-border data transfers; if personal data flows through Telegram infrastructure, submit a separate **cross-border transfer notification to RKN** (Art. 12 of 152-FZ) and minimize personal data inside bot messages (avoid repeating full names/addresses in chat; store order records in your Russian DB).
5. **Minimization, deletion, and penalty exposure:**
   - Collect only the minimum data needed for delivery and receipts.
   - Maintain a workflow for subject requests, consent withdrawal, and data deletion/anonymization.
   - Account for significantly stricter administrative penalties under Art. 13.11 of the Code of Administrative Offenses (introduced in May 2025 and active in 2027: higher fines for failing to notify RKN, processing without consent, breaches, and localization violations).

---

### B.3. Consumer Protection Law (ZoZPP) and Distance-Selling Rules (PP RF No. 2463)

1. **Public Offer and mandatory seller details:**
   - Publish the Public Offer on the website and link to it from both the Telegram and MAX bots.
   - Required storefront details:
     - **Self-Employed (NPD):** full name, NPD taxpayer status, INN, contact email/phone, address for claims and returns.
     - **IE:** full name, INN, OGRNIP, contacts, address.
     - **LLC:** full legal name, INN, OGRN, registered legal address, contacts.
   - In multi-seller mode, every product card and the cart must clearly identify **who the seller of record is** for that item.
2. **Mandatory product, payment, certification, and claims information (valid for 2027):**
   - Before payment, buyers must see the full item price, delivery cost and estimates, composition/specifications, payment and return rules, and an electronic channel for submitting claims.
   - For goods subject to mandatory certification or conformity declaration, the storefront must display links to the corresponding records in the Rosakkreditatsiya / EAEU registries (effective September 1, 2026; active in 2027).
3. **Right of withdrawal and returns (Art. 26.1 Consumer Protection Law, valid for 2027):**
   - Buyers may cancel at any time **before delivery**, and within **7 calendar days** after delivery (provided the item remains unused and in resalable condition).
   - **Important:** If written return instructions are not supplied upon delivery, the return window extends to **3 months**. Include a printed return note in the parcel and repeat it in email and on the order page.
   - **Return shipping for non-defective goods:** Following Constitutional Court Ruling No. 7-P of February 2026 (active in 2027), return shipping costs for goods of proper quality and the risk of accidental loss/damage until receipt by the seller are borne by the buyer unless the seller specifies otherwise.
   - **Custom-made goods exception:** Consumers may not return non-defective goods with **individually defined properties** (made to order for a specific buyer — e.g., a portrait or custom engraving) that can only be used by that consumer.
   - **Refund deadline:** No later than **10 days** after the request is submitted (less the seller's shipping cost for returning non-defective goods).

---

### B.4. Other Russian Requirements (Valid for 2027)

- **Ad labeling (38-FZ, ORD / `erid`) and Telegram in 2027:** On **January 1, 2027, the transition period ended** — FAS enforces fines for non-compliant advertising integrations on Telegram. Informational posts about your own goods, operating hours, and FAQs on your own website/catalog generally do not constitute advertising, whereas any promotional posts, promo codes, referral links, and influencer integrations (on Telegram, MAX, or other platforms) must strictly comply with 38-FZ, ORD marking (`erid`), an "Advertising" disclosure, advertiser identification, and applicable platform restrictions.
- **Cookie and web-analytics notice:** If you enable Yandex Metrica or other analytics/marketing cookies on the website, display a cookie notice banner linking to the Personal Data Policy (and document technical cart/session cookies in the Policy).

---

## Part C. Sales Channel Readiness Audit: Website (Web), MAX, and Telegram

This audit is based on the actual code of `marketbase` (branch `feat/multi-seller-tax-yookassa`) and `artmarket` (`src/artmarket/`).

### Channel Summary Table

| Criterion | Website (Web) | MAX Messenger | Telegram (Bot + Mini App) |
|---|---|---|---|
| **`marketbase` core (1 NPD seller)** | Ready (`SeparatePaymentsRouting`, `NpdReceiptStrategy`, `ManualNpdRegistrar`) | Ready (`MaxPlatform` + `build_messenger_keyboard('max')`) | Ready (`TelegramPlatform` + `build_messenger_keyboard('telegram')`) |
| **`marketbase` core (multi-seller)** | Ready (`split_order_by_seller`, `AbstractOrderPayment`, `partially_paid`/`paid`/refunds) | Ready (sequential `link` buttons `1/N..N/N`) | Ready (sequential inline buttons `1/N..N/N`) |
| **Real contact validation (no placeholders)** | Ready in `marketbase`; `artmarket` checkout collects phone + email | Shares the common Django checkout form (`cart.html`) | WebApp shares `cart.html`, but the bot `/testpay` still uses `test_{id}@example.com` |
| **YooKassa webhooks (verification + events)** | Ready in `marketbase` and `bsl_payments`; `artmarket` must update `yookassa_webhook` | Via shared Django endpoint `/marketplace/api/webhooks/yookassa/` | Via shared Django endpoint `/marketplace/api/webhooks/yookassa/` |
| **`src/bsl_payments/` compatibility** | 100% preserved | 100% preserved | 100% preserved |

---

### C.1. Website (Web) Channel

**Already complete (in `marketbase` and the current `artmarket` storefront):**
- In `marketbase`: `AbstractSeller`, `AbstractProduct` (with `get_seller()`, VAT, `payment_subject`, and 422-FZ checks), `AbstractOrder` (`partially_paid`/`paid`/`refunded`, `buyer_type`), `AbstractOrderItem` (immutable seller snapshot), `AbstractOrderPayment`, `AbstractNpdIncomeRecord`.
- Order splitting (`split_order_by_seller`) with exact shipping allocation (`proportional` with zero kopek loss, `warehouse_seller`, separate deliveries across warehouses).
- `SeparatePaymentsRouting` (default Variant A) and future stub `SplitPaymentsRouting` (Variant B, disabled by default).
- `YooKassaProvider` with per-shop credential isolation, mandatory `PAYMENT_RETURN_URL`, deterministic idempotency key `order_id:part_id:attempt`, webhook re-verification via `get_status`/`get_refund_status` plus optional YooKassa IP check, and support for `payment.waiting_for_capture`, `payment.canceled` (`cancellation_details`), and `refund.succeeded`.
- In `artmarket`: catalog, product detail page, cart, shipping calculation (CDEK / Russian Post / Ozon Delivery / Yandex Delivery for IE/LLC / 5Post; Boxberry retired 2025-10-01), checkout form collecting full name/phone/email, and `/privacy-policy/`.

**Still required before production launch (`artmarket` side and manual setup):**
1. **Critical pre-launch fix (`artmarket` `views.py:create_order`):** `artmarket` currently always passes `receipt_items` into `create_payment()` (passing `price * quantity` in `amount` instead of unit price, which breaks when `quantity > 1`, and sending a 54-FZ receipt with `tax_system_code=1` for a self-employed NPD seller!). Migrate `artmarket` to `split_order_by_seller` + `SeparatePaymentsRouting` (`receipt=None` + `ManualNpdRegistrar` for NPD), and remove the `return_url or 'https://t.me/'` fallback.
2. **`artmarket` models:** Extend `SellerProfile` with `AbstractSeller` fields (INN, seller type, `tax_regime`, `yookassa_shop_id`, `yookassa_secret_env_var`), add `OrderPayment` (for multi-seller orders, `partially_paid`, and partial refunds) and `NpdIncomeRecord`, and update `yookassa_webhook` (HTTP 403 on `WebhookVerificationError`, handle `waiting_for_capture` and `refund.succeeded`).
3. **Multi-seller website UI:** When an order has >1 seller, display a step-by-step list of payment links and part statuses ("Paid" / "Awaiting Payment" / "Refunded") on the order page.
4. **Legal updates on the website (`artmarket`):**
   - In `templates/marketplace/cart.html`, **remove the `checked` attribute** from the personal data consent checkbox (consent must be an affirmative action, never pre-checked!) and persist the consent timestamp/flag on the order.
   - Add a **Public Offer** page with seller details (full name, INN, contacts) and return terms (PP RF No. 2463).
   - Update `privacy_policy.html`: supply real operator details, remove references to a "54-FZ receipt" for NPD sellers (distinguish NPD vs 54-FZ), and add a contact for consent withdrawal.
5. **Manual release setup:** Russian hosting (152-FZ), HTTPS certificate, RKN notification, production YooKassa shop + Moy Nalog partner confirmation, `YOOKASSA_VERIFY_WEBHOOK_IP=true`, and `PAYMENT_RETURN_URL`.

---

### C.2. MAX Messenger Channel

**Already complete:**
- `MaxPlatform` (`market_base.messengers`) with Russian Ministry of Digital Development trusted root certificates, `initData` validation, `open_app`, and fallback keyboard support.
- In `marketbase`: `PaymentRoutingResult.build_messenger_keyboard('max')` produces an ordered list of `type='link'` buttons for sequential order-part payments (1 seller → single button, N sellers → buttons `1/N..N/N`).
- In `artmarket`: `templates/marketplace/max/home.html` and `max_app.py` open the shared Django storefront inside the MAX WebApp (collecting real phone/email and shipping via the shared checkout form, with no placeholder contacts).

**Still required before production launch (`artmarket` and manual setup):**
1. **Switch from long-polling to HTTPS webhooks:** `artmarket/src/artmarket/backend/max_app.py` currently runs in dev long-polling mode; switch to HTTPS webhooks (`POST /subscriptions`) per MAX documentation for production.
2. **Sequential payment prompts in MAX chat:** After creating an order with `SeparatePaymentsRouting`, send the buyer a MAX chat message showing part statuses and the `result.build_messenger_keyboard('max')` keyboard, and notify as each part completes (`partially_paid` → `paid`).
3. **Legal links in the MAX bot:** Add Public Offer, Personal Data Policy (152-FZ) links, and seller details to the `bot_started` welcome message.
4. **All shared checkout/webhook updates from Section C.1** (since MAX WebApp reuses the Django checkout).

---

### C.3. Telegram Channel (Bot + Mini App)

**Already complete:**
- `TelegramPlatform` (`market_base.messengers`) with HMAC-SHA256 `initData` validation and notification delivery.
- In `marketbase`: `PaymentRoutingResult.build_messenger_keyboard('telegram')` produces ordered inline buttons for sequential payment of 1 or N sellers.
- In `artmarket`: Mini App launch via `MenuButtonWebApp` and `/start`, `MessengerCart` sync, shared checkout form (collecting real phone and email inside WebApp), and redirect back to the order status page.

**Still required before production launch (`artmarket` and manual setup):**
1. **Remove legacy commands with fake emails:** Disable in production (or migrate to `SeparatePaymentsRouting` without placeholder contacts) `artmarket/src/artmarket/backend/payment_handler.py` (`create_test_payment` hardcodes `test_{user_id}@example.com` and `https://t.me/{BOT_USERNAME}`) and `request_handlers.py` (`/pay`, `/testpay`).
2. **Sequential payments and per-part notifications:** For multi-seller orders, send Telegram inline buttons from `result.build_messenger_keyboard('telegram')` plus notifications for `partially_paid`, `paid`, cancellations with reason (`cancellation_reason`), and partial refunds.
3. **152-FZ and cross-border transfer (Telegram-specific):**
   - Assess and, if required, submit a cross-border personal data transfer notice to RKN (Telegram servers reside outside Russia).
   - Minimize personal data in bot messages (send order number, total, and status without unnecessary full names, passport data, or full addresses in plaintext chat).
   - Add links to the Public Offer and Personal Data Policy in `/start` and the bot description.
4. **All shared checkout/webhook updates from Section C.1** plus proxy/webhook configuration for the bot on the production server.
