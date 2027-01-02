# Аудит производительности — `marketbase` (общее ядро, провайдеры, ORM и среда выполнения)

> 🌐 **Языки:** [English](../../audits/performance-audit.md) | **Русский**

> **Дата аудита:** `2027-01-01`  
> **Область проверки:** `p-artman/marketbase` (`435ad6d`) + измеренное профилирование эталонной витрины `p-artman/artmarket` (`c95670a`, Django `6.1.4`, Python `3.12.10`).  
> **Связанные документы:** [`docs/ru/audits/security-audit.md`](./security-audit.md), [`docs/ru/audits/release-readiness-audit.md`](./release-readiness-audit.md), `artmarket/docs/audits/security-and-performance-audit.md`.

---

## 1. Резюме профилирования (`2027-01-01`)

Проведено **реальное измерение** всех ключевых маршрутов витрины в изолированном видимом терминале Orca (этап 2B: профилирование производительности) с одноразовой SQLite БД (`profiling/perf_temp.sqlite3`), тестовыми провайдерами оплаты/доставки и `django.test.Client` + `CaptureQueriesContext`:
- **Стенд:** `25` товаров, `5` категорий, `2` продавца, `2` склада, корзина на `4` позиции из `4` разных категорий, `1` оплаченный мульти-продавецкий заказ (`3` позиции, `2` части `OrderPayment`), `1` ожидающий заказ.
- **Методика:** `1` прогревочный запрос + `5` замеров на каждый маршрут (`DEBUG=False`). Примечание: в локальной SQLite БД Django округляет время каждого отдельного SQL-запроса до `0.000` с (`< 0.5 мс`), поэтому в таблице ниже приведены как `SQL мед. (мс)`, так и точное полное время ответа сервера (`Всего мед. / макс. мс`).

### Сводные измеренные показатели (`artmarket` на базе `marketbase`)

| Маршрут / сценарий | HTTP | SQL-запросов | Дубли | SQL мед. (мс) | Всего мед. (мс) | Всего макс. (мс) | Размер ответа (Б) | Ключевой узкий узел |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `GET /marketplace/` (пустая корзина) | 200 | **7** | 0 | 0.000 | 15.000 | 16.251 | 72 952 | Запись `django_session` (`BEGIN/UPDATE/COMMIT`) на каждый GET! |
| `GET /marketplace/` (корзина 4 тов.) | 200 | **8** | 0 | 0.000 | **18.282** | 19.642 | 73 822 | Лишний `SELECT Product WHERE id IN (...)` + запись сессии на GET |
| `GET /marketplace/?search=керамика&category=2` | 200 | **7** | 0 | 0.000 | 13.662 | 14.369 | 46 761 | Лишний `SELECT Product` корзины + запись сессии на GET |
| `GET /marketplace/product/1/` (корзина 4 тов.) | 200 | **7** | 0 | 0.000 | 14.773 | 16.360 | 55 921 | Лишний `SELECT Product` корзины + запись сессии на GET |
| `GET /marketplace/cart/` (4 тов., 4 катег.) | 200 | **9** | 0 | 0.000 | 8.942 | 9.653 | **117 165** | **N+1 по `category`** (4 запроса) в `Cart.__iter__` + ~114 КБ HTML |
| `GET /marketplace/max/` (корзина 4 тов.) | 200 | **8** | 0 | 0.000 | 15.210 | 16.002 | 74 341 | То же, что каталог |
| `GET /marketplace/requisites/` | 200 | **2** | 0 | 0.000 | 2.363 | 3.018 | 43 366 | `SELECT *` на `Seller` (включая `yookassa_*` поля) без кеша |
| `GET /marketplace/offer/` | 200 | **2** | 0 | 0.000 | 1.961 | 2.297 | 45 814 | То же |
| `GET /marketplace/privacy/` | 200 | **2** | 0 | 0.000 | 2.087 | 2.476 | 47 867 | То же |
| `GET /marketplace/delivery-and-returns/` | 200 | **2** | 0 | 0.000 | 3.564 | 3.919 | 45 950 | То же |
| `GET /marketplace/api/products/` (25 тов.) | 200 | **1** | 0 | 0.000 | 2.821 | 3.669 | 24 808 | **Нет пагинации / `LIMIT`** — линейный рост памяти и трафика |
| `GET /marketplace/api/categories/` (5 катег.) | 200 | **6** | 0 | 0.000 | 2.744 | 3.354 | 1 553 | **Классический N+1** (`1 + N` `COUNT(*)`) |
| `GET /marketplace/orders/1/` (оплаченный, 2 ч.) | 200 | **16** | **1** | 0.000 | 14.385 | **20.796** | 54 688 | `refresh_from_db()` сбрасывает `prefetch_related` → дубль `Order` + N+1 `Product` |
| `GET /marketplace/orders/2/` (ожидает оплаты) | 200 | **13** | **1** | 0.000 | 11.824 | 13.182 | 52 618 | То же (+ внешний `get_status()` в бою добавит 150–600 мс) |
| `GET /marketplace/healthz/` | 200 | **0** | 0 | 0.000 | 0.305 | 0.451 | 2 | Чисто |

---

## 2. Статический аудит производительности `marketbase`

### 2.1. ORM, модели, сессии и индексы БД

| Узкий узел | Файл / символ (`marketbase`) | Воздействие | Рекомендация этапа 3 |
| :--- | :--- | :--- | :--- |
| **Запись сессии на каждый GET** | `src/market_base/django_app/cart.py:BaseCart.__init__` (стр. 56) | `self.session[cart_session_id] = session_cart` помечает сессию изменённой (если значение было перезаписано новым `dict` даже при отсутствии изменений — `django.contrib.sessions` в сочетании с присваиванием `dict` вызывает `BEGIN / UPDATE django_session / COMMIT` = **3 запроса записи на каждый read-only GET**!). На SQLite это вызывает блокировки записи (`database is locked`), на PostgreSQL — лишний WAL и рост таблиц. | Сохранять `self.session[cart_session_id]` **только** при реальном изменении содержимого (`if raw_cart != session_cart:`), а для чистого чтения корзины не перезаписывать ключ в сессии. |
| **Отсутствие `select_related` в `BaseCart.__iter__`** | `src/market_base/django_app/cart.py:BaseCart.__iter__` (стр. 113–117) | `self.product_model.objects.filter(id__in=...)` вызывает **N+1** при доступе к `product.category`, `product.warehouse`, `product.seller`/`legal_seller` (подтверждено замером: **+4 SQL-запроса** на странице корзины из 4 категорий). | Добавить опциональный `select_related` (`category`, `warehouse`) или настраиваемый `cart_select_related` на `BaseCart`. |
| **Отсутствие индексов на `payment_id` и горячих путях** | `src/market_base/django_app/models.py`: `AbstractOrder.payment_id` (стр. 483), `AbstractOrderPayment.payment_id` (стр. 663), `AbstractNpdIncomeRecord.payment_id` (стр. 744) | Вебхуки ЮKassa и идемпотентность НПД делают `filter(payment_id=...)` — без индекса это полный перебор таблицы по растущим таблицам платежей и заказов. | `db_index=True` на `AbstractOrder.payment_id` и `AbstractOrderPayment.payment_id`; `unique=True` (с индексом) на `AbstractNpdIncomeRecord.payment_id`. Добавить составные индексы `(is_active, created_at)` и `(is_active, category)` на `AbstractProduct` и `(is_active, is_default)` на `Seller`. |
| **`AbstractOrder.recalculate_status_from_parts`** | `src/market_base/django_app/models.py` (стр. 512–526) | При каждом вебхуке/синхронизации заново загружает `list(manager.all())` без кэширования уже полученных частей. | Передавать уже загруженный `parts` из обработчика вебхука/синка. |
| **Синхронная отправка email / Telegram в теле вебхука** | `src/market_base/django_app/views.py:yookassa_webhook_handler`, `notify_order_paid` | Синхронный SMTP (таймаут 15 с) и HTTP в Telegram/MAX (таймаут 15 с + повтор до 5 с) выполняются внутри HTTP-ответа на вебхук ЮKassa. При медленном SMTP ЮKassa получит таймаут и начнёт повторять вебхуки. | Вынести отправку уведомлений и email в `transaction.on_commit(...)` + лёгкую очередь задач (Celery / Dramatiq / `django-tasks` в Django 6.x!) или фоновый воркер. |

### 2.2. Внешние HTTP-провайдеры, пулинг соединений и кеширование

1. **`CdekProvider` (`src/market_base/delivery/cdek.py`):**
   - **Нет `requests.Session()`** — каждый запрос (`oauth/token`, `location/suggest/cities`, `deliverypoints`, `calculator/tarifflist`) заново устанавливает TCP + TLS соединение (+50–150 мс на вызов).
   - **Двойной `find_city_code()` в `calculate_rates()`** (стр. 253–261): вызывает `find_city_code(to_address.city)` и `find_city_code(from_address.city)` на **каждый расчёт доставки**, даже для `Москва`/`Нальчик`, без кеша!
   - **3 последовательных HTTP-запроса в `get_pickup_points()`** (стр. 176–226): `find_city_code` → `integration.cdek.ru/pvzlist/v1/json` (таймаут 5 с) → `api.cdek.ru/v2/deliverypoints` (таймаут 30 с!). При деградации второго эндпоинта пользователь ждёт **до 35 секунд**.
   - **OAuth-токен хранится только в памяти процесса** (`self._token`): при N воркерах Gunicorn каждый воркер запрашивает токен независимо.
   - **Спецификация оптимизации этапа 3:**
     - Использовать переиспользуемый `requests.Session()` с `HTTPAdapter(pool_connections=10, pool_maxsize=20)` и явными `(connect_timeout=3.0, read_timeout=8.0)`.
     - Кешировать через Django `cache` (`django.core.cache.cache`):
       - OAuth-токен СДЭК (ключ `cdek:oauth:{env}`, TTL = `expires_in - 60`).
       - `find_city_code` / `autocomplete_cities` (TTL = 7 дней / 24 часа).
       - `get_pickup_points` по `(country_code, city_code)` (TTL = 6 часов).
       - `calculate_rates` по `(from_code, to_code, is_pvz, rounded_weight_bucket)` (TTL = 10 минут).
2. **`BoxberryProvider` (`src/market_base/delivery/boxberry.py`) — устарел:**
   - При наличии `BOXBERRY_TOKEN` выполняет синхронный HTTP-запрос с `timeout=10` на нерабочую/закрывающуюся сеть Boxberry перед fallback. На этапе 3 отключить из активного опроса и заменить на `YandexDeliveryProvider`.
3. **`FivePostProvider` (`src/market_base/delivery/fivepost.py`) — заглушка:**
   - Пока не делает сетевых вызовов, но участвует в циклах фильтрации и выдачи синтетических тарифов в `artmarket`. Включать только после реальной интеграции с кешем ПВЗ.
4. **`YooKassaProvider` (`src/market_base/payments/yookassa.py`):**
   - **`_SDK_CONFIG_LOCK` (стр. 52):** глобальный `threading.RLock()` удерживается на **всё время сетевого HTTP-запроса** в `Payment.create()`, `Payment.find_one()`, `Refund.create()` (по 200–1500 мс)! При запуске Gunicorn с `--threads 4+` в мульти-продавецком режиме все потоки будут выстраиваться в очередь за этой блокировкой.
   - **Решение этапа 3:** заменить глобальный SDK-вызов (с мутируемым `Configuration`) на лёгкий per-shop `requests.Session()` с `HTTPBasicAuth(shop_id, secret_key)` и `Idempotence-Key` к официальному REST API `https://api.yookassa.ru/v3/` — это полностью устраняет `_SDK_CONFIG_LOCK` и добавляет пулинг соединений + явные таймауты!
5. **`max_ssl._ca_bundle_path()` (`src/market_base/messengers/max_ssl.py`):**
   - Собирает временный `.pem`-файл один раз на процесс (`@lru_cache(maxsize=1)`), но при перезапуске/многопроцессном Gunicorn создаёт N копий в `/tmp`. Лучше генерировать объединённый пакет CA на этапе сборки Docker-образа и передавать через `MAX_SSL_CA_BUNDLE`.

### 2.3. Инфраструктура, Gunicorn, БД и кеш

- **Gunicorn (синхронные воркеры):** `deploy/Dockerfile` запускает `--workers 2` (синхронные воркеры без потоков). Два медленных запроса к СДЭК/ЮKassa полностью блокируют весь сайт и вебхуки! Рекомендация: `--worker-class gthread --workers 2 --threads 4 --timeout 30 --keep-alive 5` (плюс отдельный пул/очередь для вебхуков/задач).
- **SQLite vs PostgreSQL:**
  - Для dev/малого односерверного SQLite обязательно включить `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;` (через сигнал `connection_created`).
  - Для PostgreSQL в проде (`lizart/settings.py`): к `conn_max_age=600` обязательно добавить `CONN_HEALTH_CHECKS=True` (иначе после рестарта БД пул раздаст «мёртвые» соединения → серия HTTP 500).
- **Кеш и сессии:**
  - Сейчас `CACHES` не настроен (дефолт Django — `LocMemCache`, не разделяется между воркерами Gunicorn). Рекомендация этапа 3: подключить **Redis** (в `docker-compose.yml`), перевести `SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'` и использовать Redis для кеша СДЭК/каталога/юридических страниц и ограничения частоты запросов.

---

## 3. План оптимизаций и статус этапа 3A (`2027-01-01`)

| Приоритет | Оптимизация | Ожидаемый эффект | Статус (`2027-01-01`) |
| :---: | :--- | :--- | :---: |
| **P0** | Убрать безусловную запись `django_session` в `Cart.__init__` / `BaseCart.__init__` | −3 SQL-запроса записи на **каждый** GET витрины, убирает блокировки SQLite и WAL-нагрузку PostgreSQL | **Исправлено на этапе 3A** |
| **P0** | Убрать внешние HTTP-запросы (ЮKassa) изнутри `transaction.atomic()` + `select_for_update()` (см. отчёт `artmarket`) | Снижает удержание блокировок БД с 1–5 с до < 20 мс; убирает взаимные блокировки и таймауты при оформлении заказа | **Исправлено на этапе 3A** |
| **P0** | Перевести Gunicorn на `gthread` (`--workers 2 --threads 4`) + добавить `CONN_HEALTH_CHECKS=True` | Устраняет полную блокировку сайта при двух медленных запросах к СДЭК/ЮKassa | **Исправлено на этапе 3A** |
| **P1** | `requests.Session()` + TTL-кеш в `CdekProvider` (`city_code`, `pvz`) — **Исправлено на этапе 3A**; Redis-кеш и `oauth`/`tariffs` — **Отложено / запланировано** | Убирает повторные TCP/TLS рукопожатия и дубли запросов городов/ПВЗ | **Исправлено на этапе 3A** (в памяти процесса) / **Отложено / запланировано** (Redis) |
| **P1** | `select_related('category', 'legal_seller', 'warehouse')` в `BaseCart`/`Cart.__iter__` и `Count` annotate в `api_categories` + пагинация `api_products` | `cart/`: 9 → ≤3 SQL; `api/categories/`: `1+N` → ≤2 SQL; ограниченная память `api/products/` | **Исправлено на этапе 3A** |
| **P1** | Индексы БД на `payment_id` (вкл. `unique=True` на `NpdIncomeRecord.payment_id`) | O(log N) вместо полного перебора таблицы при росте заказов/платежей (составные индексы `Product` — **Отложено / запланировано**) | **Исправлено на этапе 3A** |
| **P1** | Замена Boxberry на Яндекс Доставку (`BoxberryProvider` устарел) | Убирает лишний HTTP fallback на закрытую сеть ПВЗ | **Отложено / запланировано** |
| **P1** | Заменить `_SDK_CONFIG_LOCK` + мутируемый `yookassa.Configuration` на прямой REST-клиент с `requests.Session` | Убирает сериализацию платежей между потоками/продавцами | **Отложено / запланировано** |
| **P2** | Асинхронная отправка email / Telegram / MAX через `django-tasks` / очередь после `transaction.on_commit` | Вебхуки ЮKassa отвечают < 50 мс вместо секунд при задержках SMTP/мессенджеров | **Отложено / запланировано** |
| **P2** | Redis (`CACHES` + сессии `cached_db`) и кеширование юридических страниц (`only(...)`) | Убирает 1 запрос к БД на каждый просмотр оферты/политики/реквизитов | **Отложено / запланировано** |
