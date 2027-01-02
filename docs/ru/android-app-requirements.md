# Требования, архитектура и оценка трудозатрат: отдельное Android-приложение на базе `marketbase`

> 🌐 **Языки:** [English](../android-app-requirements.md) | **Русский**

> **Дата последней актуализации:** `2027-01-01`  
> **Базовая ветка анализа:** `feat/release-readiness-admin-db-audits-sdd-tdd` (`marketbase` `435ad6d`, `artmarket` `c95670a`)  
> **Статус документа:** Исследование и спецификация (Этап 2C, часть 5/5)  
> **Связанные документы:** [`./audits/release-readiness-audit.md`](./audits/release-readiness-audit.md), [`./legal-and-yookassa-guide.md`](./legal-and-yookassa-guide.md), `artmarket/docs/android-app-requirements.md`

---

## Содержание

1. [Цели и бизнес-задачи](#1-цели-и-бизнес-задачи)
2. [Анализ текущего фронтенда и бэкенда (`marketbase` + `artmarket`)](#2-анализ-текущего-фронтенда-и-бэкенда-marketbase--artmarket)
3. [Сравнение архитектурных вариантов](#3-сравнение-архитектурных-вариантов)
4. [Детальные технические требования к Android-оболочке (MVP + v1.1)](#4-детальные-технические-требования-к-android-оболочке-mvp--v11)
5. [Необходимые доработки в `marketbase` и бэкенде](#5-необходимые-доработки-в-marketbase-и-бэкенде)
6. [Дистрибуция, публикация и юридические требования (2027, РФ)](#6-дистрибуция-публикация-и-юридические-требования-2027-рф)
7. [Трудозатраты, этапы, ресурсы, риски и критерии Go/No-Go](#7-трудозатраты-этапы-ресурсы-риски-и-критерии-gono-go)

---

## 1. Цели и бизнес-задачи

Настоящий документ описывает переиспользуемую архитектуру, технические требования, юридические ограничения РФ на 2027 год и оценку трудозатрат для запуска **отдельного Android-приложения** поверх любого интернет-магазина или маркетплейса на базе фреймворка `marketbase` (эталонная витрина — `artmarket`).

Ключевые бизнес-задачи:

1. **Независимость от мессенджеров и регуляторных ограничений.** Telegram и MAX остаются важными каналами привлечения и повторных продаж, однако бизнес не должен полностью зависеть от доступности, правил модерации или блокировок конкретной платформы. Собственное приложение даёт прямой контролируемый канал продаж.
2. **Удержание и рост повторных покупок.** Иконка на рабочем столе смартфона, сохранённая корзина/сессия, мгновенный возврат к статусу заказа и привычная нативная навигация снижают трение при повторном визите.
3. **Прямые бесплатные push-уведомления.** Информирование покупателя об изменении статуса заказа, подтверждении оплаты, передаче в доставку и трек-номере (плюс опциональные промо-рассылки с отдельным согласием по 38-ФЗ) без оплаты SMS и без привязки к боту мессенджера.
4. **Быстрый мобильный UX с локальным кэшированием.** Дисковое кэширование фотографий товаров и статики ускоряет просмотр каталога в мобильных сетях 3G/4G и обеспечивает аккуратный экран при потере связи.
5. **Дистрибуция на российском рынке.** Основной канал — **RuStore** (приоритет №1 для РФ), резервный/прямой — **APK с сайта магазина** (с проверкой SHA-256 и встроенным уведомлением об обновлениях), опциональный — **Google Play** (с учётом ограничений 2025–2027 гг. для российских аккаунтов).
6. **Переиспользование под разные бренды (white-label).** Единый репозиторий оболочки `marketbase-android-shell` с вариантами сборки Gradle `productFlavors` позволяет выпускать брендированное приложение для каждого нового магазина на `marketbase` за счёт конфигурации (домен, `applicationId`, палитра, иконка, ключи подписи, RuStore Project ID) без дублирования кода.

---

## 2. Анализ текущего фронтенда и бэкенда (`marketbase` + `artmarket`)

Выводы ниже основаны на фактической ревизии кода в ветке `feat/release-readiness-admin-db-audits-sdd-tdd` (`marketbase` `435ad6d`, `artmarket` `c95670a`).

### 2.1. Архитектура UI и API

- **Рендеринг:** серверный Django 6 SSR (`templates/base.html`, `marketplace/marketplace.html`, `marketplace/product_detail.html`, `marketplace/cart.html`, `marketplace/order_status.html`, `marketplace/max/home.html`) + чистый JS (`static/marketplace/js/cart.js`).
- **Существующие JSON-эндпоинты (`apps/marketplace/urls.py` и `market_base/django_app/urls.py`):**
  - Каталог: `/marketplace/api/products/`, `/marketplace/api/categories/` (сейчас без пагинации и без расширенного фильтра по продавцу/складу в API — SSR-каталог в `marketplace_home` поддерживает пагинацию по 12 товаров и поиск).
  - Корзина: `/marketplace/cart/add/`, `/cart/update/`, `/cart/remove/`, `/cart/summary/`, `/cart/clear/`.
  - Доставка: `/marketplace/api/delivery/quote/`, `/autocomplete/`, `/pickup-points/`, `/suggest-address/`.
  - Заказы и мессенджеры: `/marketplace/api/messenger/bind/`, `/marketplace/api/orders/create/`, `/marketplace/api/orders/<id>/sync/`, `/marketplace/healthz/`.
  - Вебхуки: `/marketplace/api/webhooks/yookassa/`, `/marketplace/api/webhooks/max/`.

### 2.2. Измеренные размеры статики и внешние зависимости

Проверка шаблонов (`templates/`) и статики (`static/marketplace/`) показала **полное отсутствие внешних CDN и сторонних веб-шрифтов**:

- В `app.css` используется системный стек `system-ui, -apple-system, Segoe UI, Roboto, sans-serif`; от тяжёлого Tailwind CDN JIT проект уже отказался в пользу компактного локального CSS.
- Единственный `http(s)://` URL в шаблонах и статике — стандартное пространство имён `xmlns="http://www.w3.org/2000/svg"` внутри встроенного SVG в `base.html`.

Точные размеры файлов в `static/marketplace/`:

| Файл | Размер (байт) | Размер (КБ) | Доля в `static/marketplace/` | Роль и замечания для Android |
| :--- | ---: | ---: | ---: | :--- |
| `css/app.css` | 12 295 | ~12,0 | 6,4% | Основные стили витрины |
| `js/cart.js` | 14 592 | ~14,3 | 7,6% | Работа с корзиной и `BSL.*` |
| `images/placeholder.jpg` | 5 037 | ~4,9 | 2,6% | Основная заглушка (`preload` в `base.html`) |
| `images/placeholder.png` | 1 776 | ~1,7 | 0,9% | Запасная заглушка |
| `images/placeholder.svg` | 400 | ~0,4 | 0,2% | Векторная заглушка |
| `js/vendor/max-web-app.js` | 28 532 | ~27,9 | 14,9% | SDK MAX Mini App (грузится с `defer` всегда) |
| `js/vendor/telegram-web-app.js` | 127 770 | ~124,8 | 66,8% | SDK Telegram Mini App (грузится с `defer` всегда) |
| **Итого витрина (без `admin_warehouse_helper.js` — 17 725 Б)** | **190 402** | **~185,9** | **100%** | **Из них 156 302 Б (~152,6 КБ, 82,1%) — ненужные в Android SDK мессенджеров** |

> **Вывод для производительности:** при условном отключении `telegram-web-app.js` и `max-web-app.js` для платформы `android` (и `web` вне мессенджеров) суммарный объём клиентской статики витрины снижается со **~186 КБ до ~31,2 КБ** (без учёта gzip; с gzip — менее 12 КБ). Это делает загрузку оболочки исключительно быстрой даже на слабых мобильных соединениях.

### 2.3. Кэширование, раздача статики и медиа

- В `artmarket/lizart/settings.py` не настроен `ManifestStaticFilesStorage` (хэширование имён файлов для сброса кэша) и не подключён `WhiteNoise`.
- `deploy/Caddyfile` содержит только `encode gzip` и `reverse_proxy web:8000` — нет явной раздачи `/static/` и `/media/` с заголовками `Cache-Control` / `ETag`.
- В `lizart/urls.py` раздача `STATIC_URL` и `MEDIA_URL` включена только при `DEBUG=True`. В продакшене это необходимо вынести в Caddy/nginx.
- `Product.image` (`ImageField(upload_to='products/')`) сохраняет загруженные изображения без генерации миниатюр/WebP. В `marketbase/pyproject.toml` зависимость `pillow>=10.0.0` уже указана, но в `artmarket/requirements.txt` она закомментирована, и конвейера изменения размера/WebP нет.

### 2.4. Промежуточное ПО (middleware), cookies и заголовки безопасности

- **`AdaptiveCookieMiddleware`** (`market_base/django_app/middleware.py`; также продублирован в `apps/marketplace/middleware.py` и подключён именно локальный вариант в `lizart/settings.py`): стоит выше `SessionMiddleware`. На HTTP-запросах снимает `Secure` и понижает `SameSite=None` до `Lax`; на HTTPS сохраняет `Secure; SameSite=None` для межсайтовых WebView Telegram/MAX.
- **`MiniAppSecurityHeadersMiddleware`** (`market_base/django_app/middleware.py`): ставит `X-Frame-Options: DENY` и `Content-Security-Policy: frame-ancestors 'none'` для `/admin/`, и убирает `X-Frame-Options` с явным `frame-ancestors` (`'self'`, `web.telegram.org`, `*.telegram.org`, `t.me`, `web.max.ru`, `*.max.ru`) на витрине. Android WebView открывает витрину как документ верхнего уровня, поэтому `frame-ancestors` не блокирует работу; при этом `/admin/` остаётся защищённым от кликджекинга.

### 2.5. JS-адаптеры, сессия и корзина

- Глобальный объект `window.BSL` в `templates/base.html` и `cart.js` различает только `'web' | 'telegram' | 'max'`.
- `templates/marketplace/cart.html` явно нормализует платформу как `platform === 'max' ? 'max' : (platform === 'telegram' ? 'telegram' : 'web')`, поэтому без правок Android-заказ сохранится с `messenger_platform='web'`.
- `templates/marketplace/order_status.html` вызывает `BSL.openExternalUrl(url)` только при `BSL.platform === 'max' || BSL.platform === 'telegram'`. Для оплаты в Chrome Custom Tabs из Android этот перехват нужно расширить на `android`.
- `BaseCart` (`market_base/django_app/cart.py`) хранит корзину в Django-сессии с опциональной синхронизацией в `MessengerCart` по `(platform, user_id)`. В Android WebView cookie-сессия сохраняется через `CookieManager` (`flush()`), но при переустановке или очистке данных корзина без привязки аккаунта/устройства теряется.

### 2.6. Платёжный поток (`yookassa.py`, `routing.py`, `views.py`)

- `YooKassaProvider` использует сценарий перенаправления (`confirmation.type = "redirect"`) и `return_url`, формируемый через `_resolve_order_return_url()` (в проде — `https://<домен>/marketplace/orders/<id>/`).
- Поддерживаются два режима маршрутизации: `SeparatePaymentsRouting` (пошаговая оплата по каждому продавцу в заказе, используется в `create_order`) и `SplitPaymentsRouting` (`POST /v3/receipts` с `on_behalf_of`).
- На странице `order_status.html` работает автоопрос `GET /marketplace/api/orders/<id>/sync/` каждые 3,5 секунды до перехода в финальный статус (`succeeded`, `canceled`, `cancelled`, `refunded`).
- **Критический пробел безопасности перед Push и App Links:** эндпоинты `/marketplace/orders/<int:order_id>/` и `/marketplace/api/orders/<int:order_id>/sync/` не защищены подписанным токеном (`public_token` / `django.core.signing`). Последовательный числовой `order_id` позволяет перебрать чужие заказы и получить ФИО, телефон, email и адрес доставки. До отправки ссылок на заказы в push-уведомлениях или App Links эта защита обязательна.
- Функции `notify_order_paid` (`marketbase`) и `_notify_order_paid` (`artmarket`) поддерживают только email и ботов мессенджеров — канала push-уведомлений пока нет.

### 2.7. Сертификаты Минцифры (`max_ssl.py`)

- В `market_base/messengers/certs/` лежат `russian_trusted_root_ca.cer` (2 056 Б) и `russian_trusted_sub_ca.cer` (2 576 Б).
- `max_ssl.py` склеивает их с бандлом `certifi` **на сервере** для исходящих запросов Python `requests` к `https://platform-api2.max.ru`.
- На **клиентской стороне (Android)** домен собственной витрины обязан использовать публичный TLS-сертификат из стандартного хранилища ОС (Let's Encrypt / GlobalSign и т. п.) — тогда никаких специальных корневых сертификатов для самой витрины не требуется. Если же в будущем приложению понадобится напрямую обращаться к домену, подписанному УЦ Минцифры, потребуется точечный `network_security_config.xml` (подробно в разделе 4.8).

---

## 3. Сравнение архитектурных вариантов

Ниже приведено сравнение четырёх реалистичных подходов применительно к стеку `marketbase` (Django 6 SSR + ЮKassa + СДЭК/5Post/Яндекс Доставка + рынок РФ).

### Краткое описание вариантов

- **Вариант A — Нативная Kotlin Android-оболочка (`WebView`) + `MarketBaseAndroidBridge` + HTTP/дисковый/встроенный кэш + Chrome Custom Tabs для оплаты *(рекомендуемый MVP)*.**  
  Тонкое нативное приложение на Kotlin/Jetpack загружает существующую адаптивную SSR-витрину, перехватывает оплату и СБП (CCT / `Intent`), добавляет RuStore Push SDK, App Links, кэш статики и изображений, экран заставки и корректную работу в офлайне.
- **Вариант B — Trusted Web Activity (TWA) / PWA.**  
  Полноэкранная обёртка над установленным Chrome (через `assetlinks.json` и `manifest.webmanifest`) без собственного JS-моста. Подходит только для простого каталога в экосистеме Google/Chrome.
- **Вариант C — Capacitor / Ionic WebView.**  
  Гибридная обёртка с экосистемой npm-плагинов и JS-слоем поверх сборки Node.js. В проекте без Node.js/SPA добавляет лишний стек и сложную интеграцию с RuStore Push SDK.
- **Вариант D — Кроссплатформенный нативный UI (Flutter / Kotlin Multiplatform / React Native).**  
  Полная перепись клиентского интерфейса поверх REST/JSON API. Требует отдельной мобильной команды и серьёзного расширения API (аутентификация, пагинация, корзина без сессий, оформление заказа, локализация, юридические экраны).

### Сравнительная матрица

| Критерий | A: Kotlin `WebView` + Bridge + CCT **(Рекомендуем)** | B: TWA / PWA | C: Capacitor / Ionic | D: Flutter / KMP / React Native |
| :--- | :--- | :--- | :--- | :--- |
| **Переиспользование Django SSR** | **~95%** (все шаблоны, формы, фильтры, чекбоксы 152-ФЗ и локализация работают сразу) | ~95% | ~85–90% (нужен дополнительный слой сборки JS/Node) | **0%** (весь UI пишется с нуля; нужен полный REST API) |
| **Оценка трудозатрат MVP** | **Низкая** (56–112 ч с ИИ; 124–228 ч без ИИ) | Очень низкая (24–48 ч), но с критичными ограничениями в РФ | Средняя (100–180 ч с учётом плагинов и сборки Node) | **Высокая** (350–700+ ч без учёта доработки REST API) |
| **Оплата ЮKassa и СБП (`qr.nspk.ru`, `bank*://`)** | **Отлично**: явный перехват в `shouldOverrideUrlLoading`, `<queries>`, Chrome Custom Tabs и чистый возврат по App Links | Хорошо в Chrome, но **зависит от браузера по умолчанию** (часто ломается без Chrome на Huawei/китайских смартфонах РФ) | Средне: требуются собственные плагины / правки нативного `MainActivity` | Отлично (доступен нативный YooKassa Mobile SDK) |
| **Push-уведомления (RuStore Push SDK)** | **Нативно** (`ru.rustore.sdk:pushclient` из коробки, без трансграничной передачи ПДн) | **Слабо / проблематично**: Web Push через FCM плохо работает на устройствах без GMS и блокирует нативный RuStore Push | Сложно: нет официального плагина RuStore Push, нужно писать свой плагин Capacitor | Хорошо (есть обёртки для Flutter/RN, но требуют поддержки) |
| **Кэширование и офлайн** | **Хорошо**: `Cache-Control`/`ETag` + LRU-кэш изображений OkHttp + `WebViewAssetLoader` | Хорошо через Service Worker, но зависит от квот браузера и версии Chrome | Хорошо (Service Worker + плагины ФС) | **Отлично** (локальная БД + кэш изображений + 60/120 fps) |
| **Переиспользование (white-label)** | **Очень высокое** (Gradle `productFlavors`, один репозиторий оболочки для всех магазинов) | Высокое (шаблон Bubblewrap) | Среднее (требуется синхронизация npm и нативных конфигов) | Высокое после больших первичных инвестиций |
| **Модерация RuStore** | **Низкий риск** (главное: стабильный UX, экран заставки, офлайн-экран, декларация ЮKassa) | **Высокий риск / неприменимо** (жёсткая привязка к Chrome, слабая работа на Huawei/AOSP без Chrome) | Низкий–средний | Минимальный риск |
| **Модерация Google Play** | Средний риск (*«Минимальная функциональность» / Minimum Functionality* — компенсируется Push, App Links, кэшем, нативной навигацией) | Средний–высокий (строгая проверка WebAPK / Digital Asset Links) | Средний | Минимальный риск |
| **Стек и сопровождение** | Минимальный: Django + Kotlin (~1 500–2 500 строк оболочки) | Минимальный, но тупиковый для РФ | Лишний контур Node.js/npm в Python-команде | Высокое: две кодовые базы UI (веб + мобильная) |
| **Размер APK / UX** | ~5–12 МБ (без движка), плавный системный WebView | ~1–3 МБ (требует Chrome) | ~8–20 МБ | ~20–45 МБ, самый плавный UI |

### Обоснование выбора Варианта A

Для `marketbase` и его витрин на этапе запуска и роста **Вариант A** — оптимальный баланс цены, скорости выхода и качества:

- Мгновенно переиспользует готовую SSR-витрину, многопродавцовую корзину, чекбоксы 152-ФЗ, юридические страницы и локализацию `RU | EN`.
- Не вводит чужеродный стек Node.js (в отличие от Capacitor) и не требует замораживать продуктовые изменения ради переписывания UI (в отличие от Flutter/KMP).
- В отличие от TWA, **не зависит от наличия Google Chrome** на устройстве пользователя и поддерживает **нативный RuStore Push SDK** и контролируемый переход в приложение банка для СБП.
- Позволяет в будущем эволюционно переводить отдельные экраны (например, каталог или ленту заказов) в нативный Jetpack Compose, не ломая остальной поток (гибридная миграция).

---

## 4. Детальные технические требования к Android-оболочке (MVP + v1.1)

### 4.1. Стек, SDK и совместимость (актуально на 2027 год)

- **Язык и библиотеки:** Kotlin 2.x, Jetpack (`androidx.core:core-ktx`, `androidx.appcompat`, `androidx.webkit`, `androidx.browser` для Chrome Custom Tabs, `androidx.swiperefreshlayout`, `androidx.core:core-splashscreen`), `okhttp3` (для LRU-кэша медиа/статики).
- **`minSdk = 26` (Android 8.0):** обеспечивает совместимость с современными библиотеками Jetpack, каналами уведомлений (Notification Channels появились в API 26), а также с RuStore SDK (например, Ratings & Reviews и часть модулей требуют API 26+).
- **`compileSdk = 36` / `targetSdk = 36` (Android 16):**
  - В Google Play с **31 августа 2026 года** все новые приложения и обновления для смартфонов/планшетов обязаны таргетировать **API 36+**, а существующие приложения должны иметь не ниже API 35 для сохранения видимости новым пользователям.
  - В **RuStore** жёсткого ежегодного дедлайна, аналогичного Google Play, нет, однако таргетирование API 36 обязательно для совместимости с Android 15/16 и единого артефакта под все каналы.
  - **План на 2027 год:** заложить в регламент сопровождения обновление до **API 37 (Android 17)** ориентировочно к **августу 2027 года**.
- **Поддержка страниц памяти 16 КБ:** обязательно для любых нативных библиотек (`.so`) в составе SDK (актуальное базовое требование Android/Google Play на 2026–2027 гг.).
- **Проверка версии System WebView:** при старте вызывать `WebViewCompat.getCurrentWebViewPackage(context)`. Если WebView устарел (ниже Chromium 110 / нет поддержки нужных CSS/JS), показывать ненавязчивый баннер со ссылкой на обновление в RuStore / Google Play.

### 4.2. Единый JS-мост (`MarketBaseAndroidBridge`)

Нативная сторона регистрирует `@JavascriptInterface` под именем `window.MarketBaseAndroidBridge` (рядом с `window.Telegram.WebApp` и `window.WebApp` от MAX). В браузере и на сервере с ним работает единый JS-фасад `window.MarketBaseBridge` (см. раздел 5.2).

| Метод JS → Kotlin | Параметры | Возврат | Назначение |
| :--- | :--- | :--- | :--- |
| `getPlatformInfo()` | — | JSON `{platform: "android", appVersion, buildCode, flavor, webViewVersion, sdkInt}` | Определение версии приложения и окружения (для аналитики и флагов функций) |
| `getSafeAreaInsets()` | — | JSON `{top, right, bottom, left}` (dp/px) | Точные отступы системных баров и вырезов при режиме от края до края (edge-to-edge) |
| `setStatusBarStyle(style)` | `"light" \| "dark"`, `bgHex` | `void` | Синхронизация цвета статус-бара и иконок с темой витрины |
| `share(title, text, url)` | `String, String, String` | `Boolean` | Нативное системное меню «Поделиться» для карточки товара или ссылки на заказ |
| `openExternal(url)` | `String` | `Boolean` | Открытие платёжных URL в Chrome Custom Tabs или внешних ссылок (`tel:`, `mailto:`, карты ПВЗ, банки) в ОС |
| `haptic(type)` | `"light" \| "medium" \| "success" \| "error"` | `void` | Лёгкий тактильный отклик при добавлении в корзину и оформлении заказа |
| `getPushState()` | — | JSON `{provider, available, permission, tokenPresent}` | Проверка доступности RuStore/FCM Push и статуса разрешения |
| `requestPushPermission()` | — | `void` (ответ событием) | Контекстный запрос `POST_NOTIFICATIONS` (Android 13+) после полезного действия |
| `getPushToken()` | — | `String` (или `""`) | Получение текущего push-токена для привязки на бэкенде |
| `setBackButtonState(visible, mode)` | `Boolean, "history" \| "confirm" \| "exit"` | `void` | Синхронизация нативного жеста «Назад» с открытыми модалками/корзиной |
| `copyToClipboard(text, label)` | `String, String` | `Boolean` | Копирование трек-номера, номера заказа или реквизитов |
| `getNetworkState()` | — | JSON `{connected, type}` | Актуальное состояние сети (`wifi`/`cellular`/`none`) |
| `notifyAppReady()` | — | `void` | Сигнал скрытия экрана заставки после первой отрисовки витрины |

**События Kotlin → JS** (отправляются через `evaluateJavascript` в `CustomEvent`):

- `marketbase:pushToken` — `{ provider: "rustore" | "fcm", token: "..." }` при получении или ротации токена.
- `marketbase:appResume` — `{ source: "foreground" | "custom_tab" | "app_link" }` при возврате из банка/СБП/Custom Tab (страница заказа немедленно вызывает `sync_order_payment`).
- `marketbase:networkChange` — `{ connected: true | false, type: "..." }`.
- `window.MarketBaseBridge._onNativeBack()` — возвращает `true`, если JS закрыл модальное окно/подсказку, иначе нативный код делает `webView.goBack()` или выход по двойному нажатию.

### 4.3. Пользовательские функции оболочки (UX)

- **Экран заставки (Splash Screen, Android 12+ API):** библиотека `androidx.core:core-splashscreen`; удержание заставки через `setKeepOnScreenCondition` до `onPageCommitVisible` или `notifyAppReady()`, но с жёстким аварийным таймаутом **2,5–3 секунды**, чтобы при медленной сети приложение не «зависало» на логотипе.
- **Режим от края до края (edge-to-edge) и Safe Area Insets:** на Android 15/16 (API 35–36) этот режим включён по умолчанию. Обработчик `WindowInsetsCompat.Type.systemBars() | ime()` корректно прокидывает верхний, нижний и клавиатурный отступы (критично для формы оформления заказа и поля адреса в `cart.html`).
- **Обновление потягиванием вниз (`SwipeRefreshLayout`):** активно только когда `webView.scrollY == 0` и не открыта полноэкранная модалка/просмотрщик фото (отключается из JS при необходимости).
- **Аппаратный и предиктивный жест «Назад» (Predictive Back):** поддержка `OnBackPressedDispatcher` (Android 13–16). Порядок обработки: (1) закрытие JS-модалки → (2) `webView.goBack()` → (3) переход на главную каталога → (4) подсказка «Нажмите ещё раз для выхода».
- **Выбор файлов и фото (для индивидуальных заказов — v1.1):** реализация `WebChromeClient.onShowFileChooser` через системный **Android Photo Picker** (`ActivityResultContracts.PickVisualMedia`), не требующий опасных разрешений `READ_MEDIA_IMAGES` / `READ_EXTERNAL_STORAGE`.
- **Офлайн-экран и обработка ошибок:** перехват `onReceivedError` (для основного фрейма) и `onReceivedHttpError` (502/503/504) с показом локальной брендированной страницы из `WebViewAssetLoader` (кнопка «Повторить», телефон/email поддержки, статус сети). Системная страница Chromium (`net::ERR_INTERNET_DISCONNECTED`) пользователю не показывается.
- **Уведомление об обновлениях (In-App Update):** при старте (не чаще 1 раза в сутки) запрос `GET /api/mobile/version/?platform=android&version=<code>&flavor=<id>`. При `status = "soft"` — закрываемый баннер; при `status = "force"` — блокирующий экран со ссылкой в RuStore (или прямую загрузку APK). Для сборок из RuStore опционально подключается **RuStore App Update SDK**.

### 4.4. Кэширование и офлайн-стратегия

| Тип ресурса | Стратегия HTTP (`Caddy`/Django) | Поведение в Android-оболочке |
| :--- | :--- | :--- |
| Версионированные CSS/JS/иконки (`/static/*` с хэшем) | `Cache-Control: public, max-age=31536000, immutable` | Вечный кэш на диске + ключевые ресурсы оболочки вшиты в APK через `WebViewAssetLoader` |
| Фотографии товаров (`/media/products/*`) | `Cache-Control: public, max-age=604800, stale-while-revalidate=86400`, `ETag` | **Дисковый LRU-кэш OkHttp** (50–150 МБ настраивается для каждого варианта сборки; см. `shouldInterceptRequest`) |
| HTML-страницы каталога и карточки (`/marketplace/`, `/product/<id>/`) | `Cache-Control: no-cache`, `ETag` / `Last-Modified` | Проверка свежести через `304 Not Modified`; в офлайне — локальная заглушка (v1.1: снимок последней выдачи только для чтения) |
| Корзина, оформление, заказ, API (`/cart/`, `/orders/`, `/api/*`) | `Cache-Control: private, no-store` | **Никогда не кэшируются** — защита актуальных цен, остатков и ПДн |

**Ключевые архитектурные решения по кэшу:**

- **Перехватчик OkHttp в `WebViewClient.shouldInterceptRequest`:** перехватывает **только `GET`**-запросы к собственному домену для `/static/` и `/media/` (POST-запросы, CSRF, корзина и API идут напрямую через WebView с `CookieManager`). Это даёт предсказуемый LRU-лимит (не раздувает память устройства) и быстрый возврат фото товаров без повторных запросов к серверу.
- **`WebViewAssetLoader`:** хранит внутри APK минимальный набор (~50–150 КБ): `offline.html`, `error.html`, логотип, `placeholder.jpg` и критический CSS офлайн-экрана под виртуальным HTTPS-хостом `https://appassets.androidplatform.net/assets/...`.
- **Service Worker — сознательно не используется в MVP:** в Android-оболочке роль предкэша и сетевого перехвата уже выполняет пара `WebViewAssetLoader` + кэш OkHttp + HTTP `ETag`. Добавление Service Worker создаёт риск «застрявшего» старого JS/CSRF-токена после деплоя. Для веб-версии/PWA SW можно рассмотреть отдельно на этапе v1.1+.
- **Инвалидация кэша при деплое:** обязательное включение `ManifestStaticFilesStorage` в Django (добавление хэша содержимого в имя каждого CSS/JS файла) + передача `assets_version` в `/api/mobile/version/`, чтобы при критическом обновлении оболочка могла безопасно очистить устаревший HTTP-кэш (не трогая cookies и корзину).

### 4.5. Оплата и СБП (прямой переход в приложение банка)

Текущий бэкенд `marketbase` создаёт платёж ЮKassa с `confirmation.type = "redirect"` и `return_url` на страницу заказа. Для надёжной работы **ЮKassa + СБП** внутри Android-приложения требуется гибридный сценарий **Chrome Custom Tabs + перехват `Intent`**:

1. Покупатель оформляет заказ в `cart.html` (или нажимает «Оплатить шаг X/N» на `order_status.html` при `SeparatePaymentsRouting`).
2. JS вызывает `MarketBaseBridge.openExternal(paymentUrl)`. На старте экрана корзины Kotlin заранее прогревает Custom Tab (`CustomTabsClient.warmup()` + `mayLaunchUrl()` на домен `yoomoney.ru` / `yookassa.ru`).
3. Страница оплаты ЮKassa открывается в **Chrome Custom Tabs** (сохраняет автозаполнение карт, защищённый браузерный контекст, отсутствие багов с 3-D Secure и `window.open`). Если на устройстве нет браузера с поддержкой CCT, используется запасной вариант — системный браузер (`Intent.ACTION_VIEW`).
4. При выборе СБП ЮKassa перенаправляет на **`https://qr.nspk.ru/...`**, **`https://sub.nspk.ru/...`**, пользовательские схемы банков **`bank100000000...://`** (реестр участников НСПК: `https://qr.nspk.ru/proxyapp/c2bmembers.json`) или платёжные схемы **`sberpay://`**, **`tinkoffbank://`**, **`yoomoney://`**, **`mirpay://`**, **`intent://`**.
5. Внутри `WebViewClient.shouldOverrideUrlLoading` (если платёж или ссылка открыты в WebView) такие URI **никогда не загружаются как веб-страница**, а передаются системе через `Intent.ACTION_VIEW` с `FLAG_ACTIVITY_NEW_TASK`. Для `intent://` используется безопасный `Intent.parseUri(url, Intent.URI_INTENT_SCHEME)` с очисткой `component = null`, `selector = null` и проверкой `browser_fallback_url` только на разрешённые `https://`-хосты.
6. Для видимости установленных банковских приложений на **Android 11+ (API 30+)** в `AndroidManifest.xml` объявляется блок `<queries>`:

```xml
<queries>
    <!-- СБП / НСПК -->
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
    <!-- Основные платёжные схемы и банки (примеры из реестра НСПК c2bmembers.json) -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="sberpay" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="tinkoffbank" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="yoomoney" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="mirpay" /></intent>
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000111" /></intent> <!-- Сбербанк -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000004" /></intent> <!-- Т-Банк -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000005" /></intent> <!-- ВТБ -->
    <intent><action android:name="android.intent.action.VIEW" /><data android:scheme="bank100000000008" /></intent> <!-- Альфа-Банк -->
    <!-- Провайдер Chrome Custom Tabs -->
    <intent>
        <action android:name="android.support.customtabs.action.CustomTabsService" />
    </intent>
</queries>
```

*(Примечание: перед релизом список схем `bank100000000...` и `package_name` сверяется и дополняется по актуальному `c2bmembers.json` от НСПК.)*

7. **Если выбранный банк не установлен:** перехват `ActivityNotFoundException` с понятным сообщением («Не найдено приложение банка — выберите другой банк в списке СБП или оплатите картой»).
8. **Возврат в приложение после оплаты:** ЮKassa перенаправляет на `return_url = https://<домен>/marketplace/orders/<id>/?t=<signed_token>`. Благодаря Android App Links (раздел 4.6) система возвращает пользователя прямо в оболочку; дополнительно при любом `onResume` после запуска CCT приложение шлёт `marketbase:appResume`, а `order_status.html` сразу запускает `sync_order_payment` (с сохранением фонового опроса каждые 3,5 с).
9. **Мультипродавецкие заказы (`SeparatePaymentsRouting`):** пользователь остаётся на `order_status.html`, видит статус каждой части (`Шаг 1/N`, `Шаг 2/N`) и последовательно нажимает кнопки оплаты.
10. **Опция v2.0:** при росте оборота и необходимости привязанных карт / нативного листа оплаты возможна замена перенаправления на **YooKassa Mobile Checkout SDK** (при сохранении вебхуков на бэкенде).

### 4.6. Глубокие ссылки (Deep Links) и Android App Links

- **Файл верификации:** `https://<домен>/.well-known/assetlinks.json`.
  - Обязательные условия: строгий HTTPS (валидный публичный сертификат), `Content-Type: application/json`, **без HTTP-редиректов**, размер существенно меньше 128 КБ, доступен без авторизации и cookie.
  - В массиве `sha256_cert_fingerprints` указываются отпечатки **релизного ключа RuStore** (и отдельно ключа **Google Play App Signing**, если используется GP).
  - Важно: если в `AndroidManifest.xml` указано несколько `android:host`, **все** они обязаны успешно пройти проверку `assetlinks.json`, иначе Android может отклонить авто-верификацию всего пакета. Для `staging` и `prod` используйте разные `applicationId` и разные `productFlavors`.
- **Маршруты `intent-filter` (`android:autoVerify="true"`):**
  - `/marketplace/` (каталог)
  - `/marketplace/product/` (карточка товара)
  - `/marketplace/orders/` (страница заказа — с подписанным токеном `?t=...`)
  - `/marketplace/cart/` (корзина)
  - `/admin/` и служебные `/api/` в `intent-filter` **не включаются**.
- **Отладка и проверка при тестировании:**
  ```bash
  adb shell pm get-app-links <applicationId>
  adb shell pm verify-app-links --re-verify <applicationId>
  adb logcat -s IntentFilterIntentSvc DomainVerificationManager
  ```

### 4.7. Push-уведомления

- **Основной провайдер для РФ — RuStore Push SDK:**
  - Maven-репозиторий: `https://artifactory-external.vkpartner.ru/artifactory/maven`.
  - Актуальная линейка на конец 2026 / начало 2027 года: `ru.rustore.sdk:pushclient` **7.6.x–7.7.x / 8.x** (синхронизация версий через **`ru.rustore.sdk:rustore-bom`**).
  - **Требования к устройству:** установленный RuStore (либо резервный дистрибьютор экосистемы VK, поддерживаемый в SDK 7.6+), разрешённая фоновая работа и **авторизация пользователя в приложении RuStore**. Для проверки доступности перед запросом токена обязательно вызывается `RuStorePushClient.getInstance().available()`.
  - **Преимущество по 152-ФЗ:** доставка через российскую инфраструктуру без трансграничной передачи метаданных на серверы Google (FCM).
- **Опциональный мультипровайдер (для v1.1 / варианта Google Play):**
  - **RuStore Universal Push SDK** (`universalpush`, `universalrustore`, `universalfcm`, `universalhms`) либо отдельные варианты Gradle (`rustore` без Firebase и `gms` с FCM). Для сборки под РФ/RuStore **не включать FCM**, чтобы не создавать трансграничный канал передачи данных и лишние декларации SDK.
- **Каналы уведомлений (Notification Channels, Android 8+):**
  - `orders_critical` (IMPORTANCE_HIGH) — «Статусы заказов и доставка» (сборка, отправка, трек-номер, прибытие в ПВЗ).
  - `orders_payment` (IMPORTANCE_HIGH) — «Оплата и возвраты» (подтверждение, отмена, возврат).
  - `promos_news` (IMPORTANCE_LOW/DEFAULT, по умолчанию **выключен** до отдельного согласия) — «Акции и новинки».
- **Запрос разрешения (`POST_NOTIFICATIONS`, Android 13+ / API 33+):** запрещено показывать системный диалог на первом холодном старте. Запрос выполняется **в контекстный момент** (после оформления заказа или при нажатии «Получать уведомления о статусе» на экране заказа) с предварительным коротким объяснением.
- **Жизненный цикл токена:**
  - Получение при старте / в `RuStorePushService.onNewToken(token)` → `POST /api/mobile/push-token/` с `installation_id` (случайный UUID установки), `provider="rustore"`, `app_version`, `locale`, `promos_opt_in`.
  - При ротации токена — перезапись по `installation_id`.
  - При удалении данных / отзыве согласия / HTTP 404/410 от API RuStore Push — деактивация записи (`is_active=False`).
- **Минимизация ПДн в теле Push (152-ФЗ):** в тексте уведомления передаётся только номер заказа, статус и ссылка `/marketplace/orders/<id>/?t=<signed_token>` — **без ФИО, телефона, адреса и полного списка товаров** (экран блокировки виден посторонним).

### 4.8. Безопасность и сертификаты

- **Список разрешённых источников (origin allowlist) в WebView:** все навигации внутри WebView разрешены только для `https://<домен-магазина>` (и `appassets.androidplatform.net` для офлайн-экрана). Переход на любой внешний домен (оплата, банки, соцсети, карты ПВЗ) отправляется наружу в Chrome Custom Tabs / системный браузер.
- **Защита `@JavascriptInterface`:** в начале каждого метода проверяется текущий `webView.url` (чтобы случайный редирект или iframe не мог вызвать нативный мост). `WebView` работает без сторонних JS-скриптов.
- **Жёсткие флаги `WebSettings`:**
  - `allowFileAccess = false`
  - `allowContentAccess = false`
  - `allowFileAccessFromFileURLs = false`
  - `allowUniversalAccessFromFileURLs = false`
  - `mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW`
  - `safeBrowsingEnabled = true`
  - `setSupportMultipleWindows(false)`
  - `WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)` — отладка **строго выключена** в релизной сборке.
- **TLS / SSL:** в `onReceivedSslError` **категорически запрещён** `handler.proceed()` — всегда `handler.cancel()` и экран понятной ошибки соединения (защита от перехвата трафика MITM).
- **`network_security_config.xml`:**
  - `cleartextTrafficPermitted="false"` в продакшен-сборке (HTTP разрешён только в типе сборки `debug` для локальной разработки).
  - **Позиция по сертификатам Минцифры (`russian_trusted_root_ca.cer` из `max_ssl.py`):** на Android 7+ пользовательские сертификаты не доверяются приложениями по умолчанию. Для собственного домена витрины нужно использовать публичный УЦ (Let's Encrypt и т. п.) и **не** вшивать сторонние корневые сертификаты. Запрещено включать `<certificates src="user" />` в `<base-config>` релизной сборки (риск MITM и замечания модерации). Встраивать `russian_trusted_root_ca.cer` допустимо **только в точечный `<domain-config>`** для конкретных российских доменов, если без этого сервис действительно недоступен.
- **R8 / ProGuard и обфускация:** включить `isMinifyEnabled = true`, `isShrinkResources = true` для релиза. Обязательно сохранить parcelable-классы RuStore Push SDK:
  ```pro
  -keep public class com.vk.push.** extends android.os.Parcelable
  ```
- **Хранение ключа подписи (Keystore):** релизный `.jks` хранится вне Git (локальный зашифрованный сейф владельца + резервная копия + секреты GitHub Actions в base64). Потеря ключа делает невозможным обновление уже установленных у пользователей приложений (в RuStore и при прямом APK).

---

## 5. Необходимые доработки в `marketbase` и бэкенде

Чтобы не дублировать логику между магазинами, следующие доработки выполняются один раз в `marketbase` и переиспользуются во всех витринах (включая `artmarket`).

### 5.1. Определение платформы и оптимизация middleware / шаблонов

- **Определение платформы:** пользовательский суффикс `User-Agent` оболочки (`MarketBaseAndroid/<version> (<flavor>)`) + HTTP-заголовок `X-MarketBase-Platform: android` (для fetch-запросов) → контекстный процессор выставляет `app_platform` (`web | telegram | max | android`).
- **Облегчение `<head>` в `base.html`:** не загружать `telegram-web-app.js` (124,8 КБ) и `max-web-app.js` (27,9 КБ), если `app_platform == 'android'` (или `'web'` без хэша/параметров мессенджера) — экономия **156,3 КБ (82% статики)**.
- **Сверка middleware:** убрать дубликат `apps/marketplace/middleware.py` в витрине в пользу единого `market_base.django_app.middleware.AdaptiveCookieMiddleware`. Добавить проверку, что `X-Frame-Options: DENY` сохраняется на `/admin/`, а `frame-ancestors` не ограничивает работу WebView верхнего уровня. Для `android` при HTTPS оставить `Secure; SameSite=Lax` (или `None`, т. к. витрина открывается верхним уровнем в собственном WebView).

### 5.2. Единый фронтенд-адаптер `window.MarketBaseBridge`

Вынести логику из `base.html` и `cart.js` в общий модуль `static/market_base/js/bridge.js`:

- Унифицирует четыре среды: `web | telegram | max | android`.
- Общие методы: `getPlatform()`, `openExternalUrl(url)`, `share(...)`, `haptic(type)`, `setBackButton(visible)`, `getSafeArea()`, `requestPushPermission()`, `syncOrderOnResume(callback)`.
- Обновить `cart.html`: вместо жёсткого списка `max | telegram | web` передавать фактический `platform = MarketBaseBridge.getPlatform()` (чтобы заказы из приложения размечались `messenger_platform='android'`).
- Обновить `order_status.html`: вызывать `MarketBaseBridge.openExternalUrl(url)` также для `platform === 'android'`, и подписываться на событие `marketbase:appResume` для немедленного запуска `sync_order_payment()`.

### 5.3. Новые эндпоинты и модели

| Эндпоинт / Артефакт | Метод | Назначение и контракт |
| :--- | :---: | :--- |
| `/.well-known/assetlinks.json` | `GET` | Отдача Digital Asset Links без редиректов, `Content-Type: application/json`, значения из настроек `ANDROID_ASSETLINKS` (по списку пакетов и SHA-256 отпечатков). |
| `/api/mobile/version/` | `GET` | Параметры `platform`, `version_code`, `flavor`. Ответ: `{ min_version_code, latest_version_code, update_mode: "none" \| "soft" \| "force", store_url, direct_apk_url, apk_sha256, assets_version, message }`. |
| `/api/mobile/push-token/` | `POST` / `DELETE` | Регистрация, обновление и отзыв push-токена. Валидация CSRF/origin + ограничение частоты запросов. Модель `MobileDeviceToken` (`installation_id`, `platform`, `provider`, `token`, `app_version`, `promos_opt_in`, `is_active`, `last_seen_at`, опциональная привязка к `Order`). |
| `/manifest.webmanifest` | `GET` | Базовый манифест (имя, цвета, иконки) — недорого закрывает установку PWA и пригодится, если позже потребуется веб-установка. |
| `RuStorePushNotifier` | Бэкенд-сервис | Новый модуль в `src/market_base/notifications/rustore_push.py` рядом с `django_smtp.py`; подключается в `notify_order_paid` и при смене статуса доставки. |

### 5.4. Подписанные ссылки `order_status` (критический блокер безопасности)

- Добавить на модель `Order` поле `public_token` (криптостойкий UUID/token 32+ байта с индексом) либо использовать `django.core.signing.Signer` с длительным сроком жизни.
- Проверять токен в `order_status` и `sync_order_payment` (с сохранением обратной совместимости через сессию браузера, оформившего заказ).
- Передавать **только подписанную ссылку** `/marketplace/orders/<id>/?t=<token>` в:
  - `return_url` ЮKassa,
  - тело email-писем и сообщений ботов,
  - полезную нагрузку push-уведомлений RuStore,
  - Android App Links.

### 5.5. Статика, медиа и заголовки кэша

- Включить `ManifestStaticFilesStorage` (или `CompressedManifestStaticFilesStorage` через WhiteNoise) в базовой рекомендации `marketbase`.
- Обновить эталонный `Caddyfile`: раздача `/static/` с `immutable` на 1 год и `/media/` с `max-age=604800, stale-while-revalidate=86400` + `ETag`.
- Добавить генерацию миниатюр **WebP** при загрузке `Product.image` (Pillow уже есть в `marketbase/pyproject.toml`): вариант `thumb` (600px) для каталога и `large` (1400px) для карточки товара и увеличения.

---

## 6. Дистрибуция, публикация и юридические требования (2027, РФ)

### 6.1. RuStore (основной канал для РФ)

- **Аккаунт разработчика:** регистрация и верификация в RuStore Консоли (физлицо, ИП или юрлицо); обязательно указать актуальные контакты поддержки (email, сайт или официальную группу).
- **Модерация (автоматическая + ручная):** проверяются APK/AAB на стабильность и вредоносный код, соответствие законодательству РФ, корректность возрастного рейтинга, качество скриншотов и совпадение иконки в карточке с иконкой в устройстве. Если есть закрытый функционал — готовятся тестовые данные для модератора.
- **Платёжная политика и внешние платежи (ключевой пункт):**
  - Продажа **физических товаров** через сторонний эквайринг (ЮKassa, СБП) **разрешена**, однако правила модерации RuStore **обязывают явно задекларировать в RuStore Консоли все используемые платёжные решения** (включая собственный эквайринг и оплату на внешних веб-страницах). Скрытые незадекларированные платежи являются основанием для отказа или блокировки.
  - Требования ЗоЗПП (ФЗ № 2300-1) и 54-ФЗ / НПД должны соблюдаться полностью: итоговая цена, состав заказа и условия возврата видны до подтверждения оплаты.
  - **Ограничение «Честный ЗНАК»:** штатная платёжная система RuStore Pay не поддерживает товары с обязательной маркировкой; при появлении таких категорий на стороне продавцов используется внешний эквайринг (ЮKassa) с корректной фискализацией.
- **RuStore Push Console:** привязка проекта (`project_id`) и загрузка SHA-256 отпечатка сертификата подписи (обязательное условие получения push-токенов).
- **Новое системное требование 2026–2027 — Google Android Developer Verification:**
  - Google запустил проверку личности разработчика и регистрацию `applicationId` + ключа подписи на уровне сертифицированной ОС Android (8.0+): с **30 сентября 2026 года** пилот стартовал в Бразилии, Индонезии, Сингапуре и Таиланде, а в **2027 году** распространяется глобально на **все источники установки** (включая RuStore и прямой APK).
  - Это **не запрещает RuStore и прямую установку APK**, но устраняет анонимную установку на сертифицированных Android-устройствах. Для бесшовной установки в 2027 году разработчику понадобится зарегистрировать пакет и отпечаток подписи в **Android Developer Console** (отдельно от публикации в Google Play) либо предусмотреть риск системного предупреждения/расширенного сценария установки у пользователей с GMS.

### 6.2. Прямой APK (сайт магазина)

- Публикуется на отдельной странице `https://<домен>/app/` с кнопкой скачивания, версией, датой сборки и **контрольной суммой SHA-256**.
- Обновление контролируется через `/api/mobile/version/`.
- **Плюсы:** нулевая зависимость от модерации магазинов приложений, мгновенное исправление сбоев.
- **Минусы:** предупреждения Android при установке из «неизвестных источников», **не работают RuStore Push** без авторизованного RuStore и соответствующего сертификата (хотя если APK подписан тем же ключом, что и в RuStore, Push продолжает работать), а также влияние упомянутой выше проверки Android Developer Verification в 2027 году.

### 6.3. Google Play (нюансы 2027 для РФ)

- **Статус монетизации для российских аккаунтов:** с **26 декабря 2024 года** Google полностью приостановил услуги продавца для аккаунтов с российскими банками (финальные выплаты проведены 15 января 2025 года); покупки приложений, встроенные покупки и подписки через GP Billing для таких аккаунтов не проходят.
- **Почему продажа физических товаров технически не требует GP Billing:** правила Google Play не запрещают сторонний эквайринг для оплаты физических товаров и доставки (ЮKassa/СБП), поэтому **бесплатное** приложение-витрина теоретически не упирается в биллинг-комиссию Google.
- **Практические барьеры на 2027 год:**
  - Сложности создания, оплаты регистрационного взноса ($25) и верификации аккаунта из РФ (необходимость зарубежного юрлица/счёта для полноценной работы и стабильного доступа).
  - Риск отклонения по политике **«Минимальная функциональность» (Minimum Functionality)** (Google строже, чем RuStore, относится к WebView-приложениям; потребуются нативный Push, App Links, кэш и офлайн-UX).
  - Требование обязательного таргета **API 36+** (и **API 37** к августу 2027).
- **Рекомендация:** для российского маркетплейса **не начинать с Google Play**. Выходить туда стоит только при наличии зарубежной аудитории/юрлица и после успешного запуска в RuStore.

### 6.4. 152-ФЗ и конфиденциальность (нормы 2025–2027 гг.)

1. **Локализация БД в РФ (ч. 5 ст. 18 152-ФЗ):** первичная запись и хранение ПДн покупателей и токенов устройств выполняются исключительно на серверах на территории РФ.
2. **Запрет «пакетных» согласий (действует с сентября 2025 г.):**
   - Согласие на обработку ПДн **нельзя** объединять с публичной офертой или политикой конфиденциальности.
   - При оформлении заказа — отдельный неснятый чекбокс согласия на ПДн со ссылкой на самостоятельный документ; для рекламных push-уведомлений — **отдельное** согласие (требование ст. 18 38-ФЗ «О рекламе»).
3. **Политика конфиденциальности и раскрытие SDK:**
   - Ссылка на политику указывается **и в карточке RuStore**, **и внутри приложения** (доступна без оформления заказа).
   - В тексте политики явно перечисляются все сторонние SDK, подключённые в APK: **RuStore Push SDK (VK)**, при наличии — российская аналитика/отчёты о сбоях (**Tracer**, **AppMetrica** или самостоятельно развёрнутый **Sentry**).
   - Использование Firebase/FCM/Google Analytics в российской сборке **не рекомендуется** во избежание трансграничной передачи ПДн без отдельного согласия и уведомления РКН.
4. **Отзыв согласия и удаление данных:** внутри приложения (в разделе настроек/о приложении) должна быть понятная кнопка/инструкция: отключение push-уведомлений (удаляет `MobileDeviceToken` на бэкенде), сброс локального кэша и ссылка/email для требования об удалении персональных данных и истории заказов в установленные законом сроки.
5. **Уведомление РКН:** проверить актуальность уведомления оператора ПДн (обновление состава данных при добавлении `installation_id` и push-токенов).

---

## 7. Трудозатраты, этапы, ресурсы, риски и критерии Go/No-Go

### 7.1. Поэтапная оценка трудозатрат (WBS)

Оценки даны для **одного разработчика уровня middle/senior** (Python/Django + базовый/средний Kotlin).  
ИИ-ассистент даёт наибольшее ускорение (**2–2,5×**) на генерации шаблонного кода Kotlin-оболочки, JS-моста, новых эндпоинтов Django, ProGuard/manifest-файлов и тестов, но **не ускоряет** тестирование СБП на реальных банковских приложениях, выпуск ключей и ожидание модерации RuStore.

| Этап | Состав работ | Обычная разработка (ч / рабочие дни) | С ИИ-ассистентом (ч / рабочие дни) | Зависимости / календарный лаг |
| :--- | :--- | :---: | :---: | :--- |
| **Этап 0: Подготовка бэкенда (`marketbase` + витрина)** | Определение платформы, отключение мессенджер-SDK для Android, `window.MarketBaseBridge`, подписанный `public_token` для `order_status`/`sync`, `/.well-known/assetlinks.json`, `/api/mobile/version/`, `ManifestStaticFilesStorage`, `Cache-Control` в Caddyfile, базовый WebP-конвейер | 24–40 ч (3–5 дн.) | 10–18 ч (1,5–2,5 дн.) | Выполнена часть Этапов 1–2 (продовый HTTPS-домен) |
| **Этап 1: Базовый Android MVP (оболочка + UX)** | Проект Kotlin/Jetpack (`minSdk 26`, `targetSdk 36`), варианты `productFlavors`, `WebView`, `MarketBaseAndroidBridge`, экран заставки (Android 12+), edge-to-edge/IME, обновление потягиванием, предиктивный «Назад», офлайн/ошибки, экран обновления, R8, `network_security_config.xml` | 40–72 ч (5–9 дн.) | 18–34 ч (2,5–4,5 дн.) | Наличие тестовой HTTPS-витрины (`staging`) |
| **Этап 2: Оплата/СБП и кэширование** | Chrome Custom Tabs (`warmup`), перехват `qr.nspk.ru` / `bank100000000*://` / `sberpay://` / `tinkoffbank://` / `yoomoney://` / `mirpay://` / `intent://`, `<queries>`, LRU-кэш изображений OkHttp + `WebViewAssetLoader`, тесты возврата и `SeparatePaymentsRouting` | 28–52 ч (3,5–6,5 дн.) | 12–24 ч (1,5–3 дн.) | Живой Android-телефон + тест-оплата СБП |
| **Этап 3: Push-уведомления и App Links** | Интеграция RuStore Push SDK (`pushclient`), каналы уведомлений, контекстный `POST_NOTIFICATIONS`, `/api/mobile/push-token/` + `MobileDeviceToken` + `RuStorePushNotifier`, `autoVerify` App Links (`assetlinks.json`), минимизация ПДн в push | 32–56 ч (4–7 дн.) | 14–26 ч (2–3,5 дн.) | Верифицированный аккаунт RuStore + Push Console |
| **Этап 4: Тестирование, CI и публикация в RuStore** | Регрессия на 2–3 устройствах (Android 8/10, 13, 15/16, без GMS / Huawei), релизный keystore, сборка APK/AAB в GitHub Actions, подготовка карточки RuStore, декларация ЮKassa, прохождение модерации, страница `/app/` с SHA-256 | 32–64 ч (4–8 дн.) | 16–36 ч (2–4,5 дн.) | Модерация RuStore: обычно **+1–5 календарных дней** |
| **ИТОГО: MVP (без Push, Этапы 0+1+2+базовый тест/APK)** | Быстрый запуск рабочего APK с оплатой СБП и кэшем | **108–196 ч (14–25 раб. дн.)** | **48–92 ч (6–12 раб. дн.)** | ~2–4 календарные недели с ИИ |
| **ИТОГО: Полный v1.0 (Этапы 0–4, RuStore + Push + App Links)** | Полноценный релиз в RuStore с пушами и глубокими ссылками | **156–284 ч (20–36 раб. дн.)** | **70–138 ч (9–17 раб. дн.)** | ~3–5 календарных недель с ИИ (+ модерация) |
| **Запуск нового магазина под собственным брендом (на готовом `marketbase`)** | Новый вариант Gradle (`flavor`), иконка/заставка/палитра, `assetlinks.json`, RuStore Project ID и карточка, прогон оформления заказа/СБП | **8–16 ч (1–2 раб. дн.)** | **4–8 ч (0,5–1 раб. дн.)** | + время верификации/модерации новой карточки |

*(Опционально для v1.1: Photo Picker для референс-фото индивидуальных заказов — +6–12 ч без ИИ / +3–6 ч с ИИ; RuStore App Update SDK — +4–8 ч / +2–4 ч; вариант Google Play `gms` — от +24–40 ч с учётом тестирования и проверки.)*

### 7.2. Необходимые инструменты, инфраструктура и бюджет

| Ресурс | Назначение | Стоимость |
| :--- | :--- | :--- |
| **Android Studio + Kotlin/Gradle SDK** | Разработка, профилирование, эмулятор | Бесплатно |
| **Тестовые Android-смартфоны (1–2 шт.)** | Живая проверка СБП (Сбер/Т-Банк/ВТБ), Push, жестов «Назад», камеры и медленной сети (желательно 1 Android 13–16 и 1 старый Android 8–10 / Huawei) | Имеющийся смартфон или 10–25 тыс. ₽ разово (б/у/бюджетный тестовый телефон) |
| **RuStore Консоль разработчика** | Публикация, Push Console, App Update, аналитика сбоев | Бесплатно |
| **Боевой HTTPS-домен + сервер в РФ** | SSL (публичный УЦ), `assetlinks.json`, API, локализация 152-ФЗ | Уже требуется для веб-сайта (VPS ~500–2 500 ₽/мес) |
| **CI/CD (GitHub Actions)** | Автоматическая сборка, тесты, подпись APK/AAB | Бесплатно в рамках бесплатных лимитов для приватных/публичных репозиториев |
| **Google Play Console *(опционально)*** | Только если планируется выход на зарубежный рынок | $25 разово (требуется зарубежная карта/аккаунт) |
| **Поддержка (обновление SDK / `targetSdk` / исправление ошибок)** | Ежегодный переход API 36 → API 37, обновление RuStore Push SDK, регрессия СБП | ~12–24 ч/год (~1–3 дня в год) |

### 7.3. Ключевые риски и меры снижения

| Риск | Вероятность | Влияние | Мера снижения |
| :--- | :---: | :---: | :--- |
| Сбой возврата или открытия банка в СБП на части прошивок (MIUI/HyperOS/ColorOS/EMUI) | Средняя | Высокое | Использовать Chrome Custom Tabs + `<queries>` + явный запасной `Intent` + автоматический опрос `sync_order_payment` на `onResume` |
| Отсутствие RuStore или разлогиненный пользователь → нет push-токена | Средняя | Среднее | Всегда дублировать критичные статусы заказа на **email** (и при привязке — в Telegram/MAX); проверять `available()` |
| Блокировка установки APK в 2027 году политикой Google Android Developer Verification | Средняя | Высокое | Заранее отслеживать глобальный запуск, зарегистрировать `applicationId` и сертификат подписи в Android Developer Console |
| Отклонение модерацией RuStore из-за «незадекларированных платежей» или слабой карточки | Низкая–средняя | Среднее | Явно задекларировать ЮKassa/СБП в консоли, подготовить качественные скриншоты, честное описание и политику 152-ФЗ |
| Потеря релизного keystore | Низкая | Критическое | Хранить зашифрованную копию `.jks` + пароли в менеджере паролей и секретах CI; описать инструкцию восстановления |
| Утечка чужих заказов по последовательному `order_id` при появлении App Links / Push | Высокая (без исправления) | Критическое | Блокер Этапа 0: внедрить подписанный `public_token` до первой публичной сборки |
| Регрессия безопасности через WebView (инъекция стороннего URL в JS-мост) | Низкая | Высокое | Строгий список разрешённых источников, проверка URL внутри `@JavascriptInterface`, запрет `allowFileAccess` и `handler.proceed()` |

### 7.4. Критерии Go / No-Go

**Решение `NO-GO` (пока оставаться на вебе + Telegram/MAX Mini Apps), если:**
- Ещё не запущен боевой веб-сайт с HTTPS, ЮKassa, боевым SMTP, реальными реквизитами продавца и заменёнными/отключёнными заглушками доставки (Boxberry/5Post).
- Нет подтверждённого потока повторных заказов (ориентир: < 30–50 заказов/мес или нет стабильной базы постоянных покупателей).
- У команды нет ресурса выделить 3–5 недель на v1.0 и ~1–3 дня/год на обновление SDK.

**Решение `GO` (переходить к Этапу 0 и сборке Android-приложения), если:**
- Основная веб-витрина и платёжно-доставочный контур успешно работают в проде (закрыты Этапы 2–3 релизной готовности).
- Есть подтверждённые повторные покупатели (или запуск второго/третьего магазина на `marketbase`, что окупает единую оболочку).
- Появился бизнес-триггер: нестабильность/блокировки Telegram, потребность в бесплатных прямых push-уведомлениях для статусов заказов или требование присутствия в RuStore для роста доверия и конверсии.
