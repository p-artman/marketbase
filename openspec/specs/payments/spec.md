# Payments, Receipts, Splitting & Routing Specification

## Purpose
Governs `PaymentProvider` adapters (`YooKassaProvider`, `RobokassaProvider`, `ProdamusProvider`, `TBankKassaProvider`, `FakePaymentProvider`), 422-FZ NPD vs 54-FZ 2027 receipt strategies (including agency tags `agent_type`/`supplier_info`), deterministic idempotency keys, multi-seller order splitting, payment routing (`SeparatePaymentsRouting` default, `SplitPaymentsRouting` opt-in), and the legacy `market_base.backend.payment_handler` shim.

## Requirements

### Requirement: Deterministic Idempotency Keys and Provider Factory
The package MUST construct deterministic idempotency keys via `build_idempotency_key(order_id, part_id, attempt)` and cache per-seller providers via `get_payment_provider(seller=...)`, `set_payment_provider()`, and `clear_payment_provider_cache()`.

#### Scenario: Repeated create_payment reuses idempotency key without duplicate charge
- **GIVEN** a `FakePaymentProvider` and key from `build_idempotency_key('10', '1', 1)`
- **WHEN** `create_payment()` is invoked twice with the same key
- **THEN** both calls MUST return the same `payment_id` and `confirmation_url`.

### Requirement: YooKassa API Verification and Production IP Check Default
`YooKassaProvider` MUST re-verify incoming webhooks via the official API, defend `_extract_client_ip()` against `X-Forwarded-For` spoofing on direct public peers, and default `verify_webhook_ip` to `True` when Django `settings.configured` and `DEBUG=False`.

#### Scenario: Forged webhook or untrusted source IP is rejected
- **GIVEN** `YooKassaProvider` with `verify_webhook_ip=True`
- **WHEN** `parse_webhook()` receives a request from an IP outside YooKassa ranges
- **THEN** it MUST raise `WebhookVerificationError`.

### Requirement: Separate Receipt Strategies for NPD vs 54-FZ Sellers
`NpdReceiptStrategy` MUST omit the 54-FZ `receipt` block and record gross income idempotently via `ManualNpdRegistrar` (using `get_or_create` + `IntegrityError` fallback and masked email logs). `Fz54ReceiptStrategy` MUST validate real customer contacts (`validate_real_customer_contact`) and exact line-sum equality before API submission.

#### Scenario: Duplicate NPD registration stays idempotent
- **GIVEN** `ManualNpdRegistrar` backed by a DB record model with unique `payment_id`
- **WHEN** `register_income()` is called twice for the same `payment_id`
- **THEN** only one database record MUST exist and both calls MUST return that record.

#### Scenario: Fake buyer email or phone is rejected
- **GIVEN** placeholder contacts like `test@example.com` or `+70000000000`
- **WHEN** `validate_real_customer_contact()` is called
- **THEN** it MUST raise `ReceiptValidationError`.

### Requirement: Multi-Seller Order Splitting and Routing
`split_order_by_seller()` MUST allocate shipping proportionally with exact kopek rounding and group items by seller. `SeparatePaymentsRouting` MUST be default; `SplitPaymentsRouting` MUST raise `SplitPaymentsDisabledError` unless explicitly enabled.

#### Scenario: Disabled split routing fails closed
- **GIVEN** `SplitPaymentsRouting(enabled=False, platform_provider=...)`
- **WHEN** `create_payments()` is called
- **THEN** it MUST raise `SplitPaymentsDisabledError`.

### Requirement: Legacy Backend Payment Handler Compatibility
`YooMoneyPaymentHandler` and `get_payment_handler()` in `market_base.backend.payment_handler` MUST preserve bot-facing method signatures (`create_payment`, `get_payment_status`, `process_webhook`, `create_test_payment`) delegating to the active `PaymentProvider`.

#### Scenario: Payment handler delegates cleanly to fake provider
- **GIVEN** a `YooMoneyPaymentHandler` injected with `FakePaymentProvider`
- **WHEN** `create_payment()`, `get_payment_status()`, `process_webhook()`, and `create_test_payment()` run
- **THEN** each MUST return the expected normalized dict or `(payment_id, confirmation_url)` tuple.

### Requirement: Multi-Gateway Payment Registry and Parameterized Tax Mode
`market_base.payments.factory` MUST register `yookassa`, `robokassa`, and `fake` concurrently with isolated per-instance `config` construction (`get_payment_provider(name, config=...)`). `YooKassaProvider` MUST parameterize `tax_mode` (`npd_manual | yookassa_checks | fz54`) and MUST NOT silently default to OSNO `tax_system_code=1`.

#### Scenario: fz54 mode requires explicit tax_system_code
- **GIVEN** `YooKassaProvider(tax_mode='fz54', tax_system_code=None)`
- **WHEN** `create_payment()` is called without an explicit `tax_system_code`
- **THEN** it MUST raise `ReceiptValidationError`.

### Requirement: Robokassa SHA-256 Checkout, Robochecks SMZ and ResultURL Verification
`RobokassaProvider` MUST generate payment URLs signed with `SHA-256` (`MerchantLogin:OutSum:InvId[:UrlEncodedReceipt]:Password#1[:Shp_...]`), build compact Robochecks SMZ JSON receipts, verify `ResultURL` `Password#2` signatures via `hmac.compare_digest` (with optional IP filtering), respond with `OK{InvId}` `text/plain`, and query `OpStateExt` XML for status sync.

#### Scenario: Valid and forged ResultURL callbacks
- **GIVEN** a `RobokassaProvider` configured with `hash_algo='sha256'`
- **WHEN** `parse_webhook()` receives a valid `SignatureValue` vs a tampered one
- **THEN** the valid callback MUST return `WebhookEvent(status='success', ack_body='OK{InvId}', ack_content_type='text/plain')`
- **AND** the tampered callback MUST raise `WebhookVerificationError`.

### Requirement: Optional Prodamus Adapter Behind Feature Flag
`ProdamusProvider` MUST remain disabled by default (`PRODAMUS_ENABLED=false`, excluded from `get_enabled_payment_providers()`), generate canonical HMAC-SHA256 signed payment links when enabled, and verify incoming `Sign` headers via `hmac.compare_digest` returning `OK` (`text/plain`) ack.

#### Scenario: Disabled Prodamus rejects checkout while valid Sign webhook verifies
- **GIVEN** `ProdamusProvider(enabled=False)` and `ProdamusProvider(shop_url='https://demo.payform.ru', secret_key='sec', enabled=True)`
- **WHEN** `create_payment()` is called while disabled and `parse_webhook()` is called with valid vs invalid `Sign` header
- **THEN** disabled `create_payment()` MUST raise `PaymentError`
- **AND** valid webhook MUST return `WebhookEvent(status='success', ack_body='OK')` while invalid `Sign` MUST raise `WebhookVerificationError`.

### Requirement: Per-Seller Payment Account Factory Resolution
`market_base.payments.factory.get_payment_provider(seller=...)` MUST support sellers exposing `get_payment_account(provider)` returning an account with `build_provider_config()`, instantiating isolated provider objects without mutating global `.env` or `Configuration`.

#### Scenario: Two sellers receive isolated provider credentials
- **GIVEN** two seller objects exposing `get_payment_account()` with distinct `env://` references
- **WHEN** `get_payment_provider(seller=s1)` and `get_payment_provider(seller=s2)` run
- **THEN** each returned provider MUST carry its own isolated merchant credentials.

### Requirement: T-Bank Kassa Provider with Multi-Settlements and 54-FZ Agency Receipts
`TBankKassaProvider` (`tbank`, alias `tinkoff`) MUST implement `Init`, `GetState`, `GetQr` (SBP), and `Cancel`/refund with exact SHA-256 `Token` signing/verification over sorted root scalar parameters plus `Password` (lowercased booleans, excluding `Token`, `None`, and nested dicts/lists such as `DATA`, `Receipt`, and `Shops`). It MUST support direct non-agency payments, Multi-settlements `Shops` splits, and 54-FZ agency `Receipt` items (`AgentData`/`SupplierInfo`) with configurable VAT codes including USN 5%/7% and 2026+ 22%/22/122 rates.

#### Scenario: Multi-seller split payment signs Token excluding nested payloads and verifies webhook
- **GIVEN** `TBankKassaProvider` and `SplitPaymentsRouting(enabled=True, agency_mode=True, agent_type='commissioner')` with two IE/LLC seller parts
- **WHEN** `create_payments()` invokes `Init` (plus `GetQr` for SBP) and `parse_webhook()` receives a signed `CONFIRMED` notification vs a forged token
- **THEN** `Init` MUST carry `Shops`, `Receipt.Items` with `AgentData`/`SupplierInfo` and exact VAT codes (`vat5`, `vat22`), valid webhook MUST return `ack_body='OK'` (`text/plain`), and forged token MUST raise `WebhookVerificationError`.

### Requirement: YooKassa Split Transfers and 54-FZ Agency Receipt Fields
`Fz54ReceiptStrategy` and `YooKassaProvider` MUST support optional `agent_type` and `SupplierInfo` (`supplier`/`supplier_info`, INN-validated, requiring `agent_type` when supplier data is present) and `platform_fee_amount` on `SplitTransfer`, while keeping `SeparatePaymentsRouting` and `NpdReceiptStrategy` (no 54-FZ receipt) as the default for self-employed (NPD) sellers.

#### Scenario: Agency receipt fields pass through SplitPaymentsRouting while NPD stays receipt-free
- **GIVEN** `YooKassaProvider(tax_mode='fz54', tax_system_code=2)` with `SplitPaymentsRouting(enabled=True, agency_mode=True)` and an NPD order under `SeparatePaymentsRouting`
- **WHEN** both routing strategies build payment requests
- **THEN** the YooKassa split request MUST carry `transfers` with `platform_fee_amount` and `receipt.items[].agent_type`/`supplier`, while the NPD request MUST pass `receipt=None` and `include_receipt=False`.
