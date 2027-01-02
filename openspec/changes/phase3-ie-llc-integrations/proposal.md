# Change Proposal: Phase 3 IE/LLC Integrations Foundation (`marketbase`)

## Why
Prepare `marketbase` for future graduation from self-employed (НПД) mode to IE/LLC marketplace operations without breaking Phase 1/2 defaults:
- Add `TBankKassaProvider` (Т-Касса / EACQ v2) with Multi-settlements `Shops`, SBP `GetQr`, and 54-FZ agency receipts.
- Extend `Fz54ReceiptStrategy`, `YooKassaProvider`, and `SplitPaymentsRouting` with `agent_type`, `SupplierInfo`, and `platform_fee_amount`.
- Add `YandexDeliveryProvider` (B2B Platform API NDD / PVZ) replacing retired Boxberry (closed `2025-10-01`).
- Remove `BoxberryProvider` cleanly (forward migration only on `demo_shop`).
- Surface `tbank` and `yandex_delivery` in `/admin/service-setup/` (12 sections total).

## Impact
- `SeparatePaymentsRouting`, `NpdReceiptStrategy`, and `DEFAULT_ENABLED_DELIVERY_PROVIDERS = ('cdek', 'russian_post', 'ozon_delivery')` remain unchanged defaults.
- All secrets continue to use env/vault/fernet references only.
