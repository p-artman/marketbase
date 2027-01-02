# Tasks: Phase 3 IE/LLC Integrations (`marketbase`)

- [x] Implement `TBankKassaProvider`, `compute_tbank_token`, `resolve_tbank_tax`, and register `'tbank'`/`'tinkoff'`.
- [x] Add `SupplierInfo` and `agent_type` to `Fz54ReceiptStrategy`, `YooKassaProvider`, and `SplitPaymentsRouting`.
- [x] Implement `YandexDeliveryProvider` and `DeliveryWebhookVerificationError`, register `'yandex_delivery'` aliases.
- [x] Remove `BoxberryProvider` and generate forward migration `0005_alter_warehouse_supported_providers.py`.
- [x] Add `tbank` and `yandex_delivery` sections/checks/webhooks to `/admin/service-setup/` (12 sections).
- [x] Add unit tests (`test_tbank_unit.py`, `test_yandex_delivery_unit.py`), update OpenSpec & bilingual docs.
