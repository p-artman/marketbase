# Performance Audit — `marketbase` (Shared Core, Providers, ORM & Runtime)

> 🌐 **Languages:** **English** | [Русский](../ru/audits/performance-audit.md)

> **Audit date:** `2027-01-01`  
> **Scope:** `p-artman/marketbase` (`435ad6d`) + measured profiling of the reference storefront `p-artman/artmarket` (`c95670a`, Django `6.1.4`, Python `3.12.10`).  
> **Related documents:** [`docs/audits/security-audit.md`](./security-audit.md), [`docs/audits/release-readiness-audit.md`](./release-readiness-audit.md), `artmarket/docs/audits/security-and-performance-audit.md`.

---

## 1. Profiling Summary (`2027-01-01`)

We performed **live measurements** across all key storefront routes inside an isolated Orca terminal (`Stage 2B: Perf Profiling`) against a throwaway SQLite DB (`profiling/perf_temp.sqlite3`), fake payment/delivery providers, and `django.test.Client` + `CaptureQueriesContext`:
- **Fixture:** `25` products, `5` categories, `2` sellers, `2` warehouses, a cart with `4` items across `4` distinct categories, `1` paid multi-seller order (`3` items, `2` `OrderPayment` parts), and `1` pending order.
- **Methodology:** `1` warmup request + `5` measured requests per route (`DEBUG=False`). Note: on local SQLite, Django rounds individual SQL timings to `0.000` s (`< 0.5 ms`), so the table below shows both `SQL med (ms)` and total server response time (`Total med / max ms`).

### Measured Route Summary (`artmarket` on `marketbase`)

| Route / Scenario | HTTP | SQL queries | Duplicates | SQL med (ms) | Total med (ms) | Total max (ms) | Response size (B) | Primary bottleneck |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `GET /marketplace/` (empty cart) | 200 | **7** | 0 | 0.000 | 15.000 | 16.251 | 72 952 | Writes `django_session` (`BEGIN/UPDATE/COMMIT`) on every GET! |
| `GET /marketplace/` (cart, 4 items) | 200 | **8** | 0 | 0.000 | **18.282** | 19.642 | 73 822 | Extra `SELECT Product WHERE id IN (...)` + session write on GET |
| `GET /marketplace/?search=керамика&category=2` | 200 | **7** | 0 | 0.000 | 13.662 | 14.369 | 46 761 | Extra cart `SELECT Product` + session write on GET |
| `GET /marketplace/product/1/` (cart, 4 items) | 200 | **7** | 0 | 0.000 | 14.773 | 16.360 | 55 921 | Extra cart `SELECT Product` + session write on GET |
| `GET /marketplace/cart/` (4 items, 4 categories) | 200 | **9** | 0 | 0.000 | 8.942 | 9.653 | **117 165** | **N+1 on `category`** (4 queries) in `Cart.__iter__` + ~114 KB HTML |
| `GET /marketplace/max/` (cart, 4 items) | 200 | **8** | 0 | 0.000 | 15.210 | 16.002 | 74 341 | Same as catalog |
| `GET /marketplace/requisites/` | 200 | **2** | 0 | 0.000 | 2.363 | 3.018 | 43 366 | Uncached `SELECT *` on `Seller` (including `yookassa_*` fields) |
| `GET /marketplace/offer/` | 200 | **2** | 0 | 0.000 | 1.961 | 2.297 | 45 814 | Same |
| `GET /marketplace/privacy/` | 200 | **2** | 0 | 0.000 | 2.087 | 2.476 | 47 867 | Same |
| `GET /marketplace/delivery-and-returns/` | 200 | **2** | 0 | 0.000 | 3.564 | 3.919 | 45 950 | Same |
| `GET /marketplace/api/products/` (25 items) | 200 | **1** | 0 | 0.000 | 2.821 | 3.669 | 24 808 | **No pagination / `LIMIT`** — linear memory and bandwidth growth |
| `GET /marketplace/api/categories/` (5 categories) | 200 | **6** | 0 | 0.000 | 2.744 | 3.354 | 1 553 | **Classic N+1** (`1 + N` `COUNT(*)`) |
| `GET /marketplace/orders/1/` (paid, 2 parts) | 200 | **16** | **1** | 0.000 | 14.385 | **20.796** | 54 688 | `refresh_from_db()` clears `prefetch_related` → duplicate `Order` + N+1 `Product` |
| `GET /marketplace/orders/2/` (awaiting payment) | 200 | **13** | **1** | 0.000 | 11.824 | 13.182 | 52 618 | Same (+ live `get_status()` in prod adds 150–600 ms) |
| `GET /marketplace/healthz/` | 200 | **0** | 0 | 0.000 | 0.305 | 0.451 | 2 | Clean |

---

## 2. Static Performance Audit of `marketbase`

### 2.1. ORM, Models, Sessions, and DB Indexes

| Bottleneck | File / Symbol (`marketbase`) | Impact | Stage 3 Recommendation |
| :--- | :--- | :--- | :--- |
| **Session write on every GET** | `src/market_base/django_app/cart.py:BaseCart.__init__` (line 56) | `self.session[cart_session_id] = session_cart` marks the session modified (reassigning a new `dict` even when nothing changed causes `django.contrib.sessions` to emit `BEGIN / UPDATE django_session / COMMIT` = **3 write queries on every read-only GET**!). On SQLite this triggers write locks (`database is locked`); on PostgreSQL it causes unnecessary WAL and vacuum bloat. | Write `self.session[cart_session_id]` **only** when the payload actually changes (`if raw_cart != session_cart:`), and avoid reassigning the session key during read-only access. |
| **Missing `select_related` in `BaseCart.__iter__`** | `src/market_base/django_app/cart.py:BaseCart.__iter__` (lines 113–117) | `self.product_model.objects.filter(id__in=...)` triggers **N+1** queries when accessing `product.category`, `product.warehouse`, and `product.seller`/`legal_seller` (confirmed by profiling: **+4 SQL queries** on a cart across 4 categories). | Add optional `select_related` (`category`, `warehouse`) or a configurable `cart_select_related` attribute on `BaseCart`. |
| **Missing indexes on `payment_id` and hot paths** | `src/market_base/django_app/models.py`: `AbstractOrder.payment_id` (line 483), `AbstractOrderPayment.payment_id` (line 663), `AbstractNpdIncomeRecord.payment_id` (line 744) | YooKassa webhooks and NPD idempotency query `filter(payment_id=...)` — without an index, these become full table scans as orders and payments grow. | Add `db_index=True` on `AbstractOrder.payment_id` and `AbstractOrderPayment.payment_id`; `unique=True` (indexed) on `AbstractNpdIncomeRecord.payment_id`. Add composite indexes `(is_active, created_at)` and `(is_active, category)` on `AbstractProduct`, and `(is_active, is_default)` on `Seller`. |
| **`AbstractOrder.recalculate_status_from_parts`** | `src/market_base/django_app/models.py` (lines 512–526) | Reloads `list(manager.all())` on every webhook/sync without reusing already-fetched parts. | Accept already-loaded `parts` from the webhook/sync handler. |
| **Inline email / Telegram sending inside webhook requests** | `src/market_base/django_app/views.py:yookassa_webhook_handler`, `notify_order_paid` | Synchronous SMTP (15 s timeout) and Telegram/MAX HTTP calls (15 s timeout + up to 5 s retry) execute inside the YooKassa webhook HTTP request. Slow SMTP causes YooKassa to time out and retry webhooks. | Defer emails and messenger notifications to `transaction.on_commit(...)` + a lightweight task queue (Celery / Dramatiq / `django-tasks` in Django 6.x!) or background worker. |

### 2.2. External HTTP Providers, Connection Pooling, and Caching

1. **`CdekProvider` (`src/market_base/delivery/cdek.py`):**
   - **No `requests.Session()`** — every call (`oauth/token`, `location/suggest/cities`, `deliverypoints`, `calculator/tarifflist`) performs a fresh TCP + TLS handshake (+50–150 ms per request).
   - **Duplicate `find_city_code()` in `calculate_rates()`** (lines 253–261): calls `find_city_code(to_address.city)` and `find_city_code(from_address.city)` on **every delivery calculation**, even for common cities like Moscow or Nalchik, with zero caching!
   - **3 sequential HTTP calls in `get_pickup_points()`** (lines 176–226): `find_city_code` → `integration.cdek.ru/pvzlist/v1/json` (5 s timeout) → `api.cdek.ru/v2/deliverypoints` (30 s timeout!). If the second endpoint degrades, users wait **up to 35 seconds**.
   - **In-memory OAuth token only** (`self._token`): across N Gunicorn workers, each worker fetches its token independently.
   - **Stage 3 optimization spec:**
     - Reuse a `requests.Session()` with `HTTPAdapter(pool_connections=10, pool_maxsize=20)` and explicit `(connect_timeout=3.0, read_timeout=8.0)`.
     - Cache via Django `cache` (`django.core.cache.cache`):
       - CDEK OAuth token (key `cdek:oauth:{env}`, TTL = `expires_in - 60`).
       - `find_city_code` / `autocomplete_cities` (TTL = 7 days / 24 hours).
       - `get_pickup_points` keyed by `(country_code, city_code)` (TTL = 6 hours).
       - `calculate_rates` keyed by `(from_code, to_code, is_pvz, rounded_weight_bucket)` (TTL = 10 minutes).
2. **`BoxberryProvider` (`src/market_base/delivery/boxberry.py`) — deprecated:**
   - When `BOXBERRY_TOKEN` is set, makes a synchronous HTTP call (`timeout=10`) to the shut-down Boxberry network before falling back. Disable from active polling in Stage 3 and replace with `YandexDeliveryProvider`.
3. **`FivePostProvider` (`src/market_base/delivery/fivepost.py`) — stub:**
   - Makes no network calls yet, but still participates in filtering loops and synthetic tariff responses in `artmarket`. Enable only after integrating the real cached pickup-point API.
4. **`YooKassaProvider` (`src/market_base/payments/yookassa.py`):**
   - **`_SDK_CONFIG_LOCK` (line 52):** a global `threading.RLock()` is held for the **entire duration of network HTTP calls** inside `Payment.create()`, `Payment.find_one()`, and `Refund.create()` (200–1500 ms each)! Under Gunicorn `--threads 4+` in multi-seller mode, all threads serialize behind this lock.
   - **Stage 3 fix:** replace the global SDK call (with mutable `Configuration`) with a lightweight per-shop `requests.Session()` using `HTTPBasicAuth(shop_id, secret_key)` and `Idempotence-Key` against the official REST API `https://api.yookassa.ru/v3/` — eliminating `_SDK_CONFIG_LOCK` and adding connection pooling plus explicit timeouts!
5. **`max_ssl._ca_bundle_path()` (`src/market_base/messengers/max_ssl.py`):**
   - Builds a temporary `.pem` file once per process (`@lru_cache(maxsize=1)`), creating N copies in `/tmp` across multi-worker Gunicorn restarts. Better to generate the combined CA bundle at Docker image build time and pass it via `MAX_SSL_CA_BUNDLE`.

### 2.3. Infrastructure, Gunicorn, Database, and Cache

- **Gunicorn (sync workers):** `deploy/Dockerfile` runs `--workers 2` (synchronous workers without threads). Two slow calls to CDEK/YooKassa stall the entire site and webhooks! Recommendation: `--worker-class gthread --workers 2 --threads 4 --timeout 30 --keep-alive 5` (plus a dedicated pool/queue for webhooks and background jobs).
- **SQLite vs PostgreSQL:**
  - For dev or small single-server SQLite deployments, enable `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;` (via the `connection_created` signal).
  - For production PostgreSQL (`lizart/settings.py`), pair `conn_max_age=600` with `CONN_HEALTH_CHECKS=True` (otherwise, after a DB restart, the pool hands out dead connections and triggers a burst of HTTP 500s).
- **Cache & Sessions:**
  - `CACHES` is currently unconfigured (defaulting to per-process `LocMemCache`, unshared across Gunicorn workers). Stage 3 recommendation: add **Redis** (in `docker-compose.yml`), switch `SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'`, and use Redis for CDEK/catalog/legal-page caching and rate limiting.

---

## 3. Optimization Plan and Stage 3A Status (`2027-01-01`)

| Priority | Optimization | Expected Impact | Status (`2027-01-01`) |
| :---: | :--- | :--- | :---: |
| **P0** | Eliminate unconditional `django_session` writes in `Cart.__init__` / `BaseCart.__init__` | −3 SQL write queries on **every** storefront GET; eliminates SQLite locking and PostgreSQL WAL churn | **Fixed in Stage 3A** |
| **P0** | Move external HTTP calls (YooKassa) outside `transaction.atomic()` + `select_for_update()` (see `artmarket` report) | Drops DB lock duration from 1–5 s to < 20 ms; prevents checkout deadlocks and timeouts | **Fixed in Stage 3A** |
| **P0** | Switch Gunicorn to `gthread` (`--workers 2 --threads 4`) + enable `CONN_HEALTH_CHECKS=True` | Eliminates full-site stalls when two requests wait on CDEK/YooKassa | **Fixed in Stage 3A** |
| **P1** | `requests.Session()` + TTL cache in `CdekProvider` (`city_code`, `pvz`) — **Fixed in Stage 3A**; Redis cache and `oauth`/`tariffs` — **Deferred / Planned** | Removes repeated TCP/TLS handshakes and duplicate city/pickup lookups | **Fixed in Stage 3A** (in-process) / **Deferred / Planned** (Redis) |
| **P1** | `select_related('category', 'legal_seller', 'warehouse')` in `BaseCart`/`Cart.__iter__`, `Count` annotate in `api_categories`, and pagination in `api_products` | `cart/`: 9 → ≤3 SQL; `api/categories/`: `1+N` → ≤2 SQL; bounded memory in `api/products/` | **Fixed in Stage 3A** |
| **P1** | DB indexes on `payment_id` (incl. `unique=True` on `NpdIncomeRecord.payment_id`) | O(log N) instead of full table scans as orders/payments grow (composite `Product` indexes — **Deferred / Planned**) | **Fixed in Stage 3A** |
| **P1** | Replace Boxberry with Yandex Delivery (`BoxberryProvider` deprecated) | Removes wasted HTTP fallback against a shut-down pickup network | **Deferred / Planned** |
| **P1** | Replace `_SDK_CONFIG_LOCK` + mutable `yookassa.Configuration` with a direct REST client using `requests.Session` | Eliminates payment serialization across threads and sellers | **Deferred / Planned** |
| **P2** | Async email / Telegram / MAX dispatch via `django-tasks` / queue after `transaction.on_commit` | YooKassa webhooks respond in < 50 ms instead of seconds when SMTP/messengers lag | **Deferred / Planned** |
| **P2** | Redis (`CACHES` + `cached_db` sessions) and caching legal pages (`only(...)`) | Eliminates 1 DB query on every Offer/Privacy/Requisites view | **Deferred / Planned** |
