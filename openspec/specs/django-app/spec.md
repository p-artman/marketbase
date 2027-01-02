# Django App Core, Cart, Middleware & Views Specification

## Purpose
Defines reusable Django abstract models (including `AbstractOrder.access_token` and unique `AbstractNpdIncomeRecord.payment_id`), `BaseCart` session management, `AdaptiveCookieMiddleware`, `MiniAppSecurityHeadersMiddleware`, base `ModelAdmin` classes, URLs, and generic endpoints.

## Requirements

### Requirement: Abstract Order Access Token and Payment Uniqueness
`AbstractOrder` MUST assign a URL-safe `access_token` via `generate_order_access_token()` (`unique=True`, `db_index=True`, `editable=False`) and expose constant-time `verify_access_token()`. `AbstractOrder.payment_id` and `AbstractOrderPayment.payment_id` MUST be indexed, and `AbstractNpdIncomeRecord.payment_id` MUST be unique.

#### Scenario: Constant-time token verification
- **GIVEN** an `AbstractOrder` instance with a generated `access_token`
- **WHEN** `verify_access_token()` is tested with exact, mutated, empty, and `None` values
- **THEN** only the exact token MUST return `True`.

### Requirement: BaseCart Zero-Write Read-Only Initialization
`BaseCart.__init__()` MUST NOT mark `request.session` as modified or rewrite `settings.CART_SESSION_ID` when the session cart is absent or already normalized and no messenger cart merge occurred.

#### Scenario: Read-only GET avoids session UPDATE
- **GIVEN** an empty session or an already-normalized cart dict
- **WHEN** `BaseCart(request)` is constructed
- **THEN** `session.modified` MUST remain `False`
- **AND** `add()`, `remove()`, and `clear()` MUST persist changes and keep `session_cart_count()` accurate.

### Requirement: Security Headers and Adaptive Cookie Middleware
`MiniAppSecurityHeadersMiddleware` MUST enforce `X-Frame-Options: DENY` and `frame-ancestors 'none'` only on exact `/admin` or `/admin/...` paths, emit `object-src 'none'; base-uri 'self'` on all responses, and allow Telegram/MAX `frame-ancestors` on storefront paths. `AdaptiveCookieMiddleware` MUST downgrade `Secure`/`SameSite=None` to non-secure `Lax` over plain HTTP.

#### Scenario: Non-admin path starting with /admin is not misclassified
- **GIVEN** a request to `/administrator-help/`
- **WHEN** `MiniAppSecurityHeadersMiddleware` processes it
- **THEN** `X-Frame-Options` MUST NOT be forced to `DENY`
- **AND** CSP MUST still include `object-src 'none'` and `base-uri 'self'`.

### Requirement: Atomic Webhooks, Session Rotation and PD-Minimized Alerts
`bind_messenger` MUST call `session.cycle_key()` and pop `bsl_messenger_cart_loaded` on identity change. `yookassa_webhook_handler` MUST wrap state transitions in `transaction.atomic()` with `select_for_update()` and omit raw verification exceptions in HTTP `403`. `notify_order_paid` MUST omit `shipping_address` from chat text. `quote_delivery` MUST validate `weight_grams` in `1..500000` and hide `str(e)` on HTTP `502`.

#### Scenario: Duplicate webhook notifies once without shipping address
- **GIVEN** a pending `Order` with `payment_id` and `shipping_address`
- **WHEN** `yookassa_webhook_handler` receives `payment.succeeded` twice
- **THEN** messenger notification MUST fire once and MUST NOT include `shipping_address`.

#### Scenario: Out-of-range weight rejected in quote_delivery
- **GIVEN** a POST request to `quote_delivery` with `weight_grams` set to `0`, `-5`, `'abc'`, or `500001`
- **WHEN** the view validates input
- **THEN** it MUST return HTTP `400`.

### Requirement: Abstract Packaging Dimensions and Webhook Event Log
`AbstractProduct` MUST define `length_mm`, `width_mm`, `height_mm`, and `is_fragile`. `AbstractOrder` and `AbstractOrderPayment` MUST store `payment_provider`. `AbstractWebhookEventLog` MUST capture `(direction, provider, external_event_id, payload_hash, signature_valid, processing_status, processed_at)` for idempotent webhook processing.

#### Scenario: Product defaults use dynamic delivery registry
- **GIVEN** an `AbstractProduct` subclass without a warehouse override
- **WHEN** `get_effective_delivery_providers()` is called
- **THEN** it MUST return `get_enabled_delivery_providers()` minus `disabled_delivery_providers` (excluding deprecated `boxberry` by default).

### Requirement: Abstract Phase 2 Seller Credentials, SubOrder and ShipmentRecord
`market_base.django_app.models` MUST provide `AbstractSellerPaymentAccount` (rejecting plaintext secrets and forbidden secret keys in `extra_config`, exposing `build_provider_config()`), `AbstractSubOrder`, and `AbstractShipmentRecord` (with `is_terminal`), paired with `BaseSellerPaymentAccountAdmin`, `BaseSubOrderAdmin`, and `BaseShipmentRecordAdmin`.

#### Scenario: SellerPaymentAccount rejects plaintext secret and builds isolated config
- **GIVEN** concrete `SellerPaymentAccount` in `examples/demo_shop`
- **WHEN** saved with plaintext `secret_ref='raw-secret'` vs `'env://DEMO_RK_PW1'` and `secondary_secret_ref='env://DEMO_RK_PW2'`
- **THEN** the plaintext save MUST raise `ValidationError`
- **AND** `build_provider_config()` MUST return an isolated `robokassa` dict.

### Requirement: T-Bank Seller Account Config and Clean Warehouse Help Text
`AbstractSellerPaymentAccount.build_provider_config()` MUST return `terminal_key` and resolved `password` for `provider='tbank'` using non-plaintext secret references. `AbstractWarehouse.supported_providers` help text MUST reflect active carriers (`cdek, russian_post, ozon_delivery, yandex_delivery`) without referencing retired `boxberry`, backed by a forward migration without rewriting historical migrations.

#### Scenario: T-Bank SellerPaymentAccount resolves env secret
- **GIVEN** a `SellerPaymentAccount(provider='tbank', merchant_id='TermFromAccount', secret_ref='env://TBANK_TEST_ACCT_PW')`
- **WHEN** `build_provider_config()` executes with `TBANK_TEST_ACCT_PW` set
- **THEN** it MUST return `{'terminal_key': 'TermFromAccount', 'password': ..., ...}` without storing plaintext secrets.

### Requirement: Pluggable Storefront Theme Engine and Channel Resolution
`market_base.django_app.themes` MUST provide `ThemeDefinition`, `ThemeRegistry`, built-in `classic` (default fallback) and `soul_editorial` («Тёплая галерея (SOUL)») themes, `detect_storefront_channel()`, `resolve_storefront_theme()`, `resolve_theme_template()`, and the `storefront_theme()` context processor with zero DB queries and zero session writes. `MINIAPP_THEME` MUST inherit `STOREFRONT_THEME` when empty and override Telegram/MAX channels independently when configured. Live preview via `?theme=<slug>` MUST validate against the registry and safely ignore unknown or malformed slugs.

#### Scenario: Unknown or malformed preview slugs safely fall back
- **GIVEN** `STOREFRONT_THEME='classic'` and a request to `/marketplace/?theme=../../etc/passwd`
- **WHEN** `resolve_storefront_theme()` runs
- **THEN** it MUST return `theme.slug == 'classic'` with `is_preview is False` and zero raised errors.

#### Scenario: Independent Mini App theme override
- **GIVEN** `STOREFRONT_THEME='soul_editorial'` and `MINIAPP_THEME='classic'`
- **WHEN** requests arrive on `/marketplace/`, `/marketplace/max/`, and `/marketplace/?channel=telegram`
- **THEN** Web MUST resolve `'soul_editorial'` while MAX and Telegram MUST resolve `'classic'`.

### Requirement: Plain-Russian Seller Field Hints and Drop-Off PVZ Terminology
`AbstractSeller` MUST provide clear plain-Russian `help_text` on `default_vat_rate` (explaining NPD «Без НДС» vs USN/OSN rates) and `yookassa_shop_id` (location in YooKassa dashboard and optionality). `AbstractWarehouse` and `seller_wizard` MUST clearly distinguish **«Пункты отправки (ПВЗ)»** from future **«Склады отгрузки»** (warehouse stock), backed by a forward migration in `examples/demo_shop`.

#### Scenario: AbstractSeller hints and AbstractWarehouse verbose names match UX contract
- **GIVEN** the concrete `Seller` and `Warehouse` models in `examples/demo_shop`
- **WHEN** field `help_text` and model `Meta.verbose_name` are inspected
- **THEN** `default_vat_rate.help_text` MUST mention `НПД` and `Без НДС`, `yookassa_shop_id.help_text` MUST mention `ЮKassa`, and `Warehouse._meta.verbose_name` MUST equal `'Пункт отправки (ПВЗ)'`.
