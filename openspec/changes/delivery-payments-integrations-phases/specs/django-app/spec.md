# Django App Phase 2 Models Delta Specification

> **Change ID:** `delivery-payments-integrations-phases`

## ADDED Requirements

### Requirement: Secret-Safe Seller Payment Accounts and Logistics Records
`market_base.django_app.models` MUST provide `AbstractWebhookEventLog`, `AbstractSellerPaymentAccount` (strictly disallowing plaintext secrets in `secret_ref`, `secondary_secret_ref`, and `extra_config`), `AbstractSubOrder`, and `AbstractShipmentRecord`.

#### Scenario: Plaintext credentials cannot be saved to SellerPaymentAccount
- **GIVEN** a concrete `SellerPaymentAccount` row with `secret_ref='raw_password'`
- **WHEN** `clean()` or `save()` is invoked
- **THEN** Django MUST raise `ValidationError`.
