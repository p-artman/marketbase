# Delta Spec: Payments (Phase 3)

## ADDED Requirements

### Requirement: T-Bank Kassa Provider with Multi-Settlements and 54-FZ Agency Receipts
`TBankKassaProvider` (`tbank`, alias `tinkoff`) MUST implement `Init`, `GetState`, `GetQr` (SBP), and `Cancel`/refund with exact SHA-256 `Token` signing/verification over sorted root scalar fields plus `Password` (excluding `DATA`, `Receipt`, `Shops`, `Token`, and `None`), supporting `Shops` splits, direct mode, and 54-FZ agency `Receipt` items (`AgentData`/`SupplierInfo`) including USN 5%/7% and 2026+ 22%/22/122 VAT rates.

#### Scenario: Split Init and webhook token verification
- **GIVEN** `TBankKassaProvider` and `SplitPaymentsRouting(enabled=True, agency_mode=True)`
- **WHEN** `create_payments()` runs and `parse_webhook()` handles valid vs forged tokens
- **THEN** `Init` MUST include `Shops` and agency `Receipt`, valid webhooks MUST return `ack_body='OK'`, and forged tokens MUST raise `WebhookVerificationError`.

### Requirement: YooKassa Split Transfers and 54-FZ Agency Receipt Fields
`Fz54ReceiptStrategy` and `YooKassaProvider` MUST forward `agent_type`, INN-validated `SupplierInfo`, and `platform_fee_amount` while keeping `SeparatePaymentsRouting` and `NpdReceiptStrategy` as defaults.

#### Scenario: Agency receipt fields pass through SplitPaymentsRouting
- **GIVEN** `YooKassaProvider(tax_mode='fz54', tax_system_code=2)` and `SplitPaymentsRouting(enabled=True, agency_mode=True)`
- **WHEN** `create_payments()` executes
- **THEN** `transfers` MUST include `platform_fee_amount` and `receipt.items` MUST include `agent_type` and `supplier`.
