# Notifications & Email Privacy Specification

## Purpose
Defines the `EmailNotifier` protocol, `OrderEmailPayload` DTO (with optional `order_url`), `ConsoleEmailNotifier`, `DjangoEmailNotifier` (with 152-FZ email masking), and notifier factory helpers.

## Requirements

### Requirement: Pluggable Email Notifier Factory
`get_email_notifier()` and `set_email_notifier()` MUST resolve `ConsoleEmailNotifier` or `DjangoEmailNotifier` cleanly while honoring test overrides.

#### Scenario: Console notifier outputs structured confirmation and receipt
- **GIVEN** `ConsoleEmailNotifier` is active
- **WHEN** `send_order_confirmation()` and `send_payment_receipt()` are called with `OrderEmailPayload`
- **THEN** both MUST complete without opening any SMTP connection and log the subject and order ID.

### Requirement: 152-FZ Email Masking and Tokenized Order URLs
`mask_email()` MUST mask local email parts (`b***@example.com` or `***` for invalid inputs). `DjangoEmailNotifier` MUST log only masked emails, append `payload.order_url` when provided, and skip sending when recipient email is empty.

#### Scenario: Confirmation email includes order URL and masks log output
- **GIVEN** an `OrderEmailPayload` with `to_email='secret.buyer@example.com'` and `order_url='https://shop.example.ru/orders/42/?token=abc'`
- **WHEN** `DjangoEmailNotifier.send_order_confirmation()` runs with mocked `send_mail`
- **THEN** the email body MUST include the tokenized `order_url`
- **AND** logs MUST contain `s***@example.com` and MUST NOT contain `secret.buyer@example.com`.

#### Scenario: Empty recipient is safely skipped
- **GIVEN** an `OrderEmailPayload` with `to_email=''`
- **WHEN** `DjangoEmailNotifier.send_order_confirmation()` runs
- **THEN** `send_mail` MUST NOT be called.

### Requirement: Django 6.1+ MAILERS Compatibility
When `settings.MAILERS` is configured, `DjangoEmailNotifier` MUST dispatch via `send_mail(..., using=self.using)` without deprecated `fail_silently` or global `EMAIL_*` settings, emitting zero `RemovedInDjango2028Warning`.

#### Scenario: Configured MAILERS uses alias without deprecation warning
- **GIVEN** Django settings defining `MAILERS`
- **WHEN** `DjangoEmailNotifier(using='default').send_order_confirmation()` runs
- **THEN** `send_mail` MUST be called with `using='default'` and without `fail_silently`
- **AND** zero `RemovedInDjango2028Warning` warnings MUST be emitted.

### Requirement: Delivery Status and Seller Dispatch Reminder Helpers
`ConsoleEmailNotifier` and `DjangoEmailNotifier` MUST implement `send_delivery_status()` and `send_seller_dispatch_reminder()` while preserving the existing `EmailNotifier` protocol for backwards compatibility.

#### Scenario: Delivery status and seller dispatch reminder emails format cleanly
- **GIVEN** `ConsoleEmailNotifier` and `DjangoEmailNotifier` with mocked `send_mail`
- **WHEN** `send_delivery_status()` and `send_seller_dispatch_reminder()` run
- **THEN** buyer email MUST include tracking number and masked log output
- **AND** seller email MUST include sub-order reference and dispatch deadline.
