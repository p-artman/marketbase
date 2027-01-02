# Delta Spec: Admin Database Tools & Service Setup (Phase 3)

## ADDED Requirements

### Requirement: Phase 3 IE/LLC Sections in Service Setup Assistant
`SERVICE_SECTIONS` MUST expose 12 sections including `tbank` and `yandex_delivery` (noting Boxberry retirement), redacted health checks, and webhook URLs for `/api/webhooks/payment/tbank/` and `/api/webhooks/delivery/yandex_delivery/`.

#### Scenario: Unconfigured Phase 3 checks skip cleanly and redact tokens on error
- **GIVEN** `run_service_check()` for `'tbank'` and `'yandex_delivery'`
- **WHEN** invoked with empty config or failing mocked request
- **THEN** empty config MUST return `status='skipped'` and error messages MUST redact secret tokens.
