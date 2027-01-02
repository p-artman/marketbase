# Tasks: Delivery & Payments Integrations (Phases 1–2 + Optional Enhancements)

> **Change ID:** `delivery-payments-integrations-phases`

## Phase 1: MVP for 1 NPD Seller (RU + BY)
- [x] Extend `Address` and `Parcel` DTOs in `market_base/core/types.py`.
- [x] Dynamic delivery registry in `market_base/delivery/factory.py` excluding deprecated `boxberry`.
- [x] Update `CdekProvider` for `RU`/`BY`, label, cancel, and webhook parsing.
- [x] Add `RussianPostProvider` (`otpravka-api.pochta.ru` + `tariff.pochta.ru` fallback, `RU`/`BY`).
- [x] Add `OzonDeliveryProvider` (`api-delivery.ozon.ru`, OAuth 2.0, PVZ-only enforcement, RU).
- [x] Multi-gateway payment registry with isolated `config=` instantiation.
- [x] Remove hardcoded OSNO `tax_system_code=1` in `YooKassaProvider`; parameterize `tax_mode`.
- [x] Add `RobokassaProvider` (SHA-256 `SignatureValue`, Robochecks SMZ JSON, `ResultURL`, `OpStateExt`).
- [x] Add `AbstractWebhookEventLog`, `BaseWebhookEventLogAdmin`, packaging fields, and `demo_shop` migration `0003`.

## Phase 2: Multi-Seller NPD Without Legal Entity
- [x] Add `market_base/core/secrets.py` (`env://`, `vault://`, `fernet://` + optional `crypto` extra).
- [x] Support `fernet://` and `SellerPaymentAccount.build_provider_config()` in `payments/factory.py`.
- [x] Add `AbstractSellerPaymentAccount`, `AbstractSubOrder`, `AbstractShipmentRecord` + base admins.
- [x] Add concrete models/admins and migration `0004` in `examples/demo_shop`.
- [x] Add `send_delivery_status()` and `send_seller_dispatch_reminder()` notification helpers.

## Core Practical Optional Enhancements
- [x] Add `ProdamusProvider` behind `PRODAMUS_ENABLED` (default `false`) with HMAC-SHA256 `Sign`.
- [x] Add `TelegramPlatform.send_invoice()`, `answer_pre_checkout_query()`, `parse_successful_payment()` behind `TELEGRAM_NATIVE_PAYMENTS_ENABLED` (default `false`).
- [x] Add `lat`/`lon` coordinates to pickup points in `CdekProvider`, `RussianPostProvider`, `OzonDeliveryProvider`, and `FakeDeliveryProvider`.

## Deploy & Service Setup Assistant
- [x] Add `service_tools.py` (10 integration sections, masking/redaction, atomic `.env` writer with backup and no-wipe semantics, optional Fernet vault, 11 per-service health checks, webhook URL generator, Telegram HTTPS webhook registration, deploy steps, safe allowlisted restart).
- [x] Add `service_admin.py` + `service_setup.html` mounted at `/admin/service-setup/` via `install_db_admin()`.
- [x] Add root launcher scripts `setup_assistant.bat`, `setup_assistant.sh`, and `run_setup_assistant.py`.

## Phase 3: Deferred (IE/LLC Entity & B2B Contracts Required)
- [ ] `TBankKassaProvider` (Init, GetState, GetQr SBP, Multi-settlements, 54-FZ agency receipts).
- [ ] `YandexDeliveryProvider` (B2B platform API + webhooks) and removal of deprecated `BoxberryProvider`.
- [ ] `DpdProvider` (RU -> BY EAEU corporate contract).
- [ ] `MonetaSplitProvider`, `TochkaNominalAdapter`, `CloudPaymentsProvider`, `PayKeeperProvider`, `SbpDirectProvider`.
