# Design: Delivery & Payments Integrations (Phases 1–2 + Optional Enhancements)

> **Change ID:** `delivery-payments-integrations-phases`
> **Status:** Implemented (Phase 1, Phase 2, Core Optional Enhancements)

## 1. Architecture Summary

```text
market_base/
├── core/
│   ├── types.py          # Address (country_code, pvz_code, is_pvz), Parcel (declared_value, is_fragile)
│   └── secrets.py        # validate_secret_ref, encrypt/decrypt_secret_fernet, resolve_secret_ref/payload
├── delivery/
│   ├── protocol.py       # DeliveryProvider + DeliveryWebhookEvent
│   ├── factory.py        # Dynamic registry (cdek, russian_post, ozon_delivery; boxberry deprecated)
│   ├── cdek.py           # RU/BY cities, PVZ (with lat/lon), rates, shipment, label, cancel, webhook
│   ├── russian_post.py   # Otpravka + tariff.pochta.ru fallback, RU/BY (112), f7pdf/f103pdf, tracking
│   ├── ozon_delivery.py  # RU-only OAuth2 client_credentials, PVZ-only check, mm dimensions
│   └── fake.py           # RU/BY offline fake with lat/lon coordinates
├── payments/
│   ├── protocol.py       # SplitTransfer, verify_webhook, refund, ack_body/ack_content_type
│   ├── factory.py        # Multi-gateway registry, config= isolation, SellerPaymentAccount resolution
│   ├── yookassa.py       # tax_mode (npd_manual|yookassa_checks|fz54), IP check, lock-scoped SDK creds
│   ├── robokassa.py      # SHA-256 SignatureValue, Robochecks SMZ JSON, ResultURL OK{InvId}, OpStateExt
│   └── prodamus.py       # [Optional, PRODAMUS_ENABLED=false] HMAC-SHA256 Sign, foreign Visa/MC
├── messengers/
│   └── telegram.py       # [Optional, TELEGRAM_NATIVE_PAYMENTS_ENABLED=false] send_invoice helpers
├── notifications/
│   ├── console.py        # send_delivery_status, send_seller_dispatch_reminder
│   └── django_smtp.py    # send_delivery_status, send_seller_dispatch_reminder (masked email logs)
└── django_app/
    ├── models.py         # AbstractWebhookEventLog, AbstractSellerPaymentAccount, AbstractSubOrder, AbstractShipmentRecord
    └── admin.py          # BaseWebhookEventLogAdmin, BaseSellerPaymentAccountAdmin, BaseSubOrderAdmin, BaseShipmentRecordAdmin
```

## 2. Key Design Constraints

1. **Zero plaintext secrets in DB:** `validate_secret_ref()` strictly enforces `env://`, `vault://`, or `fernet://`. `AbstractSellerPaymentAccount.clean()` also blocks secret-like keys inside `extra_config` (`password`, `password_1`, `password_2`, `secret`, `secret_key`, `token`, `api_key`).
2. **Optional `cryptography` dependency:** `cryptography>=42.0.0` is exposed under `[project.optional-dependencies] crypto`; `encrypt_secret_fernet`/`decrypt_secret_fernet` accept an injectable `fernet_cls` for zero-dependency offline unit tests.
3. **Feature-flagged optional gateways:** `ProdamusProvider` is excluded from `get_enabled_payment_providers()` unless `PRODAMUS_ENABLED=true`, and raises `PaymentError` on `create_payment()` when disabled. Native Telegram Payments stay behind `TELEGRAM_NATIVE_PAYMENTS_ENABLED=false`.
4. **Backwards compatibility:** `EmailNotifier` protocol remains unchanged; legacy `yookassa_shop_id` + `set_payment_provider(..., shop_id=...)` resolution keeps working alongside `SellerPaymentAccount`.
