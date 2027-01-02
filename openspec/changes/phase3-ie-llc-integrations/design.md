# Design: Phase 3 IE/LLC Integrations (`marketbase`)

## Payments
- `market_base.payments.tbank.TBankKassaProvider` implements `Init`, `GetState`, `GetQr`, `Cancel`/refund, and webhook verification (`OK` `text/plain`).
- `compute_tbank_token` signs sorted root scalar fields + `Password` (lowercased booleans, excluding `Token`, `None`, and nested dicts/lists like `DATA`, `Receipt`, `Shops`).
- `resolve_tbank_tax` maps `VatRate` enum, string keys, and YooKassa codes `1..12` including `vat5`, `vat7`, `vat105`, `vat107`, `vat22`, and `vat122`.
- `SupplierInfo` validates Russian INNs and enforces `agent_type` whenever supplier details are emitted in YooKassa or T-Bank 54-FZ receipts.
- `SplitPaymentsRouting` remains disabled by default; when explicitly enabled, it checks `TBANK_MULTICALC_ENABLED` for T-Bank or `YOOKASSA_SPLIT_PAYMENTS_ENABLED` for YooKassa and supports `agency_mode=True`.

## Delivery
- `market_base.delivery.yandex_delivery.YandexDeliveryProvider` targets prod (`b2b-authproxy.taxi.yandex.net`) and sandbox (`b2b.taxi.tst.yandex.net`) with Bearer OAuth auth, RU-only guards, offline `YD_*` float coordinates fallback, and `ORDER_STATUS_UPDATED` verification (shared secret, Bearer, HS256 JWT, HMAC-SHA256).
- `market_base.delivery.boxberry` is deleted and removed from `factory.py`; `demo_shop` receives forward migration `0005_alter_warehouse_supported_providers.py`.

## Admin Service Setup
- `SERVICE_SECTIONS` grows from 10 to 12 (`tbank` and `yandex_delivery`), with redacted health checks and webhook URLs.
