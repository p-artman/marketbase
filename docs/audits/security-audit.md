# Security Audit — `marketbase` (and Shared Integration Contracts)

> 🌐 **Languages:** **English** | [Русский](../ru/audits/security-audit.md)

> **Audit date:** `2027-01-01`  
> **Scope:** `p-artman/marketbase` (branch `feat/release-readiness-admin-db-audits-sdd-tdd`, commit `435ad6d`) interacting with the reference consumer `p-artman/artmarket` (`c95670a`).  
> **Document nature:** Strictly defensive source-code audit, architectural risk assessment, and remediation specifications for Stage 3. No exploits or weaponized payloads are included.  
> **Related documents:** [`docs/audits/release-readiness-audit.md`](./release-readiness-audit.md), [`docs/audits/performance-audit.md`](./performance-audit.md), `artmarket/docs/audits/security-and-performance-audit.md`.

---

## 1. Executive Summary

`marketbase` implements reusable abstract models (`django_app/models.py`), Mini App middleware (`django_app/middleware.py`), payment adapters (`payments/yookassa.py`, `receipts.py`, `routing.py`), messenger adapters (`messengers/telegram.py`, `max_platform.py`, `max_ssl.py`), delivery providers (`delivery/cdek.py`, `boxberry.py`, `fivepost.py`), and notification services (`notifications/django_smtp.py`).

**Stage 1 (`435ad6d`)** resolved several critical defects:
- `MiniAppSecurityHeadersMiddleware` restored clickjacking protection on `/admin/` (`X-Frame-Options: DENY` and `CSP frame-ancestors 'none'`) and defined an explicit `frame-ancestors` allowlist for Telegram and MAX.
- `YooKassaProvider._extract_client_ip()` eliminated the IP-verification bypass via spoofed `X-Forwarded-For` headers on direct public connections.
- `TelegramPlatform` and `MaxPlatform` gained strict `auth_date` checks (rejecting missing, zero, expired, and future-skewed timestamps > 300 s), safe JSON `user` parsing, `hmac.compare_digest`-based `verify_webhook_secret()`, and removal of double `unquote` in MAX.
- `ManualNpdRegistrar.register_income()` gained application-level idempotency keyed by `payment_id`.

However, **significant open risks remained for Stage 3**: missing order ownership tokens on `AbstractOrder` (causing IDOR in downstream consumers like `artmarket`), missing row locks (`select_for_update`) and DB uniqueness on `NpdIncomeRecord.payment_id` under concurrent webhooks, leakage of `order.shipping_address` in `notify_order_paid()` messages and plaintext emails in logs (`152-FZ`), a wide 24-hour default Telegram `initData` replay window, returning `str(e)` inside the `quote_delivery` API response, disabling TLS verification via `MAX_SSL_VERIFY=false` without a production block, and `EMAIL_*` incompatibility with Django 2028 (`MAILERS`).

---

## 2. Finding Matrix by Severity (`2027-01-01`)

| ID | Severity | Area | File / Symbol (`marketbase`) | Status | Summary of Risk | Remediation Target |
| :--- | :---: | :--- | :--- | :---: | :--- | :--- |
| **MB-SEC-01** | **High** | IDOR / Access control | `src/market_base/django_app/models.py:AbstractOrder` | **Fixed in Stage 3A** | Added `generate_order_access_token()`, `AbstractOrder.access_token` (`unique=True, db_index=True, editable=False`), and constant-time `verify_access_token()`, plus migration `demo_shop/0002`. | Done (`2027-01-01`) |
| **MB-SEC-02** | **High** | Webhooks / Race conditions | `src/market_base/django_app/views.py:yookassa_webhook_handler`, `_apply_webhook_to_order_part`; `models.py:AbstractNpdIncomeRecord` | **Fixed in Stage 3A** | Added `transaction.atomic()` + `select_for_update()` on `OrderPayment`/`Order`, `db_index=True` on `payment_id`, `unique=True` on `AbstractNpdIncomeRecord.payment_id`, and `get_or_create` + `IntegrityError` handling in `ManualNpdRegistrar`. | Done (`2027-01-01`) |
| **MB-SEC-03** | **High** | Webhooks / IP allowlist | `src/market_base/payments/yookassa.py:YooKassaProvider.__init__`, `_extract_client_ip` | **Fixed in Stage 3A** (proxy nets — **Deferred / Planned**) | `YOOKASSA_VERIFY_WEBHOOK_IP` now defaults to `True` when `DEBUG=False`; configurable `TRUSTED_PROXY_NETS` is deferred to the next infrastructure phase. | Done (core) / Deferred (proxy list) |
| **MB-SEC-04** | **Medium** | Replay / `initData` | `src/market_base/messengers/telegram.py:TelegramPlatform.__init__` | **Partial / Deferred** (`auth_date` fixed in Stage 1) | Tightening `auth_max_age_seconds=86400` (24 hours) and adding an optional single-use nonce cache are planned for the next phase. | Deferred / Planned |
| **MB-SEC-05** | **Medium** | CSRF / Sessions | `src/market_base/django_app/views.py:bind_messenger` | **Fixed in Stage 3A** | Calls `request.session.cycle_key()` and resets `bsl_messenger_cart_loaded` whenever `(platform, user_id)` changes, preventing session fixation and cart mixing. | Done (`2027-01-01`) |
| **MB-SEC-06** | **Medium** | 152-FZ / PII leakage | `src/market_base/django_app/views.py:notify_order_paid`; `notifications/django_smtp.py:_send`; `payments/receipts.py:ManualNpdRegistrar` | **Fixed in Stage 3A** | Removed `shipping_address` from chat notifications; added `mask_email()` to mask email addresses in `django_smtp.py` and `receipts.py` logs. | Done (`2027-01-01`) |
| **MB-SEC-07** | **Medium** | Error leakage / DoS | `src/market_base/django_app/views.py:quote_delivery` | **Fixed in Stage 3A** | Added `weight_grams` validation (integer `1..500000` → HTTP `400`) and removed `'detail': str(e)` from HTTP `502` responses. | Done (`2027-01-01`) |
| **MB-SEC-08** | **Medium** | TLS / Configuration | `src/market_base/messengers/max_ssl.py:ssl_verify_arg`; `delivery/cdek.py:CdekProvider.__init__` | **Deferred / Planned** | Fail-closed rejection of `MAX_SSL_VERIFY=false` when `DEBUG=False` and removing default sandbox credentials when `CDEK_TEST=true` are planned for prod hardening. | Deferred / Planned |
| **MB-SEC-09** | **Medium** | Secrets (env var) | `src/market_base/django_app/models.py:AbstractSeller.get_yookassa_secret_key` | **Deferred / Planned** | Allowlist prefix check for `yookassa_secret_env_var` (`YOOKASSA_`, `YOOMONEY_`) is planned for the next phase. | Deferred / Planned |
| **MB-SEC-10** | **Medium** | Clickjacking / CSP | `src/market_base/django_app/middleware.py:MiniAppSecurityHeadersMiddleware` | **Fixed in Stage 3A** (`form-action` — **Deferred / Planned**) | Replaced path check with `path == '/admin' or path.startswith('/admin/')` and added `object-src 'none'; base-uri 'self'`. | Done (`2027-01-01`) |
| **MB-SEC-11** | **Low** | Compatibility / Django 6.1+ | `src/market_base/notifications/django_smtp.py:DjangoEmailNotifier._send` | **Fixed in Stage 3B** | Added `settings.MAILERS` and `using=` support (without deprecated `fail_silently`) in `DjangoEmailNotifier`; migrated `demo_shop` and `tests/conftest.py` to `MAILERS`. | Done (`2027-01-01`) |
| **MB-SEC-12** | **Low** | Logging integrity | `src/market_base/payments/yookassa.py:YooKassaProvider.create_payment`; `messengers/max_platform.py:_request` | **Partial (`Fixed in Stage 3A` for YooKassa webhook)** | `yookassa_webhook_handler` no longer exposes `str(exc)` on HTTP `403`; truncating `response.text` inside `MaxApiError` is **Deferred / Planned**. | Partial / Deferred |
| **MB-SEC-13** | **Low** | Webhook secret verification | `src/market_base/messengers/max_platform.py:MaxPlatform.verify_webhook_secret`; `telegram.py:TelegramPlatform.verify_webhook_secret` | **Fixed in Stage 1** | Constant-time `hmac.compare_digest` verification implemented and fails closed on empty values. | Done |
| **MB-SEC-14** | **Low** | Cookie flags | `src/market_base/django_app/middleware.py:AdaptiveCookieMiddleware` | **Fixed in Stage 1** (with caveat) | Properly strips `Secure` and downgrades `SameSite=None → Lax` on plain HTTP. In production behind a TLS proxy, ensure `SECURE_PROXY_SSL_HEADER` is trusted only from the proxy's internal address. | Stage 3 (infra) |

---

## 3. Detailed Breakdown of Key Areas and Fix Specifications (Stage 3)

### 3.1. IDOR Protection in the Base Order Model (`MB-SEC-01`)

Previously, `AbstractOrder` (`src/market_base/django_app/models.py`) lacked an unguessable access token. Adding a mandatory access-token contract ensures every project built on `marketbase` (including `artmarket`) receives out-of-the-box protection:

```python
# src/market_base/django_app/models.py (AbstractOrder)
import hmac
import secrets

def generate_order_access_token() -> str:
    # 24 random bytes = 32 URL-safe characters (~192 bits of entropy)
    return secrets.token_urlsafe(24)

class AbstractOrder(models.Model):
    ...
    access_token = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        default=generate_order_access_token,
        editable=False,
        verbose_name='Order access token',
    )

    def verify_access_token(self, candidate: str | None) -> bool:
        if not candidate or not self.access_token:
            return False
        return hmac.compare_digest(
            str(candidate).encode('utf-8'),
            str(self.access_token).encode('utf-8'),
        )
```

The complete ownership check design and backwards compatibility with YooKassa return URLs, Telegram/MAX links, and emails are documented in `artmarket/docs/audits/security-and-performance-audit.md` (Section 2.1).

### 3.2. Authentication, Sessions, CSRF, CORS, CSP, and Clickjacking (`MB-SEC-04`, `MB-SEC-05`, `MB-SEC-10`, `MB-SEC-14`)

- **Telegram & MAX `initData`:**
  - `TelegramPlatform.validate_init_data()` and `MaxPlatform.validate_init_data()` use HMAC-SHA256 keyed with `HMAC-SHA256(b'WebAppData', bot_token)` and `hmac.compare_digest`.
  - Recommendation: lower the default `TelegramPlatform.auth_max_age_seconds` from `86400` to `3600` (configurable via `TELEGRAM_INIT_DATA_MAX_AGE_SECONDS`, and `900` s / 15 min for checkout).
- **Session Fixation & Cart Isolation in `market_base.django_app.views.bind_messenger`:**
  - Unlike `artmarket`, the base `bind_messenger` **properly requires** a non-empty `init_data` and rejects invalid signatures with HTTP `401`.
  - Enhancement: when `(platform, user_id)` changes relative to `request.session['bsl_messenger_user']`, call `request.session.cycle_key()` and remove `MESSENGER_CART_LOADED_KEY` (`request.session.pop('bsl_messenger_cart_loaded', None)`) to prevent cart bleed when switching accounts in the same browser/WebView.
- **CSP (`MiniAppSecurityHeadersMiddleware`):**
  - Replace `path.startswith('/admin')` with `path == '/admin' or path.startswith('/admin/')`.
  - Add baseline directives that do not break Mini App behavior: `object-src 'none'; base-uri 'self'; form-action 'self' https://yookassa.ru https://yoomoney.ru`.
  - `DEFAULT_MINIAPP_FRAME_ANCESTORS` (`'self'`, `https://web.telegram.org`, `https://*.telegram.org`, `https://t.me`, `https://web.max.ru`, `https://*.max.ru`) is current and safe.

### 3.3. Webhook Authenticity and Race/Replay Protection (`MB-SEC-02`, `MB-SEC-03`, `MB-SEC-13`)

- **YooKassa:**
  - Positive baseline (already done): `parse_webhook()` does not trust the payload body and always re-queries `Payment.find_one(payment_id)` / `Refund.find_one(refund_id)` via the official YooKassa API, verifying status, amount, currency, and `metadata.order_id`.
  - Open Stage 3 items:
    1. Add `db_index=True` on `AbstractOrderPayment.payment_id`; add `unique=True` on `AbstractNpdIncomeRecord.payment_id` (or `UniqueConstraint(fields=['payment_id'])` with `IntegrityError` handling).
    2. Wrap status handling in `yookassa_webhook_handler()` and `_apply_webhook_to_order_part()` in `transaction.atomic()` with `select_for_update()` on `part` and `order`, and defer email and messenger notifications to `transaction.on_commit(...)`.
    3. In `YooKassaProvider.__init__`: when `not DEBUG` (`django.conf.settings.configured` and `settings.DEBUG is False`), default `verify_webhook_ip=True` if not explicitly passed.
    4. Support `YOOKASSA_TRUSTED_PROXY_NETS` (defaulting to loopback/RFC1918) so `_extract_client_ip()` trusts `X-Forwarded-For` only when `REMOTE_ADDR` belongs to explicitly trusted proxy subnets rather than any private IP.
- **Telegram / MAX webhooks:**
  - `TelegramPlatform.verify_webhook_secret()` and `MaxPlatform.verify_webhook_secret()` use `hmac.compare_digest` and return `False` on empty secrets.
  - Add a reusable `telegram_webhook_handler` view in `market_base/django_app/views.py` matching `yookassa_webhook_handler`.

### 3.4. Input Validation, Secrets, and 152-FZ Logging (`MB-SEC-06`, `MB-SEC-07`, `MB-SEC-08`, `MB-SEC-09`)

1. **Restricting `yookassa_secret_env_var` (`AbstractSeller.get_yookassa_secret_key`):**
   ```python
   ALLOWED_SECRET_ENV_PREFIXES = ('YOOKASSA_', 'YOOMONEY_')
   if not env_var.startswith(ALLOWED_SECRET_ENV_PREFIXES):
       raise ValueError(
           f'Environment variable name {env_var!r} must start with {ALLOWED_SECRET_ENV_PREFIXES}.'
       )
   ```
   Apply the same check to `env://` references in `yookassa_secret_ref`.
2. **Validating `quote_delivery` (`django_app/views.py`):**
   - Wrap `weight_grams` parsing in `try/except (TypeError, ValueError)` and restrict the range to `1 <= weight_grams <= 500_000`.
   - Remove `'detail': str(e)` from HTTP `502` responses (log the exception server-side with `request_id`).
3. **Fail-closed protection against dev modes in production:**
   - `max_ssl.py:ssl_verify_arg()`: raise `RuntimeError` if `MAX_SSL_VERIFY=false` when Django `settings.configured and not settings.DEBUG` (preventing accidental TLS verification bypass in production).
   - `cdek.py:CdekProvider.__init__()`: avoid falling back to public sandbox credentials unless `CDEK_TEST` is explicitly enabled; the recommended library default is `CDEK_TEST=false` (or require explicit `CDEK_TEST=true` with no fallback on empty keys).
4. **PII minimization and log masking (152-FZ):**
   - Remove `order.shipping_address` from Telegram/MAX messages in `market_base/django_app/views.py:notify_order_paid()` (include only order number, total, and link to the protected order page — matching Stage 1 in `artmarket`).
   - Add a `mask_email(email: str) -> str` helper (e.g., `a***@domain.ru`) and replace plaintext email logging in `notifications/django_smtp.py:_send` and `payments/receipts.py:ManualNpdRegistrar`.
   - Truncate `response.text[:300]` in `MaxPlatform._request` and redact potential headers/secrets before including it in `MaxApiError`.
5. **SQLi and output escaping:**
   - `src/market_base/django_app/` contains no `.raw()`, `.extra()`, or `cursor.execute()` calls — all queries are parameterized via Django ORM.
   - `BaseProductAdmin.image_preview()` uses `format_html()` rather than `mark_safe()`.

### 3.5. Django `6.1.4` Compatibility (`EMAIL_*` → `MAILERS`) and Dependency Hygiene (`MB-SEC-11`)

- The current environment runs **Django `6.1.4`**, where global `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, and `EMAIL_HOST_PASSWORD` settings are deprecated (`RemovedInDjango2028Warning`) and will be removed in **Django 2028** (previously numbered Django 7.0).
- Prepare `DjangoEmailNotifier` for `MAILERS`:
  ```python
  # market_base/notifications/django_smtp.py
  def __init__(self, using: str = 'default') -> None:
      self.using = using

  @staticmethod
  def _send(to_email: str, subject: str, body: str, *, using: str = 'default') -> None:
      ...
      from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@market.local')
      kwargs = {'fail_silently': False}
      if hasattr(settings, 'MAILERS'):
          kwargs['using'] = using
      send_mail(subject, body, from_email, [recipient], **kwargs)
  ```
- `marketbase/pyproject.toml` uses open lower bounds (`django>=6.0.0`, `requests>=2.31.0`, `yookassa>=3.3.0`). For production deployments in `artmarket`, pin versions via `uv.lock` and run dependency vulnerability audits (`pip-audit` / `uv audit`) in CI.

---

## 4. Stage 3A Fix Status (`2027-01-01`)

- **Fixed in Stage 3A:** `MB-SEC-01` (`AbstractOrder.access_token` + `verify_access_token` + migration `demo_shop/0002`), `MB-SEC-02` (`transaction.atomic()` + `select_for_update()` + `unique=True` on `AbstractNpdIncomeRecord.payment_id` + `IntegrityError` handling), `MB-SEC-03` (default `YOOKASSA_VERIFY_WEBHOOK_IP=True` when `DEBUG=False`), `MB-SEC-05` (`cycle_key()` and resetting `bsl_messenger_cart_loaded`), `MB-SEC-06` (`mask_email()` and removing `shipping_address` from chat notifications), `MB-SEC-07` (`weight_grams` validation and hiding `str(e)` on HTTP `502`), `MB-SEC-10` (exact `/admin/` check + `object-src 'none'; base-uri 'self'`), and `MB-SEC-12` (hiding `str(exc)` on HTTP `403` in `yookassa_webhook_handler`).
- **Deferred / Planned:** `TRUSTED_PROXY_NETS` (part of `MB-SEC-03`), shorter `TelegramPlatform` replay window and nonce cache (`MB-SEC-04`), fail-closed `MAX_SSL_VERIFY` / removing default `CDEK_TEST` credentials (`MB-SEC-08`), `yookassa_secret_env_var` prefix allowlist (`MB-SEC-09`), and truncating `MaxApiError` (part of `MB-SEC-12`). `MB-SEC-11` (`EMAIL_*` → `MAILERS`) was closed in **Stage 3B**.
