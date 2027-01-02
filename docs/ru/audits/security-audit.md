# Аудит безопасности — `marketbase` (и общие контракты интеграции)

> 🌐 **Языки:** [English](../../audits/security-audit.md) | **Русский**

> **Дата аудита:** `2027-01-01`  
> **Область проверки:** `p-artman/marketbase` (ветка `feat/release-readiness-admin-db-audits-sdd-tdd`, коммит `435ad6d`) во взаимодействии с эталонным потребителем `p-artman/artmarket` (`c95670a`).  
> **Характер документа:** исключительно оборонительный аудит исходного кода, оценка архитектурных рисков и спецификации исправлений для этапа 3. Эксплойты не приводятся.  
> **Связанные документы:** [`docs/ru/audits/release-readiness-audit.md`](./release-readiness-audit.md), [`docs/ru/audits/performance-audit.md`](./performance-audit.md), `artmarket/docs/audits/security-and-performance-audit.md`.

---

## 1. Исполнительное резюме

Пакет `marketbase` реализует базовые абстрактные модели (`django_app/models.py`), middleware для мини-приложений (`django_app/middleware.py`), адаптеры оплаты (`payments/yookassa.py`, `receipts.py`, `routing.py`), мессенджеров (`messengers/telegram.py`, `max_platform.py`, `max_ssl.py`), доставки (`delivery/cdek.py`, `boxberry.py`, `fivepost.py`) и уведомлений (`notifications/django_smtp.py`).

На **этапе 1 (`435ad6d`)** закрыты несколько критических дефектов:
- В `MiniAppSecurityHeadersMiddleware` восстановлена защита от clickjacking на `/admin/` (`X-Frame-Options: DENY` и `CSP frame-ancestors 'none'`) и задан явный список разрешённых `frame-ancestors` для Telegram и MAX.
- В `YooKassaProvider._extract_client_ip()` устранён обход проверки IP через подделку `X-Forwarded-For` при прямом подключении с публичного IP.
- В `TelegramPlatform` и `MaxPlatform` добавлены строгая проверка `auth_date` (запрет отсутствия, нулевого значения, истечения и сдвига в будущее > 300 с), безопасный парсинг JSON `user`, `verify_webhook_secret()` на базе `hmac.compare_digest` и убран двойной `unquote` в MAX.
- В `ManualNpdRegistrar.register_income()` добавлена идемпотентность по `payment_id` (на прикладном уровне).

Вместе с тем оставались **существенные открытые риски для этапа 3**: отсутствие токена владения заказом в `AbstractOrder` (что приводит к IDOR в приложениях-потребителях вроде `artmarket`), отсутствие атомарной блокировки строк (`select_for_update`) и уникальности в БД для `NpdIncomeRecord.payment_id` при конкурентных вебхуках, утечка `order.shipping_address` в сообщениях `notify_order_paid()` и email в логах (`152-ФЗ`), широкое окно повтора `initData` по умолчанию в Telegram (24 часа), возврат `str(e)` в API-ответе `quote_delivery`, отключение проверок TLS через `MAX_SSL_VERIFY=false` без запрета в проде и несовместимость `EMAIL_*` с Django 2028 (`MAILERS`).

---

## 2. Матрица находок по критичности (`2027-01-01`)

| ID | Критичность | Область | Файл / символ (`marketbase`) | Статус | Краткое описание риска | Цель исправления |
| :--- | :---: | :--- | :--- | :---: | :--- | :--- |
| **MB-SEC-01** | **Высокий** | IDOR / контроль доступа | `src/market_base/django_app/models.py:AbstractOrder` | **Исправлено на этапе 3A** | Добавлены `generate_order_access_token()`, `AbstractOrder.access_token` (`unique=True, db_index=True, editable=False`) и constant-time `verify_access_token()`, миграция `demo_shop/0002`. | Готово (`2027-01-01`) |
| **MB-SEC-02** | **Высокий** | Вебхуки / гонки | `src/market_base/django_app/views.py:yookassa_webhook_handler`, `_apply_webhook_to_order_part`; `models.py:AbstractNpdIncomeRecord` | **Исправлено на этапе 3A** | Добавлены `transaction.atomic()` + `select_for_update()` на `OrderPayment`/`Order`, `db_index=True` на `payment_id`, `unique=True` на `AbstractNpdIncomeRecord.payment_id` и `get_or_create` + `IntegrityError` в `ManualNpdRegistrar`. | Готово (`2027-01-01`) |
| **MB-SEC-03** | **Высокий** | Вебхуки / список IP | `src/market_base/payments/yookassa.py:YooKassaProvider.__init__`, `_extract_client_ip` | **Исправлено на этапе 3A** (список прокси — **Отложено / запланировано**) | `YOOKASSA_VERIFY_WEBHOOK_IP` теперь по умолчанию `True` при `DEBUG=False`; список `TRUSTED_PROXY_NETS` вынесен на следующий этап инфраструктуры. | Готово (ядро) / отложено (список прокси) |
| **MB-SEC-04** | **Средний** | Повтор / `initData` | `src/market_base/messengers/telegram.py:TelegramPlatform.__init__` | **Частично / отложено** (`auth_date` исправлен на этапе 1) | Окно жизни `auth_max_age_seconds=86400` (24 часа) и опциональный одноразовый nonce-кеш запланированы на следующий этап. | Отложено / запланировано |
| **MB-SEC-05** | **Средний** | CSRF / сессии | `src/market_base/django_app/views.py:bind_messenger` | **Исправлено на этапе 3A** | При смене `(platform, user_id)` вызывается `request.session.cycle_key()` и сбрасывается `bsl_messenger_cart_loaded`, устраняя фиксацию сессии и смешение корзин. | Готово (`2027-01-01`) |
| **MB-SEC-06** | **Средний** | 152-ФЗ / утечка ПДн | `src/market_base/django_app/views.py:notify_order_paid`; `notifications/django_smtp.py:_send`; `payments/receipts.py:ManualNpdRegistrar` | **Исправлено на этапе 3A** | `shipping_address` убран из уведомления в чат; добавлен `mask_email()`, email маскируется в логах `django_smtp.py` и `receipts.py`. | Готово (`2027-01-01`) |
| **MB-SEC-07** | **Средний** | Утечка ошибок / DoS | `src/market_base/django_app/views.py:quote_delivery` | **Исправлено на этапе 3A** | Введена валидация `weight_grams` (целое `1..500000` → HTTP `400`), убран `'detail': str(e)` из HTTP `502` ответа. | Готово (`2027-01-01`) |
| **MB-SEC-08** | **Средний** | TLS / конфигурация | `src/market_base/messengers/max_ssl.py:ssl_verify_arg`; `delivery/cdek.py:CdekProvider.__init__` | **Отложено / запланировано** | Жёсткий запрет `MAX_SSL_VERIFY=false` при `DEBUG=False` и отказ от sandbox-ключей по умолчанию для `CDEK_TEST=true` запланированы для усиления прод-конфигурации. | Отложено / запланировано |
| **MB-SEC-09** | **Средний** | Секреты (env var) | `src/market_base/django_app/models.py:AbstractSeller.get_yookassa_secret_key` | **Отложено / запланировано** | Белый список префиксов для `yookassa_secret_env_var` (`YOOKASSA_`, `YOOMONEY_`) запланирован на следующий этап. | Отложено / запланировано |
| **MB-SEC-10** | **Средний** | Clickjacking / CSP | `src/market_base/django_app/middleware.py:MiniAppSecurityHeadersMiddleware` | **Исправлено на этапе 3A** (`form-action` — **Отложено / запланировано**) | Заменена проверка на `path == '/admin' or path.startswith('/admin/')` и добавлены директивы `object-src 'none'; base-uri 'self'`. | Готово (`2027-01-01`) |
| **MB-SEC-11** | **Низкий** | Совместимость / Django 6.1+ | `src/market_base/notifications/django_smtp.py:DjangoEmailNotifier._send` | **Исправлено на этапе 3B** | Добавлена поддержка `settings.MAILERS` и `using=` (без устаревшего `fail_silently`) в `DjangoEmailNotifier`; `demo_shop` и `tests/conftest.py` переведены на `MAILERS`. | Готово (`2027-01-01`) |
| **MB-SEC-12** | **Низкий** | Целостность логирования | `src/market_base/payments/yookassa.py:YooKassaProvider.create_payment`; `messengers/max_platform.py:_request` | **Частично (исправлено на этапе 3A для вебхука ЮKassa)** | `yookassa_webhook_handler` больше не возвращает `str(exc)` в HTTP `403`; усечение `response.text` в `MaxApiError` — **Отложено / запланировано**. | Частично / отложено |
| **MB-SEC-13** | **Низкий** | Проверка секрета вебхуков | `src/market_base/messengers/max_platform.py:MaxPlatform.verify_webhook_secret`; `telegram.py:TelegramPlatform.verify_webhook_secret` | **Исправлено на этапе 1** | Constant-time проверка секретов `hmac.compare_digest` реализована и отказывает при пустых значениях (закрытый отказ). | Готово |
| **MB-SEC-14** | **Низкий** | Флаги cookie | `src/market_base/django_app/middleware.py:AdaptiveCookieMiddleware` | **Исправлено на этапе 1** (с оговоркой) | Корректно снимает `Secure` и понижает `SameSite=None → Lax` на plain HTTP. При этом необходимо следить, чтобы в проде за TLS-прокси `SECURE_PROXY_SSL_HEADER` доверялся только от внутреннего адреса прокси. | Этап 3 (инфра) |

---

## 3. Детальный разбор ключевых областей и спецификации исправлений (этап 3)

### 3.1. Защита от IDOR в базовой модели заказа (`MB-SEC-01`)

Ранее `AbstractOrder` (`src/market_base/django_app/models.py`) не содержала непрогнозируемого идентификатора доступа. Рекомендуется добавить в `AbstractOrder` обязательный контракт токена доступа, чтобы все проекты на базе `marketbase` (включая `artmarket`) получали защиту «из коробки»:

```python
# src/market_base/django_app/models.py (AbstractOrder)
import hmac
import secrets

def generate_order_access_token() -> str:
    # 24 случайных байта = 32 URL-safe символа (~192 бита энтропии)
    return secrets.token_urlsafe(24)

class AbstractOrder(models.Model):
    ...
    access_token = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        default=generate_order_access_token,
        editable=False,
        verbose_name='Токен доступа к заказу',
    )

    def verify_access_token(self, candidate: str | None) -> bool:
        if not candidate or not self.access_token:
            return False
        return hmac.compare_digest(
            str(candidate).encode('utf-8'),
            str(self.access_token).encode('utf-8'),
        )
```

Полная схема проверки владения, обратной совместимости с URL возврата ЮKassa, ссылками из Telegram/MAX и email приведена в `artmarket/docs/audits/security-and-performance-audit.md` (раздел 2.1).

### 3.2. Аутентификация, сессии, CSRF, CORS, CSP и clickjacking (`MB-SEC-04`, `MB-SEC-05`, `MB-SEC-10`, `MB-SEC-14`)

- **Telegram и MAX `initData`:**
  - `TelegramPlatform.validate_init_data()` и `MaxPlatform.validate_init_data()` используют HMAC-SHA256 с ключом `HMAC-SHA256(b'WebAppData', bot_token)` и `hmac.compare_digest`.
  - Рекомендация: снизить дефолт `TelegramPlatform.auth_max_age_seconds` с `86400` до `3600` (и сделать настраиваемым через `TELEGRAM_INIT_DATA_MAX_AGE_SECONDS`, а для оформления заказа — `900` с / 15 мин).
- **Фиксация сессии и изоляция корзин в `market_base.django_app.views.bind_messenger`:**
  - В отличие от `artmarket`, базовая `bind_messenger` **правильно требует** непустой `init_data` и отклоняет невалидную подпись с HTTP `401`.
  - Доработать: при смене `(platform, user_id)` относительно текущего значения `request.session['bsl_messenger_user']` вызывать `request.session.cycle_key()` и удалять `MESSENGER_CART_LOADED_KEY` (`request.session.pop('bsl_messenger_cart_loaded', None)`), чтобы исключить смешение корзин при смене аккаунта в одном браузере/WebView.
- **CSP (`MiniAppSecurityHeadersMiddleware`):**
  - Заменить `path.startswith('/admin')` на `path == '/admin' or path.startswith('/admin/')`.
  - Добавить к политике базовые директивы, не ломающие работу Mini App: `object-src 'none'; base-uri 'self'; form-action 'self' https://yookassa.ru https://yoomoney.ru`.
  - `DEFAULT_MINIAPP_FRAME_ANCESTORS` (`'self'`, `https://web.telegram.org`, `https://*.telegram.org`, `https://t.me`, `https://web.max.ru`, `https://*.max.ru`) актуален и безопасен.

### 3.3. Подлинность вебхуков и защита от гонок/повторов (`MB-SEC-02`, `MB-SEC-03`, `MB-SEC-13`)

- **ЮKassa:**
  - Положительная сторона (выполнено): `parse_webhook()` не доверяет телу уведомления и всегда перепроверяет `Payment.find_one(payment_id)` / `Refund.find_one(refund_id)` через официальный API ЮKassa, сверяя статус, сумму, валюту и `metadata.order_id`.
  - Открытые доработки этапа 3:
    1. В `AbstractOrderPayment` добавить `db_index=True` на `payment_id`; в `AbstractNpdIncomeRecord` добавить `unique=True` на `payment_id` (или `UniqueConstraint(fields=['payment_id'])` с обработкой `IntegrityError`).
    2. Обернуть обработку статуса в `yookassa_webhook_handler()` и `_apply_webhook_to_order_part()` в `transaction.atomic()` с `select_for_update()` на `part` и `order`, а отправку email и уведомлений в мессенджер вынести в `transaction.on_commit(...)`.
    3. В `YooKassaProvider.__init__`: при `not DEBUG` (когда `django.conf.settings.configured` и `settings.DEBUG is False`) по умолчанию включать `verify_webhook_ip=True`, если явное значение не передано.
    4. Добавить поддержку `YOOKASSA_TRUSTED_PROXY_NETS` (по умолчанию loopback/RFC1918), чтобы `_extract_client_ip()` учитывал `X-Forwarded-For` только когда `REMOTE_ADDR` входит в доверенные сети прокси, а не просто любой приватный IP.
- **Вебхуки Telegram и MAX:**
  - `TelegramPlatform.verify_webhook_secret()` и `MaxPlatform.verify_webhook_secret()` используют `hmac.compare_digest` и возвращают `False` при пустых секретах.
  - Добавить переиспользуемое представление `telegram_webhook_handler` в `market_base/django_app/views.py` по аналогии с `yookassa_webhook_handler`.

### 3.4. Валидация ввода, секреты и 152-ФЗ логирование (`MB-SEC-06`, `MB-SEC-07`, `MB-SEC-08`, `MB-SEC-09`)

1. **Ограничение `yookassa_secret_env_var` (`AbstractSeller.get_yookassa_secret_key`):**
   ```python
   ALLOWED_SECRET_ENV_PREFIXES = ('YOOKASSA_', 'YOOMONEY_')
   if not env_var.startswith(ALLOWED_SECRET_ENV_PREFIXES):
       raise ValueError(
           f'Имя переменной окружения {env_var!r} должно начинаться с {ALLOWED_SECRET_ENV_PREFIXES}.'
       )
   ```
   Применить ту же проверку к `env://` в `yookassa_secret_ref`.
2. **Валидация `quote_delivery` (`django_app/views.py`):**
   - Обернуть парсинг `weight_grams` в `try/except (TypeError, ValueError)` и ограничить диапазон `1 <= weight_grams <= 500_000`.
   - Убрать `'detail': str(e)` из HTTP 502 ответа (логировать исключение на сервере с `request_id`).
3. **Защита с закрытым отказом от dev-режимов в проде:**
   - `max_ssl.py:ssl_verify_arg()`: если `MAX_SSL_VERIFY=false` и Django `settings.configured and not settings.DEBUG`, выбрасывать `RuntimeError` (не позволять случайно отключить проверку TLS в проде).
   - `cdek.py:CdekProvider.__init__()`: не подставлять публичные sandbox-ключи, если `CDEK_TEST` явно не включён; рекомендуемый дефолт в библиотеке — `CDEK_TEST=false` (или требовать явного `CDEK_TEST=true` без fallback при пустых ключах).
4. **Минимизация ПДн и маскирование в логах (152-ФЗ):**
   - В `market_base/django_app/views.py:notify_order_paid()` убрать `order.shipping_address` из текста сообщения в Telegram/MAX (оставить только номер заказа, сумму и ссылку на защищённую страницу заказа — аналогично исправлению этапа 1 в `artmarket`).
   - Добавить вспомогательную функцию `mask_email(email: str) -> str` (например `a***@domain.ru`) и заменить логирование открытых email в `notifications/django_smtp.py:_send` и `payments/receipts.py:ManualNpdRegistrar`.
   - В `MaxPlatform._request` обрезать `response.text[:300]` и редактировать потенциальные заголовки/секреты перед включением в `MaxApiError`.
5. **SQLi и экранирование:**
   - В `src/market_base/django_app/` отсутствуют вызовы `.raw()`, `.extra()` и `cursor.execute()` — все запросы параметризованы через Django ORM.
   - `BaseProductAdmin.image_preview()` использует `format_html()`, а не `mark_safe()`.

### 3.5. Совместимость с Django `6.1.4` (`EMAIL_*` → `MAILERS`) и гигиена зависимостей (`MB-SEC-11`)

- Текущее окружение использует **Django `6.1.4`**, в котором глобальные настройки `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` объявлены устаревшими (`RemovedInDjango2028Warning`) и будут удалены в **Django 2028** (ранее нумеровалось как Django 7.0).
- Рекомендуется подготовить `DjangoEmailNotifier` к настройке `MAILERS`:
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
- В `marketbase/pyproject.toml` используется широкий нижний диапазон (`django>=6.0.0`, `requests>=2.31.0`, `yookassa>=3.3.0`). Для продакшена на стороне `artmarket` необходимо фиксировать версии через `uv.lock` и проверять уязвимости зависимостей (`pip-audit` / `uv audit`) в CI.

---

## 4. Статус исправлений этапа 3A (`2027-01-01`)

- **Исправлено на этапе 3A:** `MB-SEC-01` (`AbstractOrder.access_token` + `verify_access_token` + миграция `demo_shop/0002`), `MB-SEC-02` (`transaction.atomic()` + `select_for_update()` + `unique=True` на `AbstractNpdIncomeRecord.payment_id` + обработка `IntegrityError`), `MB-SEC-03` (дефолт `YOOKASSA_VERIFY_WEBHOOK_IP=True` при `DEBUG=False`), `MB-SEC-05` (`cycle_key()` и сброс `bsl_messenger_cart_loaded`), `MB-SEC-06` (`mask_email()` и удаление `shipping_address` из чат-уведомлений), `MB-SEC-07` (валидация `weight_grams` и скрытие `str(e)` на HTTP `502`), `MB-SEC-10` (точная проверка `/admin/` + `object-src 'none'; base-uri 'self'`), и `MB-SEC-12` (скрытие `str(exc)` в HTTP `403` `yookassa_webhook_handler`).
- **Отложено / запланировано:** `TRUSTED_PROXY_NETS` (часть `MB-SEC-03`), сокращение окна повтора `TelegramPlatform` и nonce-кеш (`MB-SEC-04`), жёсткий отказ для `MAX_SSL_VERIFY` / отказ от дефолтных ключей `CDEK_TEST` (`MB-SEC-08`), белый список префиксов `yookassa_secret_env_var` (`MB-SEC-09`), усечение `MaxApiError` (часть `MB-SEC-12`). `MB-SEC-11` (`EMAIL_*` → `MAILERS`) закрыт на **этапе 3B**.
