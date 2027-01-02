# Руководство по управлению базами данных и миграциям (`marketbase`)

> 🌐 **Языки:** [English](../database-management-and-migration-guide.md) | **Русский**

> **Дата актуализации:** 2027-01-01 (2027 год)  
> **Область действия:** ядро `marketbase` (`market_base.django_app.db_tools`, `market_base.django_app.db_admin`), `examples/demo_shop` и магазин `artmarket`.

---

## 1. Поддерживаемые СУБД и когда какую выбирать

| Провайдер | Когда выбирать | Драйвер Python | Пример `DATABASE_URL` (без реального пароля) |
|---|---|---|---|
| **SQLite** | Локальная разработка, автотесты, изолированная демо-витрина для скриншотов и модерации | встроенный `sqlite3` | `sqlite:///C:/path/to/demo_yoomoney.sqlite3` |
| **PostgreSQL 15–17** | Боевой магазин, высокая конкурентность, несколько воркеров Gunicorn/Uvicorn, продакшен-хостинг (Beelink / Docker / VPS) | `psycopg[binary]` (рекомендуется для Django 6) | `postgresql://app_user:<ПАРОЛЬ>@127.0.0.1:5432/marketbase?sslmode=prefer` |
| **Managed Cloud PostgreSQL** | Облачные БД (Yandex Managed Service for PostgreSQL, Timeweb Cloud, Selectel, Cloud.ru) с авто-бэкапами и SLA | `psycopg[binary]` | `postgresql://app_user:<ПАРОЛЬ>@db.host.example:6432/marketbase?sslmode=require` |
| **MySQL / MariaDB** | Совместимость с существующей инфраструктурой хостинга, где уже развёрнут MySQL 8+ / MariaDB 10.11+ | `mysqlclient` или `PyMySQL` | `mysql://app_user:<ПАРОЛЬ>@127.0.0.1:3306/marketbase` |

> **Важно по безопасности:** пароли баз данных хранятся только в `.env` / секрет-хранилище сервера. Панель `/admin/database-tools/` никогда не показывает сохранённые пароли в HTML, flash-сообщениях, логах или скачиваемых шаблонах `.env`.

---

## 2. Пошаговая инструкция по разделу «Управление базой данных» (`/admin/database-tools/`)

Раздел доступен **строго суперпользователю** (`is_active=True` и `is_superuser=True`). Для обычного сотрудника (staff) возвращается `403 Forbidden`, для неавторизованного — перенаправление на форму входа.

1. Откройте `/admin/`. Вверху страницы отображается карточка **«Управление базой данных»** — нажмите **«Открыть раздел БД →»**.
2. **Блок 1. Обзор текущей базы данных**  
   Показывает режим работы (**Демо / тестовый контур** или **Основная база**), тип СУБД, замаскированный адрес подключения, размер файла SQLite (если используется SQLite), количество применённых и ожидающих миграций, а также количество записей по каждой бизнес-модели.
3. **Блок 2. Резервное копирование и выгрузка**
   - **«Скачать JSON-снимок»** — скачивает переносимый `.json` снимок без временных системных таблиц (`contenttypes`, `auth.permission`, `sessions.session`, `admin.logentry`). Такой снимок подходит для переноса между SQLite, PostgreSQL и MySQL.
   - **«Сохранить копию на сервере»** — сохраняет `.json` в каталог `MARKETBASE_DB_BACKUP_DIR` и показывает последние 10 файлов.
   - **«Скачать файл SQLite (.sqlite3)»** — доступно только при работе на SQLite; выполняется безопасная горячая бинарная копия через `sqlite3.Connection.backup()`.
4. **Блок 3. Восстановление из JSON-снимка**
   - Выберите `.json` файл (лимит по умолчанию 25 МБ).
   - Система сначала проверяет кодировку UTF-8, структуру JSON, запрет на системные таблицы и принадлежность всех моделей к зарегистрированным Django-приложениям.
   - Перед загрузкой **автоматически создаётся страховочная копия текущей БД** (`pre-restore-*.sqlite3` или `pre-restore-*.json`) в каталоге бэкапов.
   - Затем выполняется атомарное восстановление внутри транзакции (`transaction.atomic`) и сброс последовательностей ID для PostgreSQL/MySQL.
5. **Блок 4. Демо-данные для проверок и витрины**
   - Наполнение демонстрационными товарами и профилем продавца. Если в базе уже есть данные, требуется явно отметить галочку подтверждения перезаписи/дополнения.
6. **Блок 5. Очистка тестовых заказов перед запуском**
   - Удаляет тестовые заказы (`Order`), позиции (`OrderItem`), части оплат (`OrderPayment`), задачи НПД (`NpdIncomeRecord`), корзины (`MessengerCart`), сессии и журнал админки (`LogEntry`), сбрасывая нумерацию ID на `1`.
   - **Товары, категории, склады и продавцы не удаляются.** Требуется явная галочка подтверждения.
7. **Блок 6. Мастер смены провайдера и переноса данных**
   - Выберите целевую СУБД (`PostgreSQL`, `MySQL / MariaDB`, `SQLite`), укажите хост, порт, имя базы (или путь к файлу), пользователя, пароль и `sslmode`.
   - Нажмите **«Проверить подключение»** — инструмент проверит наличие драйвера и реальное соединение с таймаутом 5 секунд, вернёт версию СУБД и безопасную маску URL.
   - Нажмите **«Скачать шаблон .env»** — получите готовый файл `.env.database.example` с плейсхолдером `<ПАРОЛЬ>` (реальный пароль нужно вписать на сервере вручную).
   - При необходимости отметьте чекбокс подтверждения и нажмите **«Перенести данные и сверить таблицы»** — система создаст страховочную копию текущей БД, применит миграции на целевой БД, перенесёт переносимый JSON-снимок и выведет таблицу сверки количества строк «Источник vs Целевая БД».

---

## 3. Схема миграций, проверка статуса и безопасный откат

### Проверка и применение миграций (CLI)

```powershell
# Проверка неприменённых миграций
python manage.py showmigrations
python manage.py migrate --plan

# Применение всех миграций
python manage.py migrate

# Проверка системных предупреждений Django
python manage.py check
```

В `artmarket` те же команды выполняются через `run_django.py`:

```powershell
python run_django.py showmigrations
python run_django.py migrate
python run_django.py check
```

### Безопасный откат миграции

1. **Перед любым откатом** снимите резервную копию (JSON-снимок + бинарную копию SQLite / `pg_dump`).
2. Проверьте план отката (к примеру, для отката `marketplace` до конкретной миграции):
   ```powershell
   python run_django.py migrate marketplace 0003_previous_migration --plan
   ```
3. Если откат затрагивает удаление колонок/таблиц, сначала убедитесь, что данные сохранены в бэкапе.
4. Выполните откат:
   ```powershell
   python run_django.py migrate marketplace 0003_previous_migration
   ```
5. При сбое восстановите базу из созданной копии (раздел 5).

---

## 4. Переключение провайдера БД (SQLite ↔ PostgreSQL ↔ MySQL)

### Способ А — через Admin DB UI (`/admin/database-tools/`)
Используйте **Блок 6 («Мастер смены провайдера и переноса данных»)**. После успешной сверки строк:
1. Вставьте скачанный шаблон в серверный `.env` и вручную укажите реальный пароль БД.
2. Перезапустите приложение (`systemd` / Docker Compose).
3. Убедитесь в `/admin/database-tools/`, что в Блоке 1 отображается новая СУБД и число записей совпадает.

### Способ Б — через CLI (`market_base.django_app.db_tools`)

```python
from market_base.django_app.db_tools import (
    build_database_url,
    migrate_data_to_target_database,
    save_portable_snapshot,
)

# 1. Сохранить страховочный JSON-снимок текущей БД
backup = save_portable_snapshot(backup_dir='./db_backups')
print('Snapshot saved:', backup)

# 2. Перенести данные в целевую БД (с автоматическими migrate + сверкой счётчиков)
target_url = build_database_url(
    'postgresql',
    host='127.0.0.1',
    port=5432,
    name='marketbase',
    user='marketbase_user',
    password=os.environ['NEW_DB_PASSWORD'],
    sslmode='prefer',
)
report = migrate_data_to_target_database(target_url, backup_dir='./db_backups')
assert report.ok, report.mismatches
print(report.message)
```

---

## 5. Стратегия резервного копирования и восстановления

| Метод | Формат | Когда использовать | Команда / механизм |
|---|---|---|---|
| **Переносимый JSON-снимок** | `.json` (UTF-8) | Переезд SQLite ↔ PostgreSQL ↔ MySQL, частичный аудит данных | UI «Скачать JSON-снимок» или `export_portable_snapshot()` / `save_portable_snapshot()` |
| **Горячая копия SQLite** | `.sqlite3` | Ежедневный быстрый бэкап локальной / демо SQLite без остановки сервиса | UI «Скачать файл SQLite» или `create_sqlite_backup()` (`sqlite3.Connection.backup`) |
| **PostgreSQL `pg_dump`** | `.dump` (custom) | Продакшен-бэкапы больших БД, включая индексы, последовательности и права | `pg_dump -Fc -U <user> -h <host> <db> > marketbase_2027-01-01.dump` |
| **PostgreSQL `pg_restore`** | из `.dump` | Полное восстановление продакшен-БД на чистый сервер | `pg_restore --clean --if-exists -U <user> -d <db> marketbase_2027-01-01.dump` |
| **Медиа-файлы товаров** | каталог `media/` | Обязательно вместе с бэкапом БД (фото товаров не хранятся внутри JSON) | `tar -czf media_2027-01-01.tar.gz media/` (или копирование Docker volume `shop-media`) |

**Регламент хранения (рекомендуемый минимум):**
- Ежедневная авто-копия БД + `media/` с глубиной 14 дней.
- Обязательная копия перед каждым релизом и перед применением новых миграций.
- Хранение минимум одной копии на отдельном носителе/объектном хранилище вне основного сервера.
- Ежемесячная тестовая проверка восстановления на изолированной временной БД.

---

## 6. Изолированная демо-БД на отдельном порту (тесты и скриншоты ЮKassa)

Для тестирования витрины, обучения менеджеров и снятия скриншотов модерации ЮKassa **никогда не используйте боевую или рабочую локальную базу**. В `artmarket` предусмотрен полностью изолированный режим через переменную `MARKETBASE_DEMO_DB_PATH`.

### Инициализация чистой демо-БД

```powershell
# Вся среда (SQLite, media, бэкапы, логи) создаётся в отдельном каталоге demo-runtime\
python run_django.py init_demo_db `
  --db-path "C:\path\to\demo-runtime\demo_yoomoney.sqlite3" `
  --media-root "C:\path\to\demo-runtime\media" `
  --with-demo-order `
  --superuser-username demo_admin `
  --superuser-password "<ПАРОЛЬ_ДЕМО_АДМИНА>"
```

Если в указанном файле SQLite уже есть данные, команда остановится с защитной ошибкой (`DemoOverwriteProtectionError`). Для осознанного повторного запуска добавьте флаг `--confirm-overwrite`.

### Запуск демо-сервера на отдельном порту (например, `:8091`)

```powershell
$env:MARKETBASE_DEMO_DB_PATH = "C:\path\to\demo-runtime\demo_yoomoney.sqlite3"
$env:MEDIA_ROOT = "C:\path\to\demo-runtime\media"
$env:MARKETBASE_DB_BACKUP_DIR = "C:\path\to\demo-runtime\backups"
$env:DJANGO_LOG_FILE = "C:\path\to\demo-runtime\demo_django.log"
$env:DEBUG = "True"
python src\artmarket\frontend\django_project\manage.py runserver 127.0.0.1:8091 --noreload
```

> В `artmarket` переменная `MARKETBASE_DEMO_DB_PATH` имеет **более высокий приоритет**, чем `DATABASE_URL`, и включает флаг `MARKETBASE_DEMO_MODE=True`. Поэтому в `/admin/database-tools/` сразу отображается жёлтый бейдж **«Демо / тестовый контур»**.

### Сброс демо-БД
Чтобы полностью сбросить демо-стенд, остановите процесс на `:8091`, удалите каталог `demo-runtime\` и заново выполните `init_demo_db`. Основная база и каталог `media/` при этом остаются нетронутыми.

---

## 7. Быстрый чек-лист при сбое

- **«Драйвер PostgreSQL не установлен»** → установите `psycopg[binary]` в виртуальное окружение / Docker-образ.
- **«Драйвер MySQL/MariaDB не установлен»** → установите `mysqlclient` (или `PyMySQL`).
- **«Снимок отклонён при проверке»** → проверьте кодировку UTF-8, размер (< 25 МБ) и убедитесь, что файл не содержит `contenttypes`, `auth.permission`, `sessions.session` или `admin.logentry`.
- **«Целевая база данных уже содержит записи»** → вы пытаетесь инициализировать демо-БД поверх непустой базы; укажите новый путь к файлу либо явно подтвердите `--confirm-overwrite`.
- **Расхождения строк после переноса** → не переключайте боевой `DATABASE_URL`, изучите список `mismatches` в отчёте, исходная БД и её страховочная копия не повреждены.

---

## 8. Помощник настройки сервисов и деплоя (`/admin/service-setup/`)

Помимо `/admin/database-tools/`, `install_db_admin()` автоматически подключает доступный только суперпользователю **помощник настройки и деплоя сервиса** по адресу `/admin/service-setup/` (ссылки есть на главной `/admin/` и внутри `/admin/database-tools/`):

- **10 сгруппированных секций:** Основные настройки/домен/БД, Telegram, MAX, YooKassa, Robokassa, Prodamus, СДЭК и карта ПВЗ, Почта России, Ozon Delivery и секрет webhook доставки, Email/SMTP.
- **Строгая защита секретов:**
  - Все токены и пароли выводятся только в маскированном виде (`••••last4`, `env://...`, `vault://...`, `fernet://••••...` или замаскированный `DATABASE_URL`).
  - Пустое поле пароля при сохранении **не затирает** уже заданный секрет (для удаления нужен явный чекбокс «Очистить»).
  - Изменения пишутся атомарно в `.env` (с резервной копией `env-backup-*.bak` и правами `0600` на POSIX); переводы строк и NUL-байты отклоняются.
  - При установленном `marketbase[crypto]` (`cryptography`) доступны генерация Fernet-ключа и создание зашифрованного снимка секретов `service-secrets.vault.json`.
- **Кнопки проверки каждого сервиса и «Проверить все сервисы»:** Django system checks и неприменённые миграции, БД (`SELECT 1`), Telegram `getMe`, MAX `/me`, YooKassa `/v3/me`, самопроверка подписи Robokassa, самопроверка HMAC Prodamus, OAuth СДЭК, Почта России (Отправка API или публичный тарифный расчёт), OAuth Ozon Delivery и SMTP-подключение. Секреты автоматически вырезаются из всех текстов ошибок.
- **Действия деплоя и перезапуска:** запуск `migrate` и `collectstatic`, таблица публичных webhook URL, регистрация Telegram webhook (строго HTTPS), скачивание шаблона `.env` без секретов и безопасный перезапуск через `restart_service_callback`, `MARKETBASE_WSGI_RELOAD_FILE` или белый список `MARKETBASE_SERVICE_RESTART_CMD` (`shell=False`). Произвольные команды из браузера запрещены.
- **Запуск в один клик из корня проекта (`setup_assistant.bat` / `setup_assistant.sh`):** на Windows достаточно дважды кликнуть `setup_assistant.bat` (на Linux/macOS — `./setup_assistant.sh` или `python run_setup_assistant.py`). Скрипт сам находит `.venv`, поднимает локальный стенд `demo_shop` на `127.0.0.1:8092` и открывает `/admin/service-setup/` в браузере (поддерживаются флаги `--port`, `--page`, `--auto-migrate`, `--no-browser`, `--check-only`).
