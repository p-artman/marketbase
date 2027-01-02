# Payments Integrations Delta Specification

> **Change ID:** `delivery-payments-integrations-phases`

## ADDED Requirements

### Requirement: Isolated Multi-Gateway and Per-Seller Provider Construction
`market_base.payments.factory` MUST support `yookassa`, `robokassa`, `prodamus`, and `fake` concurrently, allow isolated `config=` instantiation without mutating global credentials, and resolve sellers exposing `get_payment_account()`.

#### Scenario: Separate seller credentials stay isolated
- **GIVEN** two sellers returning distinct `SellerPaymentAccount` configs
- **WHEN** `get_payment_provider(seller=s1)` and `get_payment_provider(seller=s2)` run
- **THEN** each provider MUST hold its own independent merchant credentials.

### Requirement: Feature-Flagged Prodamus Foreign Card Adapter
`ProdamusProvider` MUST be disabled by default (`PRODAMUS_ENABLED=false`), excluded from active checkout gateways while disabled, and validate incoming `Sign` HMAC-SHA256 headers in constant time.

#### Scenario: Tampered Prodamus webhook signature is rejected
- **GIVEN** an enabled `ProdamusProvider` with a known secret key
- **WHEN** `parse_webhook()` receives a payload with an invalid `Sign` header
- **THEN** it MUST raise `WebhookVerificationError`.
