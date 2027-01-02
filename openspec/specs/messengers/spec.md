# Messengers & Mini App Auth Specification

## Purpose
Defines `MessengerPlatform`, `MessengerUser`, simultaneous multi-platform factory resolution, `TelegramPlatform`, `MaxPlatform`, and Ministry of Digital Development TLS CA handling (`max_ssl.py`).

## Requirements

### Requirement: Simultaneous Multi-Platform Factory Resolution
`get_messenger_platform(name=None)` and `set_messenger_platform(platform, name=...)` MUST allow Telegram and MAX platforms to operate concurrently without overriding each other.

#### Scenario: Named overrides stay isolated
- **GIVEN** distinct mocks registered for `name='telegram'` and `name='max'`
- **WHEN** `get_messenger_platform('telegram')` and `get_messenger_platform('max')` are called
- **THEN** each MUST return its own registered instance.

### Requirement: Strict initData HMAC-SHA256 and auth_date Validation
Both `TelegramPlatform.validate_init_data()` and `MaxPlatform.validate_init_data()` MUST verify HMAC-SHA256 signatures with `hmac.compare_digest`, reject missing/zero/non-numeric/expired/future (>300s) `auth_date`, and safely parse `user` JSON. `MaxPlatform` MUST decode fragment `WebAppData` only once so literal `%` characters remain intact.

#### Scenario: Literal percent in MAX user name survives validation
- **GIVEN** signed MAX `#WebAppData=...` containing `first_name: "100% Art"`
- **WHEN** `MaxPlatform.validate_init_data()` validates the fragment
- **THEN** the returned `MessengerUser.first_name` MUST equal `'100% Art'`.

#### Scenario: Empty or mismatched webhook secret fails closed
- **GIVEN** either `TelegramPlatform.verify_webhook_secret()` or `MaxPlatform.verify_webhook_secret()`
- **WHEN** the expected or received secret is empty or differs
- **THEN** it MUST return `False`.

### Requirement: MAX API, Webhook Subscriptions and TLS CA Bundle
`MaxPlatform` MUST expose webhook management (`subscribe_webhook`, `get_subscriptions`, `unsubscribe_webhook`), messaging (`get_me`, `get_updates`, `send_message`, `notify_user`), and keyboards (`shop_keyboard`, `shop_keyboard_link_fallback`), retrying transient HTTP `429/502/503/504` responses. `max_ssl.ssl_verify_arg()` MUST honor `MAX_SSL_VERIFY=false` or `MAX_SSL_CA_BUNDLE` and clean up temporary `.pem` bundles at exit.

#### Scenario: Custom CA path and disabled verification modes
- **GIVEN** `MAX_SSL_VERIFY=false` or a valid `MAX_SSL_CA_BUNDLE` path
- **WHEN** `ssl_verify_arg()` is invoked
- **THEN** it MUST return `False` for disabled verification or the configured CA bundle path.

### Requirement: Optional Native Telegram Payments Helpers
`TelegramPlatform` MUST expose `send_invoice()`, `answer_pre_checkout_query()`, and `parse_successful_payment()` behind the `is_telegram_native_payments_enabled()` feature flag (default `False`), converting RUB prices to integer minor units (kopecks).

#### Scenario: Native invoice converts RUB amount to kopecks
- **GIVEN** a `TelegramPlatform` with mocked `requests.post`
- **WHEN** `send_invoice()` is called with `prices=[{'label': 'Item', 'price_rub': '1250.50'}]` and `provider_token='tok'`
- **THEN** the JSON body posted to `/sendInvoice` MUST contain `prices[0]['amount'] == 125050`
- **AND** `parse_successful_payment()` MUST return `Decimal('1250.50')`.
