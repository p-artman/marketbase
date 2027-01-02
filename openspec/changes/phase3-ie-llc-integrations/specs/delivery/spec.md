# Delta Spec: Delivery (Phase 3)

## ADDED Requirements

### Requirement: Yandex Delivery B2B Platform Adapter (IE/LLC)
`YandexDeliveryProvider` MUST support production and sandbox B2B hosts with Bearer OAuth auth, `RU`-only restriction, `pickup-points/list` with `YD_*` float coordinate fallback, `offers/create`, `offers/confirm`, `request/info`, `request/cancel`, `request/generate-labels`, and `ORDER_STATUS_UPDATED` verification.

#### Scenario: Invalid webhook JWT raises DeliveryWebhookVerificationError
- **GIVEN** `YandexDeliveryProvider` configured with `webhook_secret`
- **WHEN** `parse_webhook()` receives an expired JWT or bad HMAC signature
- **THEN** it MUST raise `DeliveryWebhookVerificationError`.

## REMOVED Requirements

### Requirement: Deprecated Boxberry Provider
Retired `BoxberryProvider` (closed `2025-10-01`) is removed from `market_base.delivery` and the delivery registry.

#### Scenario: Boxberry lookup fails cleanly
- **GIVEN** the updated delivery registry
- **WHEN** `get_delivery_provider('boxberry')` is called
- **THEN** it MUST raise `ValueError`.
