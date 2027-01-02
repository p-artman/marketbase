# Messengers Native Telegram Payments Delta Specification

> **Change ID:** `delivery-payments-integrations-phases`

## ADDED Requirements

### Requirement: Feature-Flagged Native Telegram Payments
`TelegramPlatform` MUST remain off by default for native payments (`TELEGRAM_NATIVE_PAYMENTS_ENABLED=false`) and expose `send_invoice()`, `answer_pre_checkout_query()`, and `parse_successful_payment()` for optional in-chat payments.

#### Scenario: Invoice amount conversion preserves kopeck precision
- **GIVEN** `TelegramPlatform` with mocked `requests.post`
- **WHEN** `send_invoice()` sends `price_rub='499.90'`
- **THEN** the outgoing Telegram payload MUST contain integer `amount=49990`.
