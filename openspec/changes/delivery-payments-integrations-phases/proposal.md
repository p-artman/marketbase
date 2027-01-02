# Proposal: Delivery & Payments Integrations (Phases 1–2 + Core Optional Enhancements)

> **Change ID:** `delivery-payments-integrations-phases`
> **Status:** Implemented (Phase 1, Phase 2, Core Optional Enhancements); Phase 3 Deferred (IE/LLC)
> **Updated:** `2027-01-02`
> **Reference Audit:** `artmarket/docs/audits/integrations-audit-delivery-and-payments.md`
> **Implementation Spec:** `artmarket/docs/integrations-implementation-spec.md`

## 1. Problem Statement

The initial `marketbase` library supported only a single hardcoded carrier set (`cdek`, `boxberry`, `fivepost` with RU-only CDEK), a single global payment provider singleton (YooKassa defaulting to OSNO `tax_system_code=1`), no persistent webhook idempotency log, no isolated per-seller credential references across multiple payment gateways, and no abstract models for `SubOrder` or `ShipmentRecord`.

Boxberry closed its standalone PVZ network on `2025-10-01`, Belarus (`BY`) shipping and payment needs grew, and self-employed (NPD, 422-FZ) sellers needed automated Moy Nalog receipts via Robokassa ("Робочеки СМЗ") plus safe multi-seller scaling without a marketplace legal entity.

## 2. Scope of Changes

### Phase 1 — MVP for 1 NPD Seller (RU + BY) `[Completed]`
- Extended `Address` (`country_code`, `pvz_code`, `is_pvz`) and `Parcel` (`declared_value`, `is_fragile`) DTOs.
- Dynamic delivery registry (`DEFAULT_ENABLED_DELIVERY_PROVIDERS = ('cdek', 'russian_post', 'ozon_delivery')`); deprecated `BoxberryProvider`.
- Belarus support in `CdekProvider` (`RU`/`BY`), plus `get_label`, `cancel_shipment`, `parse_webhook`.
- Added `RussianPostProvider` (`otpravka-api.pochta.ru` + `tariff.pochta.ru` fallback, `RU` & `RU -> BY` ISO `112`).
- Added `OzonDeliveryProvider` (`api-delivery.ozon.ru`, RU-only, OAuth 2.0 `client_credentials`, PVZ-only enforcement without Ozon account).
- Multi-gateway payment registry (`yookassa`, `robokassa`, `fake`) with isolated `config=` instantiation; parameterized `YooKassaProvider.tax_mode` (`npd_manual | yookassa_checks | fz54`).
- Added `RobokassaProvider` (SHA-256 `SignatureValue`, compact Robochecks SMZ JSON receipts, `ResultURL` `Password#2` verification, `OK{InvId}` ack, `OpStateExt` XML sync).
- Added `AbstractWebhookEventLog` and `BaseWebhookEventLogAdmin`; added `payment_provider` on `AbstractOrder`/`AbstractOrderPayment` and packaging dimensions on `AbstractProduct`.

### Phase 2 — Multi-Seller NPD Without Legal Entity `[Completed]`
- Added `market_base.core.secrets` (`env://`, `vault://`, `fernet://` validation & resolution; optional `cryptography` extra in `pyproject.toml` with injectable `fernet_cls`).
- Updated `AbstractSeller.get_yookassa_secret_key()` and `market_base.payments.factory` to resolve `fernet://` refs and isolated `SellerPaymentAccount` configs.
- Added `AbstractSellerPaymentAccount` (rejects plaintext secrets & forbidden keys in `extra_config`, validates INN, builds isolated `config=` dicts), `AbstractSubOrder`, `AbstractShipmentRecord` (with `is_terminal`), and corresponding base `ModelAdmin` classes + `examples/demo_shop` migration `0004`.
- Added `send_delivery_status()` and `send_seller_dispatch_reminder()` on `ConsoleEmailNotifier` and `DjangoEmailNotifier`.

### Core Practical Optional Enhancements `[Completed]`
- Added `ProdamusProvider` (`src/market_base/payments/prodamus.py`) for optional foreign Visa/Mastercard cards, disabled by default (`PRODAMUS_ENABLED=false`), with canonical HMAC-SHA256 `Sign` verification.
- Added optional native Telegram Payments helpers (`send_invoice`, `answer_pre_checkout_query`, `parse_successful_payment`) on `TelegramPlatform`, gated by `is_telegram_native_payments_enabled()` (`false` by default).
- Added `lat`/`lon` coordinates to pickup points in `CdekProvider`, `RussianPostProvider`, `OzonDeliveryProvider`, and `FakeDeliveryProvider` for Web Leaflet/OSM maps.

### Phase 3 — Deferred (Gated on IE/LLC Legal Entity & B2B Contracts)
- `TBankKassaProvider` (Multi-settlements + SBP + 54-FZ agency receipts)
- `YandexDeliveryProvider` (B2B API, full Boxberry replacement)
- `DpdProvider` (RU -> BY corporate contract)
- `MonetaSplitProvider` (Safe Deal), `TochkaNominalAdapter` (Cyclops), `CloudPaymentsProvider`, `PayKeeperProvider`, `SbpDirectProvider`
