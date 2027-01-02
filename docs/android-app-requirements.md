# Requirements, Architecture, and Effort Estimation: Standalone Android App Powered by `marketbase`

> 🌐 **Languages:** **English** | [Русский](ru/android-app-requirements.md)

> **Last updated:** `2027-01-01`  
> **Baseline analysis branch:** `feat/release-readiness-admin-db-audits-sdd-tdd` (`marketbase` `435ad6d`, `artmarket` `c95670a`)  
> **Document status:** Research and specification (Stage 2C, Part 5/5)  
> **Related documents:** [`./audits/release-readiness-audit.md`](./audits/release-readiness-audit.md), [`./legal-and-yookassa-guide.md`](./legal-and-yookassa-guide.md), `artmarket/docs/android-app-requirements.md`

---

## Table of Contents

1. [Goals and Business Objectives](#1-goals-and-business-objectives)
2. [Analysis of the Current Frontend and Backend (`marketbase` + `artmarket`)](#2-analysis-of-the-current-frontend-and-backend-marketbase--artmarket)
3. [Comparison of Architectural Options](#3-comparison-of-architectural-options)
4. [Detailed Technical Requirements for the Android Shell (MVP + v1.1)](#4-detailed-technical-requirements-for-the-android-shell-mvp--v11)
5. [Required Changes in `marketbase` and the Backend](#5-required-changes-in-marketbase-and-the-backend)
6. [Distribution, Publishing, and Legal Requirements (2027, Russia)](#6-distribution-publishing-and-legal-requirements-2027-russia)
7. [Effort Estimation, Phases, Resources, Risks, and Go/No-Go Criteria](#7-effort-estimation-phases-resources-risks-and-gono-go-criteria)

---

## 1. Goals and Business Objectives

This document describes a reusable architecture, technical requirements, Russian legal constraints for 2027, and effort estimates for launching a **standalone Android app** on top of any online store or marketplace built with the `marketbase` framework (reference storefront: `artmarket`).

Key business objectives:

1. **Independence from messengers and regulatory restrictions.** Telegram and MAX remain important acquisition and repeat-sales channels, but the business must not rely entirely on the availability, moderation rules, or blocking of any single platform. A dedicated app provides a direct, controlled sales channel.
2. **Retention and repeat purchases.** A home-screen icon, persisted cart/session, instant return to order status, and familiar native navigation reduce friction on repeat visits.
3. **Direct free push notifications.** Notifying buyers about order status changes, payment confirmation, handoff to delivery, and tracking numbers (plus optional promotional broadcasts with separate consent under 38-FZ) without paying for SMS or tying notifications to a messenger bot.
4. **Fast mobile UX with local caching.** Disk caching of product photos and static assets speeds up catalog browsing over 3G/4G networks and provides a graceful offline screen when connectivity drops.
5. **Distribution in the Russian market.** Primary channel — **RuStore** (priority #1 for Russia); fallback/direct channel — **APK from the store's website** (with SHA-256 verification and built-in update notifications); optional channel — **Google Play** (accounting for 2025–2027 restrictions on Russian accounts).
6. **White-label reuse.** A single shell repository `marketbase-android-shell` with Gradle `productFlavors` enables shipping a branded app for each new store built on `marketbase` purely via configuration (domain, `applicationId`, palette, icon, signing keys, RuStore Project ID) without duplicating code.

---

## 2. Analysis of the Current Frontend and Backend (`marketbase` + `artmarket`)

The findings below are based on the actual code revision on branch `feat/release-readiness-admin-db-audits-sdd-tdd` (`marketbase` `435ad6d`, `artmarket` `c95670a`).

### 2.1. UI and API Architecture

- **Rendering:** server-side Django 6 SSR (`templates/base.html`, `marketplace/marketplace.html`, `marketplace/product_detail.html`, `marketplace/cart.html`, `marketplace/order_status.html`, `marketplace/max/home.html`) + vanilla JS (`static/marketplace/js/cart.js`).
- **Existing JSON endpoints (`apps/marketplace/urls.py` and `market_base/django_app/urls.py`):**
  - Catalog: `/marketplace/api/products/`, `/marketplace/api/categories/` (currently without pagination and without extended seller/warehouse filtering in the API — the SSR catalog in `marketplace_home` supports 12-item pagination and search).
  - Cart: `/marketplace/cart/add/`, `/cart/update/`, `/cart/remove/`, `/cart/summary/`, `/cart/clear/`.
  - Delivery: `/marketplace/api/delivery/quote/`, `/autocomplete/`, `/pickup-points/`, `/suggest-address/`.
  - Orders and messengers: `/marketplace/api/messenger/bind/`, `/marketplace/api/orders/create/`, `/marketplace/api/orders/<id>/sync/`, `/marketplace/healthz/`.
  - Webhooks: `/marketplace/api/webhooks/yookassa/`, `/marketplace/api/webhooks/max/`.

### 2.2. Measured Static Asset Sizes and External Dependencies

An audit of `templates/` and `static/marketplace/` confirmed the **complete absence of external CDNs and third-party web fonts**:

- `app.css` uses the system font stack `system-ui, -apple-system, Segoe UI, Roboto, sans-serif`; the project has already dropped the heavy Tailwind CDN JIT in favor of compact local CSS.
- The only `http(s)://` URL in templates and static files is the standard namespace `xmlns="http://www.w3.org/2000/svg"` inside an inline SVG in `base.html`.

Exact file sizes in `static/marketplace/`:

| File | Size (bytes) | Size (KB) | Share of `static/marketplace/` | Role and Notes for Android |
| :--- | ---: | ---: | ---: | :--- |
| `css/app.css` | 12,295 | ~12.0 | 6.4% | Core storefront styles |
| `js/cart.js` | 14,592 | ~14.3 | 7.6% | Cart operations and `BSL.*` |
| `images/placeholder.jpg` | 5,037 | ~4.9 | 2.6% | Primary placeholder (`preload` in `base.html`) |
| `images/placeholder.png` | 1,776 | ~1.7 | 0.9% | Fallback placeholder |
| `images/placeholder.svg` | 400 | ~0.4 | 0.2% | Vector placeholder |
| `js/vendor/max-web-app.js` | 28,532 | ~27.9 | 14.9% | MAX Mini App SDK (always loaded with `defer`) |
| `js/vendor/telegram-web-app.js` | 127,770 | ~124.8 | 66.8% | Telegram Mini App SDK (always loaded with `defer`) |
| **Total storefront (excluding `admin_warehouse_helper.js` — 17,725 B)** | **190,402** | **~185.9** | **100%** | **Of which 156,302 B (~152.6 KB, 82.1%) are messenger SDKs unneeded on Android** |

> **Performance takeaway:** conditionally disabling `telegram-web-app.js` and `max-web-app.js` for the `android` platform (and `web` outside messengers) shrinks total client-side storefront static assets from **~186 KB to ~31.2 KB** (uncompressed; under 12 KB gzipped). This makes shell startup exceptionally fast even on weak mobile connections.

### 2.3. Caching, Static File Serving, and Media

- `artmarket/lizart/settings.py` does not configure `ManifestStaticFilesStorage` (content-hashed filenames for cache busting) or `WhiteNoise`.
- `deploy/Caddyfile` only contains `encode gzip` and `reverse_proxy web:8000` — there is no explicit `/static/` or `/media/` serving with `Cache-Control` / `ETag` headers.
- `lizart/urls.py` only serves `STATIC_URL` and `MEDIA_URL` when `DEBUG=True`. In production, this must be offloaded to Caddy/nginx.
- `Product.image` (`ImageField(upload_to='products/')`) saves uploaded images without generating thumbnails or WebP variants. `pillow>=10.0.0` is already listed in `marketbase/pyproject.toml`, but it is commented out in `artmarket/requirements.txt`, and no resize/WebP pipeline exists.

### 2.4. Middleware, Cookies, and Security Headers

- **`AdaptiveCookieMiddleware`** (`market_base/django_app/middleware.py`; also duplicated in `apps/marketplace/middleware.py`, with the local variant wired in `lizart/settings.py`): sits above `SessionMiddleware`. On HTTP requests it strips `Secure` and downgrades `SameSite=None` to `Lax`; on HTTPS it preserves `Secure; SameSite=None` for cross-site Telegram/MAX WebViews.
- **`MiniAppSecurityHeadersMiddleware`** (`market_base/django_app/middleware.py`): sets `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none'` on `/admin/`, and removes `X-Frame-Options` with an explicit `frame-ancestors` policy (`'self'`, `web.telegram.org`, `*.telegram.org`, `t.me`, `web.max.ru`, `*.max.ru`) on the storefront. Android WebView loads the storefront as a top-level document, so `frame-ancestors` does not interfere, while `/admin/` remains protected against clickjacking.

### 2.5. JS Adapters, Session, and Cart

- The global `window.BSL` object in `templates/base.html` and `cart.js` only distinguishes `'web' | 'telegram' | 'max'`.
- `templates/marketplace/cart.html` explicitly normalizes the platform via `platform === 'max' ? 'max' : (platform === 'telegram' ? 'telegram' : 'web')`, so without changes, Android orders would be recorded with `messenger_platform='web'`.
- `templates/marketplace/order_status.html` calls `BSL.openExternalUrl(url)` only when `BSL.platform === 'max' || BSL.platform === 'telegram'`. To open payments in Chrome Custom Tabs from Android, this interception must be extended to `android`.
- `BaseCart` (`market_base/django_app/cart.py`) stores the cart in the Django session with optional synchronization into `MessengerCart` keyed by `(platform, user_id)`. In Android WebView, the cookie session persists via `CookieManager` (`flush()`), but on reinstall or app-data wipe the cart is lost without an account/device binding.

### 2.6. Payment Flow (`yookassa.py`, `routing.py`, `views.py`)

- `YooKassaProvider` uses the redirect flow (`confirmation.type = "redirect"`) and a `return_url` generated via `_resolve_order_return_url()` (in production: `https://<domain>/marketplace/orders/<id>/`).
- Two routing modes are supported: `SeparatePaymentsRouting` (step-by-step payment per seller in the order, used in `create_order`) and `SplitPaymentsRouting` (`POST /v3/receipts` with `on_behalf_of`).
- `order_status.html` polls `GET /marketplace/api/orders/<id>/sync/` every 3.5 seconds until reaching a terminal status (`succeeded`, `canceled`, `cancelled`, `refunded`).
- **Critical security gap before Push and App Links:** endpoints `/marketplace/orders/<int:order_id>/` and `/marketplace/api/orders/<int:order_id>/sync/` are not protected by a signed token (`public_token` / `django.core.signing`). Sequential numeric `order_id` values allow enumerating other customers' orders and reading full names, phone numbers, emails, and delivery addresses. This fix is mandatory before sending order links in push notifications or App Links.
- `notify_order_paid` (`marketbase`) and `_notify_order_paid` (`artmarket`) currently support only email and messenger bots — there is no push notification channel yet.

### 2.7. Mintsifry Certificates (`max_ssl.py`)

- `market_base/messengers/certs/` contains `russian_trusted_root_ca.cer` (2,056 B) and `russian_trusted_sub_ca.cer` (2,576 B).
- `max_ssl.py` bundles them with `certifi` **server-side** for outbound Python `requests` calls to `https://platform-api2.max.ru`.
- On the **client side (Android)**, the storefront's own domain must use a public TLS certificate from the standard OS trust store (Let's Encrypt / GlobalSign, etc.) — no custom root certificates are needed for the storefront itself. If the app ever needs to call a domain signed by the Mintsifry CA directly, a targeted `network_security_config.xml` rule will be required (detailed in Section 4.8).

---

## 3. Comparison of Architectural Options

Below is a comparison of four realistic approaches tailored to the `marketbase` stack (Django 6 SSR + YooKassa + CDEK / 5Post / Yandex Delivery + Russian market).

### Summary of Options

- **Option A — Native Kotlin Android shell (`WebView`) + `MarketBaseAndroidBridge` + HTTP/Disk/Asset caching + Chrome Custom Tabs for payments *(recommended MVP)*.**  
  A thin native Kotlin/Jetpack app loads the existing responsive SSR storefront, intercepts payments and SBP (`CCT` / `Intent`), adds RuStore Push SDK, App Links, static/image caching, Splash Screen, and graceful offline handling.
- **Option B — Trusted Web Activity (TWA) / PWA.**  
  Full-screen wrapper around an installed Chrome browser (via `assetlinks.json` and `manifest.webmanifest`) with no custom JS bridge. Suitable only for a simple catalog inside the Google/Chrome ecosystem.
- **Option C — Capacitor / Ionic WebView.**  
  Hybrid wrapper relying on an npm plugin ecosystem and a JS build layer on top of Node.js. In a repo without Node.js/SPA, this adds unnecessary toolchain complexity and complicates RuStore Push SDK integration.
- **Option D — Cross-platform native UI (Flutter / Kotlin Multiplatform / React Native).**  
  Complete rewrite of the client UI on top of REST/JSON APIs. Requires a separate mobile team and substantial API expansion (auth, pagination, stateless cart, checkout, localization, legal screens).

### Comparison Matrix

| Criterion | A: Kotlin `WebView` + Bridge + CCT **(Recommended)** | B: TWA / PWA | C: Capacitor / Ionic | D: Flutter / KMP / React Native |
| :--- | :--- | :--- | :--- | :--- |
| **Django SSR reuse** | **~95%** (all templates, forms, filters, 152-FZ checkboxes, and i18n work immediately) | ~95% | ~85–90% (requires an extra JS/Node build layer) | **0%** (entire UI rewritten from scratch; needs full REST API) |
| **MVP effort estimate** | **Low** (56–112 h with AI; 124–228 h without AI) | Very low (24–48 h), with critical limitations in Russia | Medium (100–180 h including plugins and Node build) | **High** (350–700+ h excluding REST API work) |
| **YooKassa and SBP payments (`qr.nspk.ru`, `bank*://`)** | **Excellent**: explicit interception in `shouldOverrideUrlLoading`, `<queries>`, Chrome Custom Tabs, and clean return via App Links | Good in Chrome, but **depends on the default browser** (often breaks without Chrome on Huawei / Chinese phones in Russia) | Medium: requires custom plugins / edits to native `MainActivity` | Excellent (native YooKassa Mobile SDK available) |
| **Push notifications (RuStore Push SDK)** | **Native** (`ru.rustore.sdk:pushclient` out of the box, no cross-border PD transfer) | **Weak / problematic**: Web Push via FCM performs poorly without GMS and blocks native RuStore Push | Hard: no official RuStore Push plugin; requires writing a custom Capacitor plugin | Good (Flutter/RN wrappers exist, but need ongoing maintenance) |
| **Caching and offline** | **Good**: `Cache-Control`/`ETag` + OkHttp LRU image cache + `WebViewAssetLoader` | Good via Service Worker, but subject to browser quotas and Chrome version | Good (Service Worker + FS plugins) | **Excellent** (local DB + image cache + 60/120 fps) |
| **White-label reuse** | **Very high** (Gradle `productFlavors`, one shell repo for all stores) | High (Bubblewrap template) | Medium (requires keeping npm + native configs in sync) | High after heavy upfront investment |
| **RuStore moderation** | **Low risk** (keys: stable UX, Splash, offline screen, YooKassa declaration) | **High risk / unsuitable** (tightly coupled to Chrome, weak support on Huawei/AOSP without Chrome) | Low–medium | Minimal risk |
| **Google Play moderation** | Medium risk (*Minimum Functionality* — mitigated by Push, App Links, caching, native navigation) | Medium–high (strict WebAPK / Digital Asset Links checks) | Medium | Minimal risk |
| **Stack and maintenance** | Minimal: Django + Kotlin (~1,500–2,500 shell LOC) | Minimal, but a dead end for Russia | Unnecessary Node.js/npm surface for a Python team | High: two UI codebases (web + mobile) |
| **APK size / UX** | ~5–12 MB (no bundled engine), smooth system WebView | ~1–3 MB (requires Chrome) | ~8–20 MB | ~20–45 MB, smoothest UI |

### Rationale for Choosing Option A

For `marketbase` and its storefronts during launch and growth, **Option A** delivers the best balance of cost, speed to market, and quality:

- Immediately reuses the existing SSR storefront, multi-seller cart, 152-FZ checkboxes, legal pages, and `RU | EN` localization.
- Avoids introducing a foreign Node.js stack (unlike Capacitor) and avoids freezing product work for a full UI rewrite (unlike Flutter/KMP).
- Unlike TWA, it **does not depend on Google Chrome** being installed and supports **native RuStore Push SDK** plus controlled SBP app-to-app handoff.
- Allows incrementally migrating individual screens (e.g., catalog or order feed) to native Jetpack Compose later without breaking the rest of the flow (hybrid migration).

---

## 4. Detailed Technical Requirements for the Android Shell (MVP + v1.1)

### 4.1. Stack, SDK, and Compatibility (Current for 2027)

- **Language and libraries:** Kotlin 2.x, Jetpack (`androidx.core:core-ktx`, `androidx.appcompat`, `androidx.webkit`, `androidx.browser` for Chrome Custom Tabs, `androidx.swiperefreshlayout`, `androidx.core:core-splashscreen`), `okhttp3` (for media/static LRU caching).
- **`minSdk = 26` (Android 8.0):** guarantees compatibility with modern Jetpack libraries, Notification Channels (introduced in API 26), and RuStore SDK modules (e.g., Ratings & Reviews and others require API 26+).
- **`compileSdk = 36` / `targetSdk = 36` (Android 16):**
  - On Google Play, effective **2026-08-31**, all new phone/tablet apps and updates must target **API 36+**, while existing apps must target at least API 35 to remain discoverable to new users.
  - **RuStore** does not enforce a rigid annual deadline like Google Play, but targeting API 36 is necessary for Android 15/16 compatibility and a single artifact across distribution channels.
  - **2027 plan:** budget maintenance to bump to **API 37 (Android 17)** around **August 2027**.
- **16 KB memory page size support:** mandatory for all native libraries (`.so`) shipped inside SDKs (current baseline Android / Google Play requirement for 2026–2027).
- **System WebView version check:** on startup call `WebViewCompat.getCurrentWebViewPackage(context)`. If WebView is outdated (older than Chromium 110 / missing required CSS/JS support), show a non-intrusive banner linking to the update in RuStore / Google Play.

### 4.2. Unified JS Bridge (`MarketBaseAndroidBridge`)

The native side registers a `@JavascriptInterface` named `window.MarketBaseAndroidBridge` (alongside `window.Telegram.WebApp` and MAX's `window.WebApp`). Both browser and server interact with it through a unified JS facade `window.MarketBaseBridge` (see Section 5.2).

| JS → Kotlin Method | Parameters | Return Value | Purpose |
| :--- | :--- | :--- | :--- |
| `getPlatformInfo()` | — | JSON `{platform: "android", appVersion, buildCode, flavor, webViewVersion, sdkInt}` | App version and environment detection (for analytics and feature flags) |
| `getSafeAreaInsets()` | — | JSON `{top, right, bottom, left}` (dp/px) | Exact system bar and cutout insets under edge-to-edge |
| `setStatusBarStyle(style)` | `"light" \| "dark"`, `bgHex` | `void` | Sync status bar background and icon contrast with the storefront theme |
| `share(title, text, url)` | `String, String, String` | `Boolean` | Native system Share Sheet for product cards or order links |
| `openExternal(url)` | `String` | `Boolean` | Open payment URLs in Chrome Custom Tabs or external links (`tel:`, `mailto:`, pickup-point maps, banks) in the OS |
| `haptic(type)` | `"light" \| "medium" \| "success" \| "error"` | `void` | Subtle tactile feedback on add-to-cart and checkout |
| `getPushState()` | — | JSON `{provider, available, permission, tokenPresent}` | Check RuStore/FCM Push availability and permission state |
| `requestPushPermission()` | — | `void` (result delivered via event) | Contextual `POST_NOTIFICATIONS` prompt (Android 13+) after a meaningful user action |
| `getPushToken()` | — | `String` (or `""`) | Retrieve the current push token for backend registration |
| `setBackButtonState(visible, mode)` | `Boolean, "history" \| "confirm" \| "exit"` | `void` | Sync the native Back gesture with open modals/cart |
| `copyToClipboard(text, label)` | `String, String` | `Boolean` | Copy tracking numbers, order IDs, or payment details |
| `getNetworkState()` | — | JSON `{connected, type}` | Current network connectivity (`wifi`/`cellular`/`none`) |
| `notifyAppReady()` | — | `void` | Signal to dismiss the Splash Screen after the storefront's first paint |

**Kotlin → JS events** (dispatched via `evaluateJavascript` as `CustomEvent`):

- `marketbase:pushToken` — `{ provider: "rustore" | "fcm", token: "..." }` on token issuance or rotation.
- `marketbase:appResume` — `{ source: "foreground" | "custom_tab" | "app_link" }` when returning from a bank/SBP/Custom Tab (the order page immediately triggers `sync_order_payment`).
- `marketbase:networkChange` — `{ connected: true | false, type: "..." }`.
- `window.MarketBaseBridge._onNativeBack()` — returns `true` if JS closed a modal or tooltip; otherwise native code executes `webView.goBack()` or double-tap-to-exit.

### 4.3. Shell UX Features

- **Splash Screen (Android 12+ API):** uses `androidx.core:core-splashscreen`; keeps the splash visible via `setKeepOnScreenCondition` until `onPageCommitVisible` or `notifyAppReady()`, with a hard failsafe timeout of **2.5–3 seconds** so the app never hangs on the logo on slow networks.
- **Edge-to-edge and Safe Area Insets:** on Android 15/16 (API 35–36), edge-to-edge is enforced by default. A `WindowInsetsCompat.Type.systemBars() | ime()` listener forwards top, bottom, and keyboard insets properly (critical for the checkout form and address field in `cart.html`).
- **Pull-to-Refresh (`SwipeRefreshLayout`):** enabled only when `webView.scrollY == 0` and no full-screen modal/image viewer is open (can be toggled off from JS when needed).
- **Hardware / Predictive Back Navigation:** supports `OnBackPressedDispatcher` (Android 13–16 predictive back). Handling order: (1) close JS modal → (2) `webView.goBack()` → (3) navigate to catalog home → (4) prompt *"Tap again to exit"*.
- **File / Photo Picker (for custom orders — v1.1):** implements `WebChromeClient.onShowFileChooser` via the system **Android Photo Picker** (`ActivityResultContracts.PickVisualMedia`), requiring no dangerous `READ_MEDIA_IMAGES` / `READ_EXTERNAL_STORAGE` permissions.
- **Offline Screen and Error Handling:** intercepts `onReceivedError` (main frame) and `onReceivedHttpError` (502/503/504) and displays a branded local page served via `WebViewAssetLoader` (*"Retry"* button, support phone/email, network status). Chromium's default error page (`net::ERR_INTERNET_DISCONNECTED`) is never shown to the user.
- **In-App Update Prompts:** on startup (at most once every 24 hours), calls `GET /api/mobile/version/?platform=android&version=<code>&flavor=<id>`. If `status = "soft"`, shows a dismissible banner; if `status = "force"`, shows a blocking screen linking to RuStore (or direct APK download). For RuStore builds, **RuStore App Update SDK** can optionally be integrated.

### 4.4. Caching and Offline Strategy

| Resource Type | HTTP Strategy (`Caddy`/Django) | Android Shell Behavior |
| :--- | :--- | :--- |
| Versioned CSS/JS/icons (`/static/*` with hash) | `Cache-Control: public, max-age=31536000, immutable` | Immutable disk cache + critical shell assets bundled inside the APK via `WebViewAssetLoader` |
| Product photos (`/media/products/*`) | `Cache-Control: public, max-age=604800, stale-while-revalidate=86400`, `ETag` | **OkHttp disk LRU cache** (50–150 MB configurable per flavor; see `shouldInterceptRequest`) |
| Catalog and product HTML pages (`/marketplace/`, `/product/<id>/`) | `Cache-Control: no-cache`, `ETag` / `Last-Modified` | Freshness revalidation via `304 Not Modified`; offline fallback page (v1.1: read-only snapshot of last view) |
| Cart, checkout, order, API (`/cart/`, `/orders/`, `/api/*`) | `Cache-Control: private, no-store` | **Never cached** — protects live prices, inventory, and personal data |

**Key caching architecture decisions:**

- **OkHttp interceptor in `WebViewClient.shouldInterceptRequest`:** intercepts **only `GET`** requests to the store's own domain under `/static/` and `/media/` (POST requests, CSRF, cart, and APIs flow directly through WebView with `CookieManager`). This enforces a predictable LRU cap (won't bloat device storage) and serves product photos instantaneously without redundant server round trips.
- **`WebViewAssetLoader`:** bundles a minimal payload (~50–150 KB) inside the APK — `offline.html`, `error.html`, logo, `placeholder.jpg`, and critical offline CSS — under the virtual HTTPS origin `https://appassets.androidplatform.net/assets/...`.
- **Service Worker intentionally omitted in MVP:** inside the Android shell, `WebViewAssetLoader` + OkHttp cache + HTTP `ETag` already cover precaching and interception. Adding a Service Worker risks pinning stale JS/CSRF tokens after deploys. For the web/PWA target, a Service Worker can be evaluated separately in v1.1+.
- **Cache invalidation on deploy:** enabling Django's `ManifestStaticFilesStorage` (content hashes in every CSS/JS filename) + returning `assets_version` from `/api/mobile/version/` lets the shell safely purge stale HTTP cache entries on breaking updates (without wiping cookies or the cart).

### 4.5. Payments and SBP (App-to-App Handoff)

The current `marketbase` backend creates YooKassa payments with `confirmation.type = "redirect"` and a `return_url` pointing back to the order page. Reliable **YooKassa + SBP** execution inside Android requires a hybrid **Chrome Custom Tabs + `Intent` interception** flow:

1. The buyer places an order in `cart.html` (or taps *"Pay step X/N"* on `order_status.html` under `SeparatePaymentsRouting`).
2. JS invokes `MarketBaseBridge.openExternal(paymentUrl)`. When the cart screen opens, Kotlin warms up Custom Tabs in advance (`CustomTabsClient.warmup()` + `mayLaunchUrl()` for `yoomoney.ru` / `yookassa.ru`).
3. The YooKassa checkout page opens in **Chrome Custom Tabs** (preserves card autofill, hardened browser context, and avoids 3-D Secure and `window.open` bugs). If no browser supports CCT, it falls back to the system browser (`Intent.ACTION_VIEW`).
4. When SBP is chosen, YooKassa redirects to **`https://qr.nspk.ru/...`**, **`https://sub.nspk.ru/...`**, custom bank schemes **`bank100000000...://`** (NSPK participant registry: `https://qr.nspk.ru/proxyapp/c2bmembers.json`), or payment schemes **`sberpay://`**, **`tinkoffbank://`**, **`yoomoney://`**, **`mirpay://`**, **`intent://`**.
5. Inside `WebViewClient.shouldOverrideUrlLoading` (if a payment or link is opened inside WebView), such URIs are **never loaded as web pages**; they are handed off to the OS via `Intent.ACTION_VIEW` with `FLAG_ACTIVITY_NEW_TASK`. For `intent://`, use safe `Intent.parseUri(url, Intent.URI_INTENT_SCHEME)` with `component = null`, `selector = null`, and restrict `browser_fallback_url` to allowlisted `https://` hosts.
6. For installed banking-app visibility on **Android 11+ (API 30+)**, declare a `<queries>` block in `AndroidManifest.xml`:

```xml
<queries>
    <!-- SBP / NSPK -->
    <intent>
        <action android:name="android.intent.action.VIEW" />
        <data android:scheme="https" android:host="qr.nspk.ru" />
    </intent>
    <intent>
        <action android:name="android.intent.action.VIEW" />
        <data android:scheme="https" android:host="sub.nspk.ru" />
    </intent>
    <intent>
        <action android:name="android.intent.action.VIEW" />
        <data android:scheme="intent" />
    </intent>
    <!-- Core payment schemes and banks (samples from the NSPK c2bmembers.json registry) -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="sberpay" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="tinkoffbank" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="yoomoney" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="mirpay" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000111" /></intent> <!-- Sberbank -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000004" /></intent> <!-- T-Bank -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000005" /></intent> <!-- VTB -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000008" /></intent> <!-- Alfa-Bank -->
    <!-- Chrome Custom Tabs provider -->
    <intent>
        <action android:name="android.support.customtabs.action.CustomTabsService" />
    </intent>
</queries>
```

*(Note: before release, cross-check and expand the `bank100000000...` schemes and `package_name` entries against the latest `c2bmembers.json` published by NSPK.)*

7. **If the selected bank is not installed:** catch `ActivityNotFoundException` and display a clear message (*"No banking app found — choose another bank in the SBP list or pay by card"*).
8. **Returning to the app after payment:** YooKassa redirects to `return_url = https://<domain>/marketplace/orders/<id>/?t=<signed_token>`. Android App Links (Section 4.6) route the buyer straight back into the shell; additionally, on every `onResume` after launching CCT, the app emits `marketbase:appResume` and `order_status.html` immediately triggers `sync_order_payment` (keeping background polling every 3.5 s).
9. **Multi-seller orders (`SeparatePaymentsRouting`):** the buyer stays on `order_status.html`, sees each part's status (`Step 1/N`, `Step 2/N`), and taps the payment buttons sequentially.
10. **v2.0 option:** once volume grows and saved cards / native checkout sheets are warranted, the redirect flow can be replaced with the **YooKassa Mobile Checkout SDK** while keeping backend webhooks intact.

### 4.6. Deep Links and Android App Links

- **Verification file:** `https://<domain>/.well-known/assetlinks.json`.
  - Mandatory requirements: strict HTTPS (valid public certificate), `Content-Type: application/json`, **zero HTTP redirects**, payload well under 128 KB, accessible without auth or cookies.
  - `sha256_cert_fingerprints` lists the **RuStore release signing key** fingerprint (and separately the **Google Play App Signing** key if GP is used).
  - Important: if `AndroidManifest.xml` declares multiple `android:host` values, **all** of them must pass `assetlinks.json` verification or Android may reject auto-verification for the entire package. Use distinct `applicationId`s and `productFlavors` for `staging` and `prod`.
- **`intent-filter` routes (`android:autoVerify="true"`):**
  - `/marketplace/` (catalog)
  - `/marketplace/product/` (product detail page)
  - `/marketplace/orders/` (order status page — with signed token `?t=...`)
  - `/marketplace/cart/` (cart)
  - `/admin/` and internal `/api/` paths are **excluded** from `intent-filter`.
- **Debugging and verification during testing:**
  ```bash
  adb shell pm get-app-links <applicationId>
  adb shell pm verify-app-links --re-verify <applicationId>
  adb logcat -s IntentFilterIntentSvc DomainVerificationManager
  ```

### 4.7. Push Notifications

- **Primary provider for Russia — RuStore Push SDK:**
  - Maven repository: `https://artifactory-external.vkpartner.ru/artifactory/maven`.
  - Current release line as of late 2026 / early 2027: `ru.rustore.sdk:pushclient` **7.6.x–7.7.x / 8.x** (align versions via **`ru.rustore.sdk:rustore-bom`**).
  - **Device prerequisites:** RuStore installed (or a VK ecosystem fallback distributor supported in SDK 7.6+), background execution allowed, and **user signed into the RuStore app**. Always check `RuStorePushClient.getInstance().available()` before requesting a token.
  - **152-FZ advantage:** delivery stays on Russian infrastructure without cross-border transmission of metadata to Google servers (FCM).
- **Optional multi-provider setup (for v1.1 / Google Play flavor):**
  - **RuStore Universal Push SDK** (`universalpush`, `universalrustore`, `universalfcm`, `universalhms`) or separate Gradle flavors (`rustore` without Firebase and `gms` with FCM). For the Russia/RuStore build, **omit FCM** to avoid introducing a cross-border data channel and extra SDK disclosures.
- **Notification Channels (Android 8+):**
  - `orders_critical` (IMPORTANCE_HIGH) — *"Order Status and Delivery"* (packing, dispatch, tracking number, pickup-point arrival).
  - `orders_payment` (IMPORTANCE_HIGH) — *"Payments and Returns"* (confirmation, cancellation, refund).
  - `promos_news` (IMPORTANCE_LOW/DEFAULT, **disabled** by default pending separate opt-in) — *"Promotions and News"*.
- **Permission prompt (`POST_NOTIFICATIONS`, Android 13+ / API 33+):** never show the system prompt on first cold launch. Request it **contextually** (after placing an order or tapping *"Receive status notifications"* on the order screen) with a brief pre-prompt explanation.
- **Token lifecycle:**
  - Acquired on startup / in `RuStorePushService.onNewToken(token)` → `POST /api/mobile/push-token/` with `installation_id` (random installation UUID), `provider="rustore"`, `app_version`, `locale`, `promos_opt_in`.
  - On token rotation — overwrite keyed by `installation_id`.
  - On data deletion / consent withdrawal / HTTP 404/410 from the RuStore Push API — deactivate the record (`is_active=False`).
- **PD minimization in push payloads (152-FZ):** include only the order number, status, and deep link `/marketplace/orders/<id>/?t=<signed_token>` — **no full name, phone number, address, or full item list** (lock screens are visible to bystanders).

### 4.8. Security and Certificates

- **Origin allowlist in WebView:** in-WebView navigation is permitted only for `https://<store-domain>` (and `appassets.androidplatform.net` for the offline screen). Any navigation to an external domain (payments, banks, social networks, pickup-point maps) is routed out to Chrome Custom Tabs or the system browser.
- **Hardening `@JavascriptInterface`:** verify the current `webView.url` at the entry of every exposed method (so accidental redirects or iframes cannot call the native bridge). WebView runs with no third-party JS scripts.
- **Strict `WebSettings` flags:**
  - `allowFileAccess = false`
  - `allowContentAccess = false`
  - `allowFileAccessFromFileURLs = false`
  - `allowUniversalAccessFromFileURLs = false`
  - `mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW`
  - `safeBrowsingEnabled = true`
  - `setSupportMultipleWindows(false)`
  - `WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)` — debugging **strictly disabled** in release builds.
- **TLS / SSL:** calling `handler.proceed()` inside `onReceivedSslError` is **strictly forbidden** — always call `handler.cancel()` and display a clear connection-error screen (MITM protection).
- **`network_security_config.xml`:**
  - `cleartextTrafficPermitted="false"` in production builds (HTTP permitted only in the `debug` buildType for local development).
  - **Stance on Mintsifry certificates (`russian_trusted_root_ca.cer` from `max_ssl.py`):** on Android 7+, user-installed CAs are not trusted by apps by default. Use a public CA (Let's Encrypt, etc.) for the storefront domain and **do not** bundle third-party root CAs. Never add `<certificates src="user" />` to `<base-config>` in release builds (MITM risk and moderation rejection). Embedding `russian_trusted_root_ca.cer` is acceptable **only inside a scoped `<domain-config>`** for specific Russian domains if a service is genuinely unreachable otherwise.
- **R8 / ProGuard and obfuscation:** enable `isMinifyEnabled = true` and `isShrinkResources = true` for release builds. Be sure to keep RuStore Push SDK parcelable classes:
  ```pro
  -keep public class com.vk.push.** extends android.os.Parcelable
  ```
- **Keystore custody:** store the release `.jks` outside Git (owner's encrypted vault + offline backup + base64-encoded GitHub Actions Secrets). Losing the signing key makes it impossible to push updates to existing installs (both on RuStore and direct APK).

---

## 5. Required Changes in `marketbase` and the Backend

To avoid duplicating logic across stores, the following changes belong once in `marketbase` and are reused by every storefront (including `artmarket`).

### 5.1. Platform Detection and Middleware / Template Optimization

- **Platform detection:** custom shell `User-Agent` suffix (`MarketBaseAndroid/<version> (<flavor>)`) + HTTP header `X-MarketBase-Platform: android` (for fetch requests) → context processor exposes `app_platform` (`web | telegram | max | android`).
- **Lighter `<head>` in `base.html`:** omit `telegram-web-app.js` (124.8 KB) and `max-web-app.js` (27.9 KB) whenever `app_platform == 'android'` (or `'web'` with no messenger hash/params) — saving **156.3 KB (82% of static assets)**.
- **Middleware deduplication:** remove the storefront copy of `apps/marketplace/middleware.py` in favor of the single `market_base.django_app.middleware.AdaptiveCookieMiddleware`. Verify that `X-Frame-Options: DENY` stays on `/admin/` and `frame-ancestors` does not interfere with top-level WebView. For `android` over HTTPS, retain `Secure; SameSite=Lax` (or `None`, since the storefront loads top-level inside the app's own WebView).

### 5.2. Unified Frontend Adapter `window.MarketBaseBridge`

Extract the logic from `base.html` and `cart.js` into a shared module `static/market_base/js/bridge.js`:

- Unifies all four environments: `web | telegram | max | android`.
- Shared methods: `getPlatform()`, `openExternalUrl(url)`, `share(...)`, `haptic(type)`, `setBackButton(visible)`, `getSafeArea()`, `requestPushPermission()`, `syncOrderOnResume(callback)`.
- Update `cart.html`: instead of hardcoding `max | telegram | web`, pass `platform = MarketBaseBridge.getPlatform()` (so orders placed in the app record `messenger_platform='android'`).
- Update `order_status.html`: invoke `MarketBaseBridge.openExternalUrl(url)` for `platform === 'android'` as well, and subscribe to `marketbase:appResume` to trigger `sync_order_payment()` immediately.

### 5.3. New Endpoints and Models

| Endpoint / Artifact | Method | Purpose and Contract |
| :--- | :---: | :--- |
| `/.well-known/assetlinks.json` | `GET` | Serves Digital Asset Links with zero redirects, `Content-Type: application/json`, sourced from `ANDROID_ASSETLINKS` settings (package list and SHA-256 fingerprints). |
| `/api/mobile/version/` | `GET` | Query params: `platform`, `version_code`, `flavor`. Response: `{ min_version_code, latest_version_code, update_mode: "none" \| "soft" \| "force", store_url, direct_apk_url, apk_sha256, assets_version, message }`. |
| `/api/mobile/push-token/` | `POST` / `DELETE` | Register, update, and revoke a push token. CSRF/origin validation + rate limit. `MobileDeviceToken` model (`installation_id`, `platform`, `provider`, `token`, `app_version`, `promos_opt_in`, `is_active`, `last_seen_at`, optional FK to `Order`). |
| `/manifest.webmanifest` | `GET` | Baseline manifest (name, colors, icons) — cheaply enables PWA installation and helps if web install is needed later. |
| `RuStorePushNotifier` | Backend service | New module at `src/market_base/notifications/rustore_push.py` beside `django_smtp.py`; wired into `notify_order_paid` and delivery status transitions. |

### 5.4. Signed `order_status` Links (Critical Security Blocker)

- Add a `public_token` field (cryptographically secure UUID/token, 32+ bytes, indexed) to `Order`, or use a long-lived `django.core.signing.Signer` token.
- Validate the token in `order_status` and `sync_order_payment` (while keeping backward compatibility with the browser session that created the order).
- Send **only the signed URL** `/marketplace/orders/<id>/?t=<token>` in:
  - YooKassa `return_url`,
  - email bodies and bot messages,
  - RuStore push notification payloads,
  - Android App Links.

### 5.5. Static Assets, Media, and Cache Headers

- Enable `ManifestStaticFilesStorage` (or `CompressedManifestStaticFilesStorage` via WhiteNoise) in `marketbase`'s recommended baseline config.
- Update the reference `Caddyfile`: serve `/static/` with `immutable` (1 year) and `/media/` with `max-age=604800, stale-while-revalidate=86400` + `ETag`.
- Add **WebP** thumbnail generation on `Product.image` upload (Pillow is already in `marketbase/pyproject.toml`): `thumb` (600px) for the catalog and `large` (1400px) for product pages and zoom.

---

## 6. Distribution, Publishing, and Legal Requirements (2027, Russia)

### 6.1. RuStore (Primary Channel for Russia)

- **Developer account:** register and verify in RuStore Console (individual, IE, or legal entity); provide current support contacts (email, website, or official community page).
- **Moderation (automated + manual):** checks APK/AAB for stability and malware, compliance with Russian law, accurate age rating, screenshot quality, and consistency between the store-listing icon and launcher icon. Provide test credentials if any area requires login.
- **Payment policy and external payments (critical):**
  - Selling **physical goods** via third-party acquiring (YooKassa, SBP) is **permitted**, but RuStore moderation rules **require explicitly declaring all payment methods used** in RuStore Console (including third-party acquiring and external web checkouts). Undeclared hidden payments are grounds for rejection or removal.
  - Consumer Rights Protection Law (No. 2300-1) and 54-FZ / NPD obligations must be met in full: final price, order items, and return terms must be visible before payment confirmation.
  - **Chestny ZNAK limitation:** RuStore Pay's built-in billing does not support mandatorily marked goods; if sellers list such categories, route them through external acquiring (YooKassa) with proper fiscalization.
- **RuStore Push Console:** bind the project (`project_id`) and upload the SHA-256 signing certificate fingerprint (required to issue push tokens).
- **New 2026–2027 system requirement — Google Android Developer Verification:**
  - Google rolled out developer identity verification and `applicationId` + signing key registration at the certified Android OS level (8.0+): the pilot launched on **2026-09-30** in Brazil, Indonesia, Singapore, and Thailand, expanding globally in **2027** to **all installation sources** (including RuStore and direct APKs).
  - This **does not ban RuStore or sideloading**, but eliminates anonymous installs on certified Android devices. For frictionless installation in 2027, register the package name and signing fingerprint in **Android Developer Console** (separately from publishing on Google Play) or account for system warnings / extended install prompts for GMS users.

### 6.2. Direct APK (Store Website)

- Published on a dedicated page `https://<domain>/app/` with a download button, version, build date, and **SHA-256 checksum**.
- Updates are managed via `/api/mobile/version/`.
- **Pros:** zero store-moderation dependency, instant hotfixes.
- **Cons:** Android "unknown sources" install warnings, **RuStore Push does not work** without an authenticated RuStore app and matching certificate (though if signed with the same key as the RuStore release, Push keeps working), plus exposure to Android Developer Verification in 2027.

### 6.3. Google Play (2027 Nuances for Russia)

- **Monetization status for Russian accounts:** effective **2024-12-26**, Google suspended all merchant services for accounts tied to Russian banks (final payouts processed 2025-01-15); paid apps, IAP, and subscriptions via GP Billing are unavailable for those accounts.
- **Why physical goods technically don't require GP Billing:** Google Play policy permits external acquiring for physical goods and delivery (YooKassa/SBP), so a **free** storefront app does not theoretically hit Google's billing commission.
- **Practical barriers in 2027:**
  - Difficulty creating, paying the $25 registration fee, and verifying an account from Russia (requires a foreign legal entity / bank account for reliable access).
  - Risk of rejection under **Minimum Functionality** (Google scrutinizes WebView apps more strictly than RuStore; native Push, App Links, caching, and offline UX are required).
  - Mandatory **API 36+** target (and **API 37** by August 2027).
- **Recommendation:** for a Russian marketplace, **do not start with Google Play**. Consider it only if targeting foreign audiences with a foreign entity after a successful RuStore launch.

### 6.4. 152-FZ and Privacy (2025–2027 Rules)

1. **DB localization in Russia (Art. 18(5) of 152-FZ):** initial recording and storage of buyers' personal data and device tokens must reside strictly on servers within Russia.
2. **Ban on bundled consents (effective September 2025):**
   - Consent to PD processing **cannot** be combined with the public offer (terms of service) or privacy policy.
   - At checkout, provide a separate unchecked PD consent checkbox linking to a standalone document; promotional push notifications require a **separate** opt-in (Art. 18 of 38-FZ on Advertising).
3. **Privacy policy and SDK disclosures:**
   - Link the policy both in the **RuStore listing** and **inside the app** (accessible without placing an order).
   - Explicitly list every third-party SDK bundled in the APK: **RuStore Push SDK (VK)**, plus any Russian analytics/crash reporting (**Tracer**, **AppMetrica**, or self-hosted **Sentry**).
   - Avoid Firebase / FCM / Google Analytics in the Russian build to prevent cross-border PD transfer without separate consent and RKN notification.
4. **Consent withdrawal and data deletion:** inside the app (settings / about screen), provide a clear button or instructions to disable push notifications (deletes `MobileDeviceToken` on the backend), clear local cache, and contact email / link to request deletion of personal data and order history within statutory deadlines.
5. **RKN notification:** confirm the PD operator notification is up to date (covering `installation_id` and push tokens).

---

## 7. Effort Estimation, Phases, Resources, Risks, and Go/No-Go Criteria

### 7.1. Phased Effort Estimate (WBS)

Estimates assume **one mid/senior developer** (Python/Django + basic-to-intermediate Kotlin).  
An AI coding assistant provides the largest speedup (**2–2.5×**) on Kotlin shell boilerplate, the JS bridge, new Django endpoints, ProGuard/manifest files, and tests, but **does not speed up** testing SBP against real banking apps, key generation, or waiting on RuStore moderation.

| Phase | Scope of Work | Standard Dev (h / workdays) | With AI Assistant (h / workdays) | Dependencies / Calendar Lag |
| :--- | :--- | :---: | :---: | :--- |
| **Phase 0: Backend prep (`marketbase` + storefront)** | Platform detection, disabling messenger SDKs on Android, `window.MarketBaseBridge`, signed `public_token` for `order_status`/`sync`, `/.well-known/assetlinks.json`, `/api/mobile/version/`, `ManifestStaticFilesStorage`, `Cache-Control` in Caddyfile, basic WebP pipeline | 24–40 h (3–5 d) | 10–18 h (1.5–2.5 d) | Parts of Stages 1–2 done (production HTTPS domain) |
| **Phase 1: Core Android MVP (shell + UX)** | Kotlin/Jetpack project (`minSdk 26`, `targetSdk 36`), white-label `productFlavors`, `WebView`, `MarketBaseAndroidBridge`, Splash Screen (Android 12+), edge-to-edge/IME, Pull-to-Refresh, Predictive Back, offline/errors, update screen, R8, `network_security_config.xml` | 40–72 h (5–9 d) | 18–34 h (2.5–4.5 d) | Staging HTTPS storefront ready |
| **Phase 2: Payments/SBP and caching** | Chrome Custom Tabs (`warmup`), `qr.nspk.ru` / `bank100000000*://` / `sberpay://` / `tinkoffbank://` / `yoomoney://` / `mirpay://` / `intent://` interception, `<queries>`, OkHttp LRU image cache + `WebViewAssetLoader`, return-flow and `SeparatePaymentsRouting` tests | 28–52 h (3.5–6.5 d) | 12–24 h (1.5–3 d) | Physical Android phone + live SBP test payment |
| **Phase 3: Push notifications and App Links** | RuStore Push SDK (`pushclient`), Notification Channels, contextual `POST_NOTIFICATIONS`, `/api/mobile/push-token/` + `MobileDeviceToken` + `RuStorePushNotifier`, `autoVerify` App Links (`assetlinks.json`), PD minimization in push payloads | 32–56 h (4–7 d) | 14–26 h (2–3.5 d) | Verified RuStore account + Push Console |
| **Phase 4: QA, CI, and RuStore publishing** | Regression testing on 2–3 devices (Android 8/10, 13, 15/16, non-GMS / Huawei), release keystore, GitHub Actions APK/AAB build, RuStore listing, YooKassa declaration, moderation, `/app/` page with SHA-256 | 32–64 h (4–8 d) | 16–36 h (2–4.5 d) | RuStore moderation: typically **+1–5 calendar days** |
| **TOTAL: MVP (no Push, Phases 0+1+2+basic QA/APK)** | Fast launch of a working APK with SBP payments and caching | **108–196 h (14–25 workdays)** | **48–92 h (6–12 workdays)** | ~2–4 calendar weeks with AI |
| **TOTAL: Full v1.0 (Phases 0–4, RuStore + Push + App Links)** | Complete RuStore release with push notifications and deep links | **156–284 h (20–36 workdays)** | **70–138 h (9–17 workdays)** | ~3–5 calendar weeks with AI (+ moderation) |
| **White-label launch of a new store (on ready `marketbase`)** | New Gradle flavor, icon/splash/palette, `assetlinks.json`, RuStore Project ID and listing, checkout/SBP smoke test | **8–16 h (1–2 workdays)** | **4–8 h (0.5–1 workday)** | + verification/moderation time for the new listing |

*(Optional for v1.1: Photo Picker for custom-order reference images — +6–12 h without AI / +3–6 h with AI; RuStore App Update SDK — +4–8 h / +2–4 h; Google Play `gms` flavor — +24–40 h including testing and review.)*

### 7.2. Required Tools, Infrastructure, and Budget

| Resource | Purpose | Cost |
| :--- | :--- | :--- |
| **Android Studio + Kotlin/Gradle SDK** | Development, profiling, emulator | Free |
| **Test Android phones (1–2 units)** | Live testing of SBP (Sber/T-Bank/VTB), Push, Back gestures, camera, and slow networks (ideally 1 Android 13–16 and 1 older Android 8–10 / Huawei) | Existing phone or 10–25k RUB one-time (used/budget test unit) |
| **RuStore Developer Console** | Publishing, Push Console, App Update, crash analytics | Free |
| **Production HTTPS domain + server in Russia** | SSL (public CA), `assetlinks.json`, APIs, 152-FZ localization | Already needed for the website (VPS ~500–2,500 RUB/mo) |
| **CI/CD (GitHub Actions)** | Automated build, tests, APK/AAB signing | Free within free-tier limits for private/public repos |
| **Google Play Console *(optional)*** | Only if expanding to international markets | $25 one-time (requires foreign card/account) |
| **Maintenance (SDK / `targetSdk` bumps / bugfixes)** | Annual API 36 → API 37 upgrade, RuStore Push SDK updates, SBP regression checks | ~12–24 h/year (~1–3 days per year) |

### 7.3. Key Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
| :--- | :---: | :---: | :--- |
| Bank-launch or return failure during SBP on certain OEM ROMs (MIUI/HyperOS/ColorOS/EMUI) | Medium | High | Use Chrome Custom Tabs + `<queries>` + explicit `Intent` fallback + automatic `sync_order_payment` polling on `onResume` |
| Missing RuStore app or signed-out user → no push token | Medium | Medium | Always mirror critical order status updates via **email** (and Telegram/MAX if linked); check `available()` |
| APK install blocks in 2027 due to Google Android Developer Verification | Medium | High | Track global rollout early; register `applicationId` and signing certificate in Android Developer Console |
| RuStore moderation rejection over "undeclared payments" or weak store listing | Low–medium | Medium | Explicitly declare YooKassa/SBP in the console; provide polished screenshots, honest description, and 152-FZ policy |
| Loss of release keystore | Low | Critical | Keep encrypted `.jks` backup + passwords in a password manager and CI Secrets; maintain a recovery runbook |
| Exposure of other buyers' orders via sequential `order_id` once App Links / Push ship | High (unfixed) | Critical | Phase 0 blocker: roll out signed `public_token` before the first public build |
| Security regression via WebView (external URL injection into JS bridge) | Low | High | Strict origin allowlist, URL check inside `@JavascriptInterface`, disable `allowFileAccess` and `handler.proceed()` |

### 7.4. Go / No-Go Criteria

**`NO-GO` (stay on Web + Telegram/MAX Mini Apps for now) if:**
- The production website with HTTPS, YooKassa, live SMTP, real seller details, and replaced/disabled delivery stubs (Boxberry/5Post) is not yet live.
- There is no validated repeat-order volume (rule of thumb: < 30–50 orders/month or no steady returning customer base).
- The team cannot spare 3–5 weeks for v1.0 and ~1–3 days/year for SDK maintenance.

**`GO` (proceed to Phase 0 and build the Android app) if:**
- The core web storefront and payment/delivery stack are running stably in production (Stages 2–3 of release readiness closed).
- Repeat buyers are validated (or a second/third white-label store on `marketbase` is launching, amortizing the shared shell).
- A business trigger arises: Telegram instability/blocking, need for free direct push notifications for order statuses, or RuStore presence to lift trust and conversion.
