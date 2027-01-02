# Аудит готовности к релизу (этап 1) — `marketbase` и `artmarket`

> 🌐 **Языки:** [English](../../audits/release-readiness-audit.md) | **Русский**

> **Дата аудита:** `2027-01-01` (2027 год)  
> **Ветка:** `feat/release-readiness-admin-db-audits-sdd-tdd` (от `origin/main`)  
> **Базовые коммиты:** `marketbase` `b95fdb1` (включает PR #3), `artmarket` `900fe9d` (включает PR #6 и PR #7)  
> **Связанные документы:** [`docs/ru/legal-and-yookassa-guide.md`](../legal-and-yookassa-guide.md), `artmarket/docs/audits/integrations-audit-delivery-and-payments.md`, `artmarket/docs/DEMO_STORE_PREPARATION.md`

---

## 1. Краткое резюме для владельца (Паша)

Мы провели полную предрелизную проверку всех сервисов платформы: почтовых уведомлений, ботов и мини-приложений **Telegram** и **MAX**, платёжного контура **ЮKassa / ЮMoney** (с учётом НДС и правил 2027 года), служб доставки (**СДЭК, Boxberry, 5Post**), а также основного веб-сайта и настроек деплоя.

Все критические блокеры этапа 1, которые можно безопасно закрыть без изменения схемы базы данных, исправлены и покрыты регрессионными тестами. В частности: усилена проверка подлинности `initData` в Telegram и MAX (строгий контроль `auth_date` и защита от повторов), добавлена защита фреймов (CSP `frame-ancestors` для мини-приложений и `X-Frame-Options: DENY` для админки), исправлен сбой регистрации вебхука MAX, исправлены дублирующиеся и нулевые записи НПД в `marketbase`, закрыт обход проверки IP ЮKassa через поддельный заголовок `X-Forwarded-For`, добавлен безопасный переход к оплате в MAX (через клик пользователя) и добавлены страницы ошибок `404`/`500`.

При этом перед боевым запуском остаются важные задачи для следующих этапов: замена закрытой сети **Boxberry** на **Яндекс Доставку**, подключение реального API **5Post** (или временное отключение заглушки в проде), заполнение реальных реквизитов продавца в демо-БД и прохождение модерации ЮKassa (этап 2), защита страниц статуса заказа токеном и настройка раздачи static/media в Docker/Caddy (этап 3), а также перевод OpenSpec на актуальный формат `config.yaml` (этап 4).

---

## 2. Матрица готовности по подсистемам (`2027-01-01`)

| Подсистема | Статус ДО правок | Статус ПОСЛЕ этапа 1 | Ключевые находки и остаточные риски |
| :--- | :---: | :---: | :--- |
| **1. Email-уведомления** | Частично | **Частично (готово для SMTP)** | Нет `send_order_confirmation` при создании заказа (исправлено); не было `EMAIL_USE_SSL`/`EMAIL_TIMEOUT`/`SERVER_EMAIL` (добавлено). Осталось: настроить боевой SMTP (SPF/DKIM/DMARC), HTML-шаблоны и очередь повторов (этап 3). |
| **2. Telegram Bot и Mini App** | Частично | **Готово (с оговорками для прода)** | Отсутствовала строгая проверка `auth_date`/будущего сдвига/JSON `user` (исправлено); `MainButton` дублировал обработчики (исправлено); не было `BackButton`, `start_param`, футера с юр. ссылками и CSP `frame-ancestors` (исправлено). Осталось: перевод бота с polling на webhook в проде + `X-Telegram-Bot-Api-Secret-Token` (этап 3). |
| **3. MAX Bot и Mini App** | Блокер | **Частично (готово к тесту в MAX)** | `register_webhook_subscription` падал из-за `json_body=` вместо `json=` (исправлено); `bind_messenger` и `notify_order_paid` игнорировали `max` (исправлено); `max_marketplace_shell` игнорировал поиск и категории (исправлено); асинхронный `openLink` блокировался MAX Bridge (исправлено двухшаговым переходом на страницу заказа); двойной `unquote` в `initData` (исправлено); `max_webhook` допускал пустой секрет в проде (теперь HTTP 503). Осталось: проверить живой рендер/кнопки в реальном клиенте MAX (этап 3). |
| **4. Платежи (ЮKassa / 54-ФЗ / НПД)** | Блокер | **Готово (для этапа 1 НПД)** | Подмена `X-Forwarded-For` при прямом подключении (исправлено); `NpdReceiptStrategy.on_payment_succeeded` мог записывать сумму `0.00` для ORM `OrderPayment` (исправлено); повторный вебхук мог дублировать `NpdIncomeRecord`/письма (исправлено). Ставки НДС `1..12` (вкл. `22%` / `22/122` и УСН `5%`/`7%`) актуальны на 2027 год. Осталось: пройти модерацию ЮKassa и подключить «Чеки для самозанятых» в «Мой налог» (этап 2). |
| **5. Службы доставки** | Блокер | **Частично (СДЭК готов)** | **СДЭК API v2:** добавлены блокировка токена, повтор при 401 и параметр `country_code` (для BY на этапе 3). **Boxberry:** сеть ПВЗ закрыта `01.10.2025` после покупки Яндексом — адаптер помечен устаревшим. **5Post:** работает на локальном fallback и синтетических треках (добавлен env `FIVEPOST_BASE_URL` и предупреждение в лог). Почта России / Ozon / Яндекс Доставка — в плане этапа 3. |
| **6. Веб-сайт и прод-деплой** | Блокер | **Частично** | Отключённый `XFrameOptionsMiddleware` оставлял `/admin/` уязвимым к clickjacking (исправлено через `MiniAppSecurityHeadersMiddleware`); отсутствовали `404.html`/`500.html` (добавлены); `quantity <= 0` и `Http404` в корзине обрабатывались некорректно (исправлено); не было `select_for_update()` при списании остатка (исправлено). Осталось: **P1** IDOR на `/marketplace/orders/<id>/`, **P1** Docker/Caddy static+media (в `Dockerfile` также лишний `COPY packages ./packages`), **P1** `purge_test_data` не чистит `OrderPayment`/`NpdIncomeRecord` (этапы 2–3). |

---

## 3. Подробный разбор по сервисам и применённые фиксы этапа 1

### 3.1. Email-уведомления
- **Модули:** `market_base/notifications/protocol.py`, `console.py`, `django_smtp.py`, `factory.py`; `artmarket/.../lizart/settings.py`, `marketplace/views.py`.
- **Находки:**
  - При создании заказа письмо подтверждения (`send_order_confirmation`) не отправлялось; оба письма (`confirmation` и `receipt`) отправлялись только после оплаты.
  - В `settings.py` отсутствовали `EMAIL_USE_SSL` (для порта 465), `EMAIL_TIMEOUT` (риск зависания worker gunicorn при сбое SMTP) и `SERVER_EMAIL`.
  - В `DjangoEmailNotifier._send()` не проверялся пустой `to_email` и отсутствовал `logger.exception`.
- **Фиксы этапа 1:**
  - Добавлена проверка пустого `to_email` и `logger.exception` в `market_base/notifications/django_smtp.py`.
  - В `artmarket/lizart/settings.py` и `env.template` добавлены `EMAIL_USE_SSL`, `EMAIL_TIMEOUT` (по умолчанию `15` сек), `SERVER_EMAIL`.
  - В `artmarket/marketplace/views.py`: `create_order()` теперь отправляет `send_order_confirmation`, а `_send_order_emails()` (после подтверждения оплаты) отправляет только `send_payment_receipt`.

### 3.2. Telegram Bot и Mini App (критический приоритет)
- **Актуальность API (2026/2027):**
  - Валидация `initData`: HMAC-SHA256 с ключом `HMAC-SHA256("WebAppData", bot_token)`, `hmac.compare_digest`, обязательная проверка свежести `auth_date` (окно по умолчанию `86400` с) и запрет значений из будущего.
  - Открытие внешних ссылок (ЮKassa): `window.Telegram.WebApp.openLink(url)` вместо сырой навигации в WebView.
  - Webhook: рекомендуется `setWebhook` с параметром `secret_token` и проверкой заголовка `X-Telegram-Bot-Api-Secret-Token` в проде вместо long-polling.
  - Встроенный SDK: `static/marketplace/js/vendor/telegram-web-app.js` содержит поддержку `safeAreaInset` / `contentSafeAreaInset`.
- **Фиксы этапа 1:**
  - `market_base/messengers/telegram.py`: строгая валидация `auth_date` (присутствие, `int > 0`, истечение срока, допуск на будущее `<= 300` с), безопасный парсинг JSON `user`, `verify_webhook_secret()`, `set_webhook()`, поддержка `reply_markup` и однократный повтор при HTTP `429` в `notify_user()`.
  - `market_base/messengers/factory.py`: `get_messenger_platform(name=None)` с кэшированием по имени платформы (`maxsize=8`) и поддержкой именованных тестовых подмен.
  - `market_base/django_app/middleware.py`: `MiniAppSecurityHeadersMiddleware` выставляет `Content-Security-Policy: frame-ancestors 'self' https://web.telegram.org https://*.telegram.org https://t.me https://web.max.ru https://*.max.ru` на витрине и `X-Frame-Options: DENY` + `frame-ancestors 'none'` на `/admin/`.
  - `artmarket/templates/base.html`: компактный видимый футер с юр. ссылками внутри `.tg-compact`, отступы `safe-area`, `BSL.openExternalUrl()`, `BackButton`, обработка `start_param` (`product_<id>`, `order_<id>`).
  - `artmarket/static/marketplace/js/cart.js`: устранён баг с накоплением `MainButton.onClick` и скрыт `MainButton` корзины на страницах `/cart/` и `/orders/`.
  - `artmarket/marketplace/views.py`: передача `reply_markup` с inline-кнопками оплаты в Telegram для мульти-продавецких заказов; привязка `initData` во всех эндпоинтах корзины и расчёта доставки.

### 3.3. MAX Bot и Mini App (критический приоритет)
- **Актуальность API (2026/2027):**
  - Официальный домен Bot API: `https://platform-api2.max.ru` (заголовок `Authorization: <access_token>`, сертификаты Минцифры РФ `Russian Trusted Root/Sub CA` вшиты в `market_base/messengers/certs/`).
  - Webhooks: подписка через `POST /subscriptions` (HTTPS + `secret`), проверка заголовка `X-Max-Bot-Api-Secret`.
  - Mini App Bridge: `window.WebApp` (`max-web-app.js`), `openLink(url)` требует **синхронного жеста пользователя** — вызов внутри `.then(...)` после `fetch()` может блокироваться клиентом.
- **Фиксы этапа 1:**
  - `market_base/messengers/max_platform.py`: удалён двойной `unquote(v)` в `validate_init_data()` (сохраняет литеральный `%` в именах), добавлена строгая проверка `auth_date` и `user`, добавлены `verify_webhook_secret()`, `subscribe_webhook()`, `get_subscriptions()`, `unsubscribe_webhook()`, а также ограниченный повтор (1 попытка) при HTTP `429`/`502`/`503`/`504`.
  - `market_base/messengers/max_ssl.py`: регистрация `atexit` для удаления временного объединённого `.pem`-файла CA.
  - `artmarket/src/artmarket/backend/max_app.py`: исправлен критический баг вызова `platform._request('POST', '/subscriptions', json_body=payload)` → `json=payload`.
  - `artmarket/marketplace/views.py`: `max_webhook` теперь использует `hmac.compare_digest` (`MaxPlatform.verify_webhook_secret`) и возвращает HTTP `503` (закрытый отказ) при `DEBUG=False` и пустом `MAX_WEBHOOK_SECRET`; `max_marketplace_shell` использует общий `_filter_catalog_products()` (работают поиск и фильтр категорий).
  - `artmarket/lizart/settings.py`: добавлены `MAX_WEBAPP_URL`, `https://web.max.ru` и `https://max.ru` в `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`/`CORS_ALLOWED_ORIGINS`.
  - `artmarket/templates/marketplace/marketplace.html`, `cart.html`, `order_status.html`, `base.html`: ссылки категорий остаются внутри `/marketplace/max/`; на `cart.html` для MAX после создания заказа выполняется переход на `/orders/<id>/`, где пользователь нажимает кнопку оплаты синхронно через `BSL.openExternalUrl()`; подключён `BackButton` и сохранён видимый футер с юр. ссылками.

### 3.4. Платежи (ЮKassa / ЮMoney, 54-ФЗ, 422-ФЗ НПД)
- **Актуальность API (2026/2027):**
  - Коды `vat_code` ЮKassa `1..12` в `market_base/core/tax.py` полностью соответствуют 2026–2027 гг.: `1` (без НДС), `2` (0%), `3` (10%), `4` (20% до 2026), `5` (10/110), `6` (20/120 до 2026), `7` (5% УСН), `8` (7% УСН), `9` (5/105), `10` (7/107), `11` (22% с 01.01.2026), `12` (22/122 с 01.01.2026).
  - Все 7 официальных CIDR-подсетей вебхуков ЮKassa (`185.71.76.0/27`, `185.71.77.0/27`, `77.75.153.0/25`, `77.75.156.11/32`, `77.75.156.35/32`, `77.75.154.128/25`, `2a02:5180::/32`) присутствуют в `YOOKASSA_WEBHOOK_IP_NETWORKS`.
  - `YooKassaProvider.parse_webhook()` всегда перепроверяет платёж/возврат прямым запросом к API ЮKassa (`get_status` / `get_refund_status`).
- **Фиксы этапа 1:**
  - `market_base/payments/yookassa.py`: `_extract_client_ip()` игнорирует `X-Forwarded-For`, если `REMOTE_ADDR` — публичный IP (защита от подмены), и доверяет `X-Forwarded-For`/`X-Real-IP` только за локальным/приватным reverse-proxy (Caddy/Nginx/Docker).
  - `market_base/django_app/models.py`: добавлено вычисляемое свойство `AbstractOrderPayment.total_amount` (без миграции БД).
  - `market_base/payments/receipts.py`: `NpdReceiptStrategy.on_payment_succeeded()` корректно читает `amount`, `buyer_type`, `seller`/`legal_seller`, `order_id`, `part_id`/`part_index` и товары как с `OrderSellerPart`, так и с ORM `OrderPayment`; `ManualNpdRegistrar.register_income()` стал идемпотентным по `payment_id`.
  - `market_base/django_app/views.py`: `yookassa_webhook_handler()` разрешает провайдера конкретного продавца, не дублирует `NpdIncomeRecord` и не шлёт повторные уведомления при дубле вебхука.

### 3.5. Службы доставки
- **СДЭК API v2 (`market_base/delivery/cdek.py`):**
  - Актуальный API v2 (`https://api.cdek.ru/v2/`, тестовая песочница `https://api.edu.cdek.ru/v2/`).
  - Примечание 2026/2027: для возвратных отправлений СДЭК перешёл на флаг `has_reverse_order` вместо устаревшей допуслуги `REVERSE` (учесть при реализации возвратов на этапе 3).
  - Фиксы этапа 1: `threading.RLock()` на `_authenticate()`, автоматический повтор при HTTP `401` с обновлением токена, предупреждение при переключении на публичные sandbox-ключи, необязательный параметр `country_code='RU'` в `autocomplete_cities()` / `find_city_code()` / `get_pickup_points()` (ускоряет внедрение Беларуси `BY`).
- **Boxberry (`market_base/delivery/boxberry.py`):**
  - **P0/P1 риск:** весной 2025 года Boxberry был приобретён Яндексом; с **1 октября 2025 года** самостоятельная сеть ПВЗ Boxberry прекратила работу. Адаптер помечен как устаревший (`DEPRECATED`) с однократным предупреждением в лог; на этапе 3 подлежит замене на `YandexDeliveryProvider` (`b2b-authproxy.taxi.yandex.net` / `/b2b/cargo/integration/v2/...`).
- **5Post (`market_base/delivery/fivepost.py`):**
  - Текущая реализация использует локальные резервные словари городов/ПВЗ и синтетические трек-номера. Добавлен env `FIVEPOST_BASE_URL` (без жёсткой привязки к `api-preprod-gws.x5.ru`) и однократное предупреждение в лог. Не включать в боевую витрину как живого перевозчика до интеграции боевого API X5.
- **Прочее (фикс этапа 1):** в `artmarket/marketplace/views.py` убран жёсткий fallback почтового индекса Нальчика `'360000'` для других городов.

### 3.6. Веб-сайт и деплой
- **Фиксы этапа 1:**
  - `MiniAppSecurityHeadersMiddleware` возвращает защиту от clickjacking на `/admin/` (`X-Frame-Options: DENY` + `frame-ancestors 'none'`) и задаёт строгий CSP на витрине.
  - В `lizart/settings.py` добавлены `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'`, env-управляемые `SECURE_HSTS_*` и `SECURE_SSL_REDIRECT` при `DEBUG=False`.
  - В `views.py`: валидация `quantity > 0`, корректный возврат HTTP `404` при отсутствующем товаре (вместо `500`), блокировка строк `Product.objects.select_for_update()` внутри транзакции `create_order()`.
  - Добавлены шаблоны ошибок `templates/404.html` и `templates/500.html` (без непереведённых ключей `data-i18n`).
- **Остаточные блокеры деплоя (зафиксированы для этапов 2–3):**
  - **P1 (IDOR):** `/marketplace/orders/<order_id>/` и `/marketplace/api/orders/<order_id>/sync/` доступны по числовому ID без подписанного токена/владения сессией (добавить HMAC/UUID-токен на этапе 3, обновив тесты).
  - **P1 (`deploy/Dockerfile` и `Caddyfile`):** `Dockerfile` содержит `COPY packages ./packages` (директории `packages` нет в `artmarket`), а `Caddyfile` проксирует всё на `gunicorn` без раздачи `/static/` и `/media/` (в проде при `DEBUG=False` Django не отдаёт static/media — нужен WhiteNoise или Caddy `file_server`).
  - **P1 (`artmarket/requirements.txt`):** закомментированы Django/DRF/Pillow — источником правды является `pyproject.toml`.
  - **P1 (`seed_demo_store` и `purge_test_data`):** `seed_demo_store` создаёт `SellerProfile`, но не создаёт юридического `Seller` (поэтому страницы `/offer/`, `/privacy/`, `/requisites/` показывают предупреждение-заготовку), а `purge_test_data` не очищает `OrderPayment` и `NpdIncomeRecord` (исправить на этапе 2).

---

## 4. Чек-лист модерации и одобрения ЮKassa / ЮMoney (для этапа 2)

> **Важно (исправление устаревшей документации):** в `artmarket/docs/DEMO_STORE_PREPARATION.md` указан старый путь вебхука `/marketplace/webhook/yookassa/`. Актуальный боевой URL в `urls.py`: **`https://<ваш-домен>/marketplace/api/webhooks/yookassa/`**!

### 4.1. Обязательные требования к сайту / витрине
- [ ] **HTTPS / SSL:** валидный сертификат, весь сайт и оплата работают строго по `https://`, без смешанного содержимого (mixed content).
- [ ] **Реальный каталог без заглушек:** никаких «Test 1», «Lorem Ipsum», цен `1 ₽`, водяных знаков. У каждого товара — реальное фото, подробное описание (материал, размер, вес), цена в `₽`, статус «В наличии».
- [ ] **Обязательные юридические страницы (ссылки видны в футере на сайте, в Telegram и MAX):**
  - [ ] **Реквизиты продавца (`/marketplace/requisites/`):** заполнена запись `Seller` (ФИО самозанятого + ИНН 12 цифр либо ИП/ООО + ОГРНИП/ОГРН + ИНН; телефон, активный email, адрес для претензий).
  - [ ] **Публичная оферта (`/marketplace/offer/`):** стороны, порядок оформления/акцепта, оплата, ссылки на доставку/возврат и политику ПДн.
  - [ ] **Политика обработки ПДн 152-ФЗ (`/marketplace/privacy/`):** оператор, состав данных, третьи лица (ЮKassa, службы доставки, SMTP), локализация БД в РФ, порядок отзыва согласия; при оформлении заказа — **снятый по умолчанию чекбокс** согласия.
  - [ ] **Доставка и возврат (`/marketplace/delivery-and-returns/`):** способы/сроки/расчёт доставки, отказ до получения и 7 дней после (ст. 26.1 ЗоЗПП / ПП РФ № 2463), порядок и срок возврата денег (10 дней), исключение для товаров под заказ.
- [ ] **Логотипы и безопасность платежей (усилить на этапе 2):** разместить в футере/корзине указание способов оплаты (**МИР, Visa, Mastercard, СБП**) и уведомление, что оплата проходит на защищённой стороне ООО НКО «ЮМани» (ЮKassa, PCI DSS, TLS).
- [ ] **Категории товаров:** отсутствуют запрещённые категории (алкоголь, табак, БАД/лекарства без лицензии, оружие, реплики). Для самозанятых (422-ФЗ) — только изделия собственного производства (`is_resale=False`, `is_excisable=False`, `requires_marking=False`).

### 4.2. Фискализация (54-ФЗ vs НПД «Мой налог») и вебхук
- [ ] **Самозанятый (НПД, этап 1):** в ЛК ЮKassa подключена услуга «Чеки для самозанятых» и подтверждён партнёр ООО НКО «ЮМани» в приложении ФНС «Мой налог» (*Прочее → Партнёры*). В `marketbase` блок `receipt` для НПД **не отправляется**.
- [ ] **ИП / ООО (при переходе):** подключены «Чеки от ЮKassa» или своя облачная ККТ 54-ФЗ; заданы корректные `tax_regime` (`tax_system_code`) и `vat_rate` (`vat_code` `1..12` с учётом ставки НДС **22%** с 2026 г. и ставок УСН **5%/7%** при превышении порога 20 млн ₽ в 2027 г.).
- [ ] **HTTP-уведомления ЮKassa:** URL `https://<домен>/marketplace/api/webhooks/yookassa/`, события: `payment.succeeded`, `payment.waiting_for_capture`, `payment.canceled`, `refund.succeeded`; включён флаг `YOOKASSA_VERIFY_WEBHOOK_IP=true`.
- [ ] **Обратный URL:** задан реальный `PAYMENT_RETURN_URL=https://<домен>/marketplace/orders/` (не `https://t.me/`).

### 4.3. Точный перечень скриншотов для модерации ЮKassa / ЮMoney (этап 2)
Сделать на этапе 2 на демонстрационной БД с заполненным `Seller` (без тестовых цен `1 ₽` и без заглушек):
1. **Главная страница каталога** (`/marketplace/`): шапка, категории, поиск, карточки товаров с реальными фото, ценами в `₽`, бейджами «В наличии» и **футером со всеми 4 юридическими ссылками** (плюс логотипы МИР/СБП после добавления на этапе 2).
2. **Карточка товара** (`/marketplace/product/<id>/`): крупное фото, полное описание, цена, блок мастерской (график работы и срок отправки «на следующий рабочий день»).
3. **Корзина** (`/marketplace/cart/`): добавленные товары, количество, сумма товаров и рассчитанная доставка.
4. **Модальное окно выбора доставки**: город, выбранный ПВЗ / адрес курьера, список тарифов с ценами и сроками.
5. **Модальное окно оформления заказа**: поля ФИО, телефон, email, сводка доставки, **чекбокс согласия 152-ФЗ (не отмечен по умолчанию!)** и ссылки на Оферту и Доставку/возврат.
6. **Страница оплаты ЮKassa (тестовый шлюз)**: переадресация с описанием заказа и суммой.
7. **Страница статуса заказа после оплаты** (`/marketplace/orders/<id>/`): статус «Оплачен», состав, сумма, доставка, уведомление о чеке.
8. **Юридические страницы (4 скриншота):** `/marketplace/requisites/` (заполненный `Seller`), `/marketplace/offer/`, `/marketplace/privacy/`, `/marketplace/delivery-and-returns/`.
9. **Дополнительно (для канала Telegram / MAX):** стартовый экран бота с кнопкой «Открыть магазин» и ссылками на Оферту и Политику ПДн, а также каталог внутри Mini App.

---

## 5. Перекрёстные задачи для этапов 2–4

- **Этап 2 (Демо-БД / панель управления БД / скриншоты ЮMoney):**
  - Добавить создание юридического `Seller` (и привязку к `Product.legal_seller`) в `seed_demo_store` (с тестовыми/валидными реквизитами, без реальных секретов в git).
  - Исправить `purge_test_data`: добавить очистку `OrderPayment`, `NpdIncomeRecord` и сброс их последовательностей (sequence).
  - Добавить в футер и/или окно оформления заказа логотипы МИР / СБП и строку о безопасности ЮKassa.
  - Подготовить 9+ скриншотов из раздела 4.3 и актуализировать путь вебхука в `DEMO_STORE_PREPARATION.md`.
- **Этап 3 (Мультистрановость / производительность / живой UX):**
  - Заменить устаревший `BoxberryProvider` на `YandexDeliveryProvider`; решить вопрос с боевым API `5Post` (или временно скрыть его из прод-конфигурации); добавить Почту России и Ozon Доставку, а также поддержку Беларуси (`BY`) в `views.py` и `CdekProvider`.
  - Добавить подписанный токен доступа на `/marketplace/orders/<id>/` и `/api/orders/<id>/sync/` (устранение IDOR).
  - Починить `deploy/Dockerfile` (убрать несуществующий `COPY packages`, корректно установить `marketbase`) и настроить раздачу `/static/` и `/media/` (WhiteNoise или Caddy).
  - Провести живое тестирование внутри реальных клиентов Telegram и MAX (safe-area, клавиатура, `BackButton`, `openLink`, тёмная тема).
  - Перевести Telegram-бота в проде на webhook (`set_webhook` + `X-Telegram-Bot-Api-Secret-Token`).
  - Заменить закомментированный `artmarket/requirements.txt` на синхронизированный с `pyproject.toml`.
- **Этап 4 (OpenSpec SDD / TDD):**
  - Установить Node.js/npm (или `@fission-ai/openspec`) и мигрировать устаревший `artmarket/openspec/project.md` в современный `openspec/config.yaml`.
  - Завести `marketbase/openspec/` с базовыми спецификациями по всем контрактам (`payments`, `delivery`, `messengers`, `notifications`, `django_app`).
  - Покрыть недостающими контрактами и тестами новые провайдеры и сценарии безопасности (IDOR, CSP, ограничение частоты запросов).
