# Part 1 Release-Readiness Audit — `marketbase` and `artmarket`

> 🌐 **Languages:** **English** | [Русский](../ru/audits/release-readiness-audit.md)

> **Audit date:** `2027-01-01` (2027)  
> **Branch:** `feat/release-readiness-admin-db-audits-sdd-tdd` (from `origin/main`)  
> **Base commits:** `marketbase` `b95fdb1` (includes PR #3), `artmarket` `900fe9d` (includes PR #6 and PR #7)  
> **Related documents:** [`docs/legal-and-yookassa-guide.md`](../legal-and-yookassa-guide.md), `artmarket/docs/audits/integrations-audit-delivery-and-payments.md`, `artmarket/docs/DEMO_STORE_PREPARATION.md`

---

## 1. Executive Summary for the Owner (Pasha)

We performed a full pre-release audit across all platform services: email notifications, **Telegram** and **MAX** bots and Mini Apps, the **YooKassa / YooMoney** payment contour (including 2027 VAT rates and compliance rules), delivery providers (**CDEK, Boxberry, 5Post**), the main website, and deployment configuration.

All critical Stage 1 blockers that can be safely resolved without altering the database schema have been fixed and covered with regression tests. Specifically: we hardened `initData` authentication in Telegram and MAX (strict `auth_date` checks and replay protection), added framing protection (CSP `frame-ancestors` for Mini Apps and `X-Frame-Options: DENY` for Django Admin), fixed the MAX webhook registration crash, eliminated duplicate and zero-amount NPD records in `marketbase`, closed the YooKassa IP-verification bypass via forged `X-Forwarded-For` headers, enabled safe user-gesture payment navigation in MAX, and added `404`/`500` error pages.

Important follow-up items remain for subsequent stages before production launch: replacing the shut-down **Boxberry** pickup network with **Yandex Delivery**, connecting the live **5Post** API (or temporarily disabling the stub in production), populating real seller details in the demo DB and completing YooKassa moderation (Stage 2), protecting order status pages with signed tokens and serving static/media files in Docker/Caddy (Stage 3), and migrating OpenSpec to the current `config.yaml` format (Stage 4).

---

## 2. Subsystem Readiness Matrix (`2027-01-01`)

| Subsystem | Status BEFORE Fixes | Status AFTER Stage 1 | Key findings and residual risks |
| :--- | :---: | :---: | :--- |
| **1. Email notifications** | Partial | **Partial (Ready for SMTP)** | `send_order_confirmation` was missing on order creation (fixed); `EMAIL_USE_SSL`/`EMAIL_TIMEOUT`/`SERVER_EMAIL` were missing (added). Remaining: configure production SMTP (SPF/DKIM/DMARC), HTML templates, and a retry queue (Stage 3). |
| **2. Telegram Bot & Mini App** | Partial | **Ready (with prod caveats)** | Missing strict `auth_date` / future-skew / JSON `user` validation (fixed); `MainButton` duplicated handlers (fixed); missing `BackButton`, `start_param`, legal footer, and CSP `frame-ancestors` (fixed). Remaining: switch bot from polling to webhook in prod + `X-Telegram-Bot-Api-Secret-Token` (Stage 3). |
| **3. MAX Bot & Mini App** | Blocker | **Partial (ready for live MAX testing)** | `register_webhook_subscription` crashed due to `json_body=` instead of `json=` (fixed); `bind_messenger` and `notify_order_paid` ignored `max` (fixed); `max_marketplace_shell` ignored search and categories (fixed); async `openLink` was blocked by MAX Bridge (fixed with two-step navigation to the order page); double `unquote` in `initData` (fixed); `max_webhook` allowed an empty secret in prod (now HTTP 503). Remaining: verify live rendering/buttons in the real MAX client (Stage 3). |
| **4. Payments (YooKassa / 54-FZ / NPD)** | Blocker | **Ready (for Stage 1 NPD)** | `X-Forwarded-For` spoofing on direct connections (fixed); `NpdReceiptStrategy.on_payment_succeeded` could record `0.00` for ORM `OrderPayment` (fixed); repeated webhooks could duplicate `NpdIncomeRecord`/emails (fixed). VAT codes `1..12` (incl. `22%` / `22/122` and USN `5%`/`7%`) are current for 2027. Remaining: pass YooKassa moderation and enable "Receipts for the Self-Employed" in Moy Nalog (Stage 2). |
| **5. Delivery providers** | Blocker | **Partial (CDEK Ready)** | **CDEK API v2:** added token lock, retry on 401, and `country_code` parameter (for BY in Stage 3). **Boxberry:** pickup-point network shut down on `2025-10-01` after acquisition by Yandex — adapter marked deprecated. **5Post:** runs on local fallbacks and synthetic tracking numbers (added `FIVEPOST_BASE_URL` env var and log warning). Russian Post / Ozon / Yandex Delivery are planned for Stage 3. |
| **6. Website and prod deployment** | Blocker | **Partial** | Disabled `XFrameOptionsMiddleware` left `/admin/` exposed to clickjacking (fixed via `MiniAppSecurityHeadersMiddleware`); `404.html`/`500.html` were missing (added); `quantity <= 0` and `Http404` in the cart were mishandled (fixed); `select_for_update()` was missing when decrementing stock (fixed). Remaining: **P1** IDOR on `/marketplace/orders/<id>/`, **P1** Docker/Caddy static+media (`Dockerfile` also has an extra `COPY packages ./packages`), **P1** `purge_test_data` does not clear `OrderPayment`/`NpdIncomeRecord` (Stages 2–3). |

---

## 3. Detailed Service Breakdown and Applied Stage 1 Fixes

### 3.1. Email Notifications
- **Modules:** `market_base/notifications/protocol.py`, `console.py`, `django_smtp.py`, `factory.py`; `artmarket/.../lizart/settings.py`, `marketplace/views.py`.
- **Findings:**
  - `send_order_confirmation` was not sent when creating an order; both emails (`confirmation` and `receipt`) were only sent after payment.
  - `settings.py` lacked `EMAIL_USE_SSL` (for port 465), `EMAIL_TIMEOUT` (risk of hanging a Gunicorn worker on SMTP failure), and `SERVER_EMAIL`.
  - `DjangoEmailNotifier._send()` did not check for an empty `to_email` and lacked `logger.exception`.
- **Stage 1 fixes:**
  - Added empty `to_email` guard and `logger.exception` in `market_base/notifications/django_smtp.py`.
  - Added `EMAIL_USE_SSL`, `EMAIL_TIMEOUT` (default `15` s), and `SERVER_EMAIL` in `artmarket/lizart/settings.py` and `env.template`.
  - In `artmarket/marketplace/views.py`: `create_order()` now sends `send_order_confirmation`, while `_send_order_emails()` (after payment confirmation) sends only `send_payment_receipt`.

### 3.2. Telegram Bot & Mini App (Critical Priority)
- **API currency (2026/2027):**
  - `initData` validation: HMAC-SHA256 keyed with `HMAC-SHA256("WebAppData", bot_token)`, `hmac.compare_digest`, mandatory `auth_date` freshness check (default window `86400` s), and rejection of future timestamps.
  - Opening external links (YooKassa): `window.Telegram.WebApp.openLink(url)` instead of raw navigation inside the WebView.
  - Webhook: use `setWebhook` with `secret_token` and verify `X-Telegram-Bot-Api-Secret-Token` in production instead of long-polling.
  - Vendored SDK: `static/marketplace/js/vendor/telegram-web-app.js` includes `safeAreaInset` / `contentSafeAreaInset` support.
- **Stage 1 fixes:**
  - `market_base/messengers/telegram.py`: strict `auth_date` validation (presence, `int > 0`, expiry, future skew `<= 300` s), safe JSON `user` parsing, `verify_webhook_secret()`, `set_webhook()`, `reply_markup` support, and a single retry on HTTP `429` in `notify_user()`.
  - `market_base/messengers/factory.py`: `get_messenger_platform(name=None)` cached per platform name (`maxsize=8`) with named test-override support.
  - `market_base/django_app/middleware.py`: `MiniAppSecurityHeadersMiddleware` sets `Content-Security-Policy: frame-ancestors 'self' https://web.telegram.org https://*.telegram.org https://t.me https://web.max.ru https://*.max.ru` on the storefront and `X-Frame-Options: DENY` + `frame-ancestors 'none'` on `/admin/`.
  - `artmarket/templates/base.html`: compact visible footer with legal links inside `.tg-compact`, `safe-area` padding, `BSL.openExternalUrl()`, `BackButton`, and `start_param` handling (`product_<id>`, `order_<id>`).
  - `artmarket/static/marketplace/js/cart.js`: fixed duplicate `MainButton.onClick` handler accumulation and hid the cart `MainButton` on `/cart/` and `/orders/`.
  - `artmarket/marketplace/views.py`: passes `reply_markup` with Telegram inline payment buttons for multi-seller orders; binds `initData` across cart/quote endpoints.

### 3.3. MAX Bot & Mini App (Critical Priority)
- **API currency (2026/2027):**
  - Official Bot API domain: `https://platform-api2.max.ru` (`Authorization: <access_token>` header; Russian Ministry of Digital Development `Russian Trusted Root/Sub CA` certificates are bundled in `market_base/messengers/certs/`).
  - Webhooks: subscribe via `POST /subscriptions` (HTTPS + `secret`), validate the `X-Max-Bot-Api-Secret` header.
  - Mini App Bridge: `window.WebApp` (`max-web-app.js`); `openLink(url)` requires a **synchronous user gesture** — calling it inside `.then(...)` after `fetch()` may be blocked by the client.
- **Stage 1 fixes:**
  - `market_base/messengers/max_platform.py`: removed double `unquote(v)` in `validate_init_data()` (preserves literal `%` in names), added strict `auth_date` and `user` validation, added `verify_webhook_secret()`, `subscribe_webhook()`, `get_subscriptions()`, `unsubscribe_webhook()`, and bounded retry (1 attempt) on HTTP `429`/`502`/`503`/`504`.
  - `market_base/messengers/max_ssl.py`: registered `atexit` cleanup for the temporary combined CA `.pem` file.
  - `artmarket/src/artmarket/backend/max_app.py`: fixed critical call bug `platform._request('POST', '/subscriptions', json_body=payload)` → `json=payload`.
  - `artmarket/marketplace/views.py`: `max_webhook` now uses `hmac.compare_digest` (`MaxPlatform.verify_webhook_secret`) and returns HTTP `503` (fail-closed) when `DEBUG=False` and `MAX_WEBHOOK_SECRET` is empty; `max_marketplace_shell` reuses the shared `_filter_catalog_products()` (search and category filters now work).
  - `artmarket/lizart/settings.py`: added `MAX_WEBAPP_URL`, `https://web.max.ru`, and `https://max.ru` to `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`/`CORS_ALLOWED_ORIGINS`.
  - `artmarket/templates/marketplace/marketplace.html`, `cart.html`, `order_status.html`, `base.html`: category links stay inside `/marketplace/max/`; in `cart.html`, MAX redirects to `/orders/<id>/` after order creation so the user triggers `BSL.openExternalUrl()` synchronously; wired up `BackButton` and kept the legal footer visible.

### 3.4. Payments (YooKassa / YooMoney, 54-FZ, 422-FZ NPD)
- **API currency (2026/2027):**
  - YooKassa `vat_code` values `1..12` in `market_base/core/tax.py` fully match 2026–2027 rules: `1` (no VAT), `2` (0%), `3` (10%), `4` (20% pre-2026), `5` (10/110), `6` (20/120 pre-2026), `7` (5% USN), `8` (7% USN), `9` (5/105), `10` (7/107), `11` (22% from 2026-01-01), `12` (22/122 from 2026-01-01).
  - All 7 official YooKassa webhook CIDR blocks (`185.71.76.0/27`, `185.71.77.0/27`, `77.75.153.0/25`, `77.75.156.11/32`, `77.75.156.35/32`, `77.75.154.128/25`, `2a02:5180::/32`) are included in `YOOKASSA_WEBHOOK_IP_NETWORKS`.
  - `YooKassaProvider.parse_webhook()` always re-verifies payments and refunds directly against the YooKassa API (`get_status` / `get_refund_status`).
- **Stage 1 fixes:**
  - `market_base/payments/yookassa.py`: `_extract_client_ip()` ignores `X-Forwarded-For` when `REMOTE_ADDR` is a public IP (prevents spoofing) and trusts `X-Forwarded-For`/`X-Real-IP` only behind a loopback/private reverse proxy (Caddy/Nginx/Docker).
  - `market_base/django_app/models.py`: added computed `AbstractOrderPayment.total_amount` property (no DB migration required).
  - `market_base/payments/receipts.py`: `NpdReceiptStrategy.on_payment_succeeded()` accurately reads `amount`, `buyer_type`, `seller`/`legal_seller`, `order_id`, `part_id`/`part_index`, and line items from both `OrderSellerPart` and ORM `OrderPayment`; `ManualNpdRegistrar.register_income()` is now idempotent by `payment_id`.
  - `market_base/django_app/views.py`: `yookassa_webhook_handler()` resolves the specific seller's provider and avoids duplicating `NpdIncomeRecord` or emails on repeated webhooks.

### 3.5. Delivery Providers
- **CDEK API v2 (`market_base/delivery/cdek.py`):**
  - Current API v2 (`https://api.cdek.ru/v2/`, sandbox `https://api.edu.cdek.ru/v2/`).
  - 2026/2027 note: for return shipments, CDEK switched to the `has_reverse_order` flag instead of the deprecated `REVERSE` add-on service (account for this when implementing returns in Stage 3).
  - Stage 1 fixes: `threading.RLock()` around `_authenticate()`, automatic retry with token refresh on HTTP `401`, warning when falling back to public sandbox keys, optional `country_code='RU'` parameter on `autocomplete_cities()` / `find_city_code()` / `get_pickup_points()` (accelerating Belarus `BY` support).
- **Boxberry (`market_base/delivery/boxberry.py`):**
  - **P0/P1 risk:** Boxberry was acquired by Yandex in spring 2025; its standalone pickup-point network ceased operating on **October 1, 2025**. The adapter is marked `DEPRECATED` with a one-time log warning and is slated to be replaced in Stage 3 by `YandexDeliveryProvider` (`b2b-authproxy.taxi.yandex.net` / `/b2b/cargo/integration/v2/...`).
- **5Post (`market_base/delivery/fivepost.py`):**
  - Currently uses local city/pickup fallback dictionaries and synthetic tracking numbers. Added `FIVEPOST_BASE_URL` env var (removing hardcoding to `api-preprod-gws.x5.ru`) and a one-time log warning. Do not expose as a live carrier in production until the live X5 API is integrated.
- **Misc (Stage 1 fix):** removed the hardcoded Nalchik postal code fallback `'360000'` for other cities in `artmarket/marketplace/views.py`.

### 3.6. Website and Deployment
- **Stage 1 fixes:**
  - `MiniAppSecurityHeadersMiddleware` restores clickjacking protection on `/admin/` (`X-Frame-Options: DENY` + `frame-ancestors 'none'`) and enforces strict CSP on the storefront.
  - `lizart/settings.py` now sets `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'`, and env-controlled `SECURE_HSTS_*` / `SECURE_SSL_REDIRECT` when `DEBUG=False`.
  - `views.py`: validates `quantity > 0`, returns HTTP `404` for missing products (instead of `500`), and locks rows with `Product.objects.select_for_update()` inside the `create_order()` transaction.
  - Added error templates `templates/404.html` and `templates/500.html` (without untranslated `data-i18n` keys).
- **Residual deployment blockers (tracked for Stages 2–3):**
  - **P1 (IDOR):** `/marketplace/orders/<order_id>/` and `/marketplace/api/orders/<order_id>/sync/` are accessible by numeric ID without a signed token or session ownership check (add an HMAC/UUID token in Stage 3 and update tests).
  - **P1 (`deploy/Dockerfile` and `Caddyfile`):** `Dockerfile` includes `COPY packages ./packages` (no `packages` directory exists in `artmarket`), and `Caddyfile` proxies everything to `gunicorn` without serving `/static/` or `/media/` (when `DEBUG=False`, Django does not serve static/media — add WhiteNoise or Caddy `file_server`).
  - **P1 (`artmarket/requirements.txt`):** Django/DRF/Pillow are commented out — `pyproject.toml` is the source of truth.
  - **P1 (`seed_demo_store` and `purge_test_data`):** `seed_demo_store` creates `SellerProfile` without creating the legal `Seller` record (so `/offer/`, `/privacy/`, and `/requisites/` display a placeholder warning), and `purge_test_data` does not delete `OrderPayment` or `NpdIncomeRecord` (fix in Stage 2).

---

## 4. YooKassa / YooMoney Moderation and Approval Checklist (for Stage 2)

> **Important (stale doc correction):** `artmarket/docs/DEMO_STORE_PREPARATION.md` lists the old webhook path `/marketplace/webhook/yookassa/`. The live URL in `urls.py` is **`https://<your-domain>/marketplace/api/webhooks/yookassa/`**!

### 4.1. Mandatory Website / Storefront Requirements
- [ ] **HTTPS / SSL:** valid certificate; the entire site and checkout run strictly over `https://` with no mixed content.
- [ ] **Real catalog without placeholders:** no "Test 1", "Lorem Ipsum", `1 RUB` prices, or watermarks. Every product has a real photo, detailed description (material, size, weight), price in `RUB`, and "In Stock" status.
- [ ] **Mandatory legal pages (links visible in the footer on Web, Telegram, and MAX):**
  - [ ] **Seller details (`/marketplace/requisites/`):** populated `Seller` record (full name + 12-digit INN for self-employed, or IE/LLC + OGRNIP/OGRN + INN; phone, active email, address for claims).
  - [ ] **Public Offer (`/marketplace/offer/`):** parties, ordering/acceptance process, payment, links to delivery/returns and the Personal Data Policy.
  - [ ] **152-FZ Personal Data Policy (`/marketplace/privacy/`):** operator, data categories, third parties (YooKassa, delivery providers, SMTP), data localization in Russia, consent withdrawal process; checkout has an **unchecked-by-default consent checkbox**.
  - [ ] **Delivery and Returns (`/marketplace/delivery-and-returns/`):** methods/timelines/pricing, cancellation before delivery and 7 days after (Art. 26.1 Consumer Protection Law / PP RF No. 2463), refund procedure and 10-day deadline, custom-made items exception.
- [ ] **Payment logos and security notice (enhance in Stage 2):** show accepted payment methods (**Mir, Visa, Mastercard, SBP**) in the footer/cart and state that payments are processed on the secure side of OOO NKO "YooMoney" (YooKassa, PCI DSS, TLS).
- [ ] **Product categories:** no prohibited items (alcohol, tobacco, unlicensed supplements/medicines, weapons, counterfeits). For self-employed sellers (422-FZ), only self-made products (`is_resale=False`, `is_excisable=False`, `requires_marking=False`).

### 4.2. Fiscalization (54-FZ vs NPD Moy Nalog) and Webhook
- [ ] **Self-Employed (NPD, Stage 1):** enable "Receipts for the Self-Employed" in the YooKassa dashboard and confirm partner OOO NKO "YooMoney" in the FTS Moy Nalog app (*Other → Partners*). `marketbase` sends **no `receipt` block** for NPD.
- [ ] **IE / LLC (upon transition):** enable "Receipts from YooKassa" or your own 54-FZ cloud cash register; configure accurate `tax_regime` (`tax_system_code`) and `vat_rate` (`vat_code` `1..12`, reflecting **22%** VAT from 2026 and USN **5%/7%** above the 20 million RUB threshold in 2027).
- [ ] **YooKassa HTTP notifications:** URL `https://<domain>/marketplace/api/webhooks/yookassa/`, events: `payment.succeeded`, `payment.waiting_for_capture`, `payment.canceled`, `refund.succeeded`; set `YOOKASSA_VERIFY_WEBHOOK_IP=true`.
- [ ] **Return URL:** configure a real `PAYMENT_RETURN_URL=https://<domain>/marketplace/orders/` (not `https://t.me/`).

### 4.3. Exact Screenshot List for YooKassa / YooMoney Moderation (Stage 2)
Capture in Stage 2 using the demo DB with a populated `Seller` (no `1 RUB` test prices or placeholders):
1. **Main catalog page** (`/marketplace/`): header, categories, search, product cards with real photos, `RUB` prices, "In Stock" badges, and **footer with all 4 legal links** (plus Mir/SBP logos once added in Stage 2).
2. **Product detail page** (`/marketplace/product/<id>/`): large photo, full description, price, workshop block (dispatch schedule and "next business day" shipping).
3. **Cart** (`/marketplace/cart/`): added items, quantities, subtotal, and calculated delivery fee.
4. **Delivery selection modal**: city, selected pickup point / courier address, list of tariffs with prices and timelines.
5. **Checkout modal**: full name, phone, email fields, delivery summary, **152-FZ consent checkbox (unchecked by default!)**, and links to the Offer and Delivery/Returns pages.
6. **YooKassa payment page (test gateway)**: redirect displaying order description and amount.
7. **Order status page after payment** (`/marketplace/orders/<id>/`): "Paid" status, items, total, delivery, and receipt notice.
8. **Legal pages (4 screenshots):** `/marketplace/requisites/` (populated `Seller`), `/marketplace/offer/`, `/marketplace/privacy/`, `/marketplace/delivery-and-returns/`.
9. **Additional (for Telegram / MAX channel):** bot start screen with the "Open Store" button and links to the Offer and Personal Data Policy, plus the catalog inside the Mini App.

---

## 5. Cross-Cutting Tasks for Stages 2–4

- **Stage 2 (Demo DB / Admin DB UI / YooMoney Screenshots):**
  - Add legal `Seller` creation (and linkage to `Product.legal_seller`) in `seed_demo_store` (with valid test details and zero secrets in git).
  - Fix `purge_test_data`: add deletion of `OrderPayment`, `NpdIncomeRecord`, and reset their sequences.
  - Add Mir / SBP logos and a YooKassa security line to the footer and/or checkout.
  - Capture the 9+ screenshots from Section 4.3 and update the webhook path in `DEMO_STORE_PREPARATION.md`.
- **Stage 3 (Multi-Country / Performance / Live UX):**
  - Replace deprecated `BoxberryProvider` with `YandexDeliveryProvider`; resolve the live `5Post` API integration (or temporarily hide it from production config); add Russian Post and Ozon Delivery, plus Belarus (`BY`) support in `views.py` and `CdekProvider`.
  - Add signed access tokens to `/marketplace/orders/<id>/` and `/api/orders/<id>/sync/` (eliminate IDOR).
  - Fix `deploy/Dockerfile` (remove nonexistent `COPY packages`, properly install `marketbase`) and serve `/static/` and `/media/` (WhiteNoise or Caddy).
  - Perform live device testing inside the actual Telegram and MAX clients (safe-area, keyboard, `BackButton`, `openLink`, dark theme).
  - Switch the Telegram bot to webhooks in production (`set_webhook` + `X-Telegram-Bot-Api-Secret-Token`).
  - Replace commented-out `artmarket/requirements.txt` with a version synchronized with `pyproject.toml`.
- **Stage 4 (OpenSpec SDD / TDD):**
  - Install Node.js/npm (or `@fission-ai/openspec`) and migrate legacy `artmarket/openspec/project.md` to modern `openspec/config.yaml`.
  - Initialize `marketbase/openspec/` with baseline specs covering all contracts (`payments`, `delivery`, `messengers`, `notifications`, `django_app`).
  - Add contract specs and tests for new providers and security scenarios (IDOR, CSP, rate limits).
