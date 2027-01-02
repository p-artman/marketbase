# Database Management and Migration Guide (`marketbase`)

> 🌐 **Languages:** **English** | [Русский](ru/database-management-and-migration-guide.md)

> **Last updated:** 2027-01-01 (2027)  
> **Scope:** `marketbase` core (`market_base.django_app.db_tools`, `market_base.django_app.db_admin`), `examples/demo_shop`, and the `artmarket` store.

---

## 1. Supported DBMSs and When to Choose Each

| Provider | When to choose | Python driver | Example `DATABASE_URL` (no real password) |
|---|---|---|---|
| **SQLite** | Local development, automated tests, isolated demo storefront for screenshots and moderation | built-in `sqlite3` | `sqlite:///C:/path/to/demo_yoomoney.sqlite3` |
| **PostgreSQL 15–17** | Production store, high concurrency, multiple Gunicorn/Uvicorn workers, production hosting (Beelink / Docker / VPS) | `psycopg[binary]` (recommended for Django 6) | `postgresql://app_user:<PASSWORD>@127.0.0.1:5432/marketbase?sslmode=prefer` |
| **Managed Cloud PostgreSQL** | Cloud databases (Yandex Managed Service for PostgreSQL, Timeweb Cloud, Selectel, Cloud.ru) with automated backups and SLA | `psycopg[binary]` | `postgresql://app_user:<PASSWORD>@db.host.example:6432/marketbase?sslmode=require` |
| **MySQL / MariaDB** | Compatibility with existing hosting infrastructure already running MySQL 8+ / MariaDB 10.11+ | `mysqlclient` or `PyMySQL` | `mysql://app_user:<PASSWORD>@127.0.0.1:3306/marketbase` |

> **Security note:** Database passwords are stored only in `.env` or a server secret store. The `/admin/database-tools/` panel never exposes saved passwords in HTML, flash messages, logs, or downloaded `.env` templates.

---

## 2. Step-by-Step Guide to the Database Management Panel (`/admin/database-tools/`)

This section is available **strictly to superusers** (`is_active=True` and `is_superuser=True`). Regular staff users receive `403 Forbidden`, and unauthenticated users are redirected to the login form.

1. Open `/admin/`. At the top of the page, find the **Database Management** card and click **Open DB panel →**.
2. **Block 1. Current Database Overview**  
   Displays the operating mode (**Demo / test environment** or **Primary database**), DBMS engine, masked connection string, SQLite file size (when using SQLite), counts of applied and pending migrations, and row counts per business model.
3. **Block 2. Backup and Export**
   - **Download JSON snapshot** — downloads a portable `.json` snapshot excluding transient system tables (`contenttypes`, `auth.permission`, `sessions.session`, `admin.logentry`). Suitable for moving data across SQLite, PostgreSQL, and MySQL.
   - **Save backup on server** — saves a `.json` file to `MARKETBASE_DB_BACKUP_DIR` and lists the 10 most recent backups.
   - **Download SQLite file (`.sqlite3`)** — available only when running on SQLite; creates a safe hot binary backup via `sqlite3.Connection.backup()`.
4. **Block 3. Restore from JSON Snapshot**
   - Choose a `.json` file (default size limit: 25 MB).
   - The system first validates UTF-8 encoding, JSON structure, absence of restricted system tables, and that every model belongs to a registered Django app.
   - Before loading, a **safety backup of the current DB** (`pre-restore-*.sqlite3` or `pre-restore-*.json`) is automatically created in the backup directory.
   - An atomic restore runs inside `transaction.atomic`, followed by ID sequence resets for PostgreSQL/MySQL.
5. **Block 4. Demo Data for Verification and Storefront Preview**
   - Populates sample products and a seller profile. If the database already contains records, you must explicitly check the confirmation box to overwrite or append.
6. **Block 5. Clean Up Test Orders Before Launch**
   - Removes test orders (`Order`), line items (`OrderItem`), payment parts (`OrderPayment`), NPD income records (`NpdIncomeRecord`), carts (`MessengerCart`), sessions, and the admin log (`LogEntry`), resetting ID sequences to `1`.
   - **Products, categories, warehouses, and sellers are not deleted.** Requires an explicit confirmation checkbox.
7. **Block 6. Provider Switch and Data Migration Wizard**
   - Select the target DBMS (`PostgreSQL`, `MySQL / MariaDB`, `SQLite`) and provide host, port, database name (or file path), user, password, and `sslmode`.
   - Click **Test connection** — checks driver availability and performs a real connection test with a 5-second timeout, returning the DBMS version and a safely masked URL.
   - Click **Download `.env` template** — downloads `.env.database.example` with a `<PASSWORD>` placeholder (fill in the real password manually on the server).
   - If desired, check the confirmation box and click **Migrate data and verify tables** — the tool creates a safety backup of the current DB, runs migrations on the target DB, transfers the portable JSON snapshot, and renders a row-count reconciliation table ("Source vs Target DB").

---

## 3. Migration Schema, Status Checks, and Safe Rollback

### Checking and Applying Migrations (CLI)

```powershell
# Check unapplied migrations
python manage.py showmigrations
python manage.py migrate --plan

# Apply all migrations
python manage.py migrate

# Check Django system warnings
python manage.py check
```

In `artmarket`, run the same commands through `run_django.py`:

```powershell
python run_django.py showmigrations
python run_django.py migrate
python run_django.py check
```

### Safe Migration Rollback

1. **Before any rollback**, take a full backup (JSON snapshot + binary SQLite copy / `pg_dump`).
2. Inspect the rollback plan (for example, rolling `marketplace` back to a specific migration):
   ```powershell
   python run_django.py migrate marketplace 0003_previous_migration --plan
   ```
3. If the rollback drops columns or tables, confirm first that your data is preserved in the backup.
4. Execute the rollback:
   ```powershell
   python run_django.py migrate marketplace 0003_previous_migration
   ```
5. If anything fails, restore the database from the backup (Section 5).

---

## 4. Switching DB Providers (SQLite ↔ PostgreSQL ↔ MySQL)

### Method A — via Admin DB UI (`/admin/database-tools/`)
Use **Block 6 (Provider Switch and Data Migration Wizard)**. After row counts match:
1. Paste the downloaded template into the server `.env` and fill in the real database password manually.
2. Restart the application (`systemd` / Docker Compose).
3. Open `/admin/database-tools/` and verify in Block 1 that the new DBMS is active and record counts match.

### Method B — via CLI (`market_base.django_app.db_tools`)

```python
from market_base.django_app.db_tools import (
    build_database_url,
    migrate_data_to_target_database,
    save_portable_snapshot,
)

# 1. Save a safety JSON snapshot of the current DB
backup = save_portable_snapshot(backup_dir='./db_backups')
print('Snapshot saved:', backup)

# 2. Migrate data to the target DB (with automatic migrate + row-count verification)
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

## 5. Backup and Restore Strategy

| Method | Format | When to use | Command / mechanism |
|---|---|---|---|
| **Portable JSON snapshot** | `.json` (UTF-8) | Moving across SQLite ↔ PostgreSQL ↔ MySQL, partial data audits | UI "Download JSON snapshot" or `export_portable_snapshot()` / `save_portable_snapshot()` |
| **SQLite hot backup** | `.sqlite3` | Fast daily backup of local / demo SQLite without downtime | UI "Download SQLite file" or `create_sqlite_backup()` (`sqlite3.Connection.backup`) |
| **PostgreSQL `pg_dump`** | `.dump` (custom) | Production backups of large databases including indexes, sequences, and privileges | `pg_dump -Fc -U <user> -h <host> <db> > marketbase_2027-01-01.dump` |
| **PostgreSQL `pg_restore`** | from `.dump` | Full production database restore onto a clean server | `pg_restore --clean --if-exists -U <user> -d <db> marketbase_2027-01-01.dump` |
| **Product media files** | `media/` directory | Mandatory alongside DB backups (product photos are not stored in JSON) | `tar -czf media_2027-01-01.tar.gz media/` (or copy Docker volume `shop-media`) |

**Retention policy (recommended minimum):**
- Automated daily backup of DB + `media/` with 14-day retention.
- Mandatory backup before every release and before applying new migrations.
- Keep at least one copy on separate storage or object storage off the primary server.
- Monthly test restore onto an isolated temporary database.

---

## 6. Isolated Demo DB on a Separate Port (Testing and YooKassa Screenshots)

For storefront testing, manager training, and capturing YooKassa moderation screenshots, **never use the production or primary local database**. `artmarket` provides a fully isolated mode controlled by `MARKETBASE_DEMO_DB_PATH`.

### Initializing a Clean Demo DB

```powershell
# The entire environment (SQLite, media, backups, logs) is created inside demo-runtime\
python run_django.py init_demo_db `
  --db-path "C:\path\to\demo-runtime\demo_yoomoney.sqlite3" `
  --media-root "C:\path\to\demo-runtime\media" `
  --with-demo-order `
  --superuser-username demo_admin `
  --superuser-password "<DEMO_ADMIN_PASSWORD>"
```

If the target SQLite file already contains data, the command stops with a safeguard error (`DemoOverwriteProtectionError`). Pass `--confirm-overwrite` to re-initialize intentionally.

### Starting the Demo Server on a Separate Port (e.g., `:8091`)

```powershell
$env:MARKETBASE_DEMO_DB_PATH = "C:\path\to\demo-runtime\demo_yoomoney.sqlite3"
$env:MEDIA_ROOT = "C:\path\to\demo-runtime\media"
$env:MARKETBASE_DB_BACKUP_DIR = "C:\path\to\demo-runtime\backups"
$env:DJANGO_LOG_FILE = "C:\path\to\demo-runtime\demo_django.log"
$env:DEBUG = "True"
python src\artmarket\frontend\django_project\manage.py runserver 127.0.0.1:8091 --noreload
```

> In `artmarket`, `MARKETBASE_DEMO_DB_PATH` takes **higher priority** than `DATABASE_URL` and enables `MARKETBASE_DEMO_MODE=True`. As a result, `/admin/database-tools/` displays a yellow **Demo / test environment** badge.

### Resetting the Demo DB
To completely reset the demo instance, stop the process on `:8091`, delete the `demo-runtime\` directory, and re-run `init_demo_db`. The primary database and `media/` directory remain untouched.

---

## 7. Quick Failure Checklist

- **"PostgreSQL driver is not installed"** → install `psycopg[binary]` into your virtual environment / Docker image.
- **"MySQL/MariaDB driver is not installed"** → install `mysqlclient` (or `PyMySQL`).
- **"Snapshot rejected during validation"** → check UTF-8 encoding, file size (< 25 MB), and confirm the file excludes `contenttypes`, `auth.permission`, `sessions.session`, and `admin.logentry`.
- **"Target database already contains records"** → you are trying to initialize a demo DB over a non-empty database; specify a new path or explicitly pass `--confirm-overwrite`.
- **Row-count mismatches after migration** → do not switch production `DATABASE_URL`; inspect `mismatches` in the report. The source database and its safety backup remain intact.

---

## 8. Deploy and Service Setup Assistant (`/admin/service-setup/`)

In addition to `/admin/database-tools/`, `install_db_admin()` mounts the superuser-only **Deploy and Service Setup Assistant** at `/admin/service-setup/` (linked from both `/admin/` and `/admin/database-tools/`):

- **10 grouped integration sections:** General/Domain/Security/DB, Telegram, MAX, YooKassa, Robokassa, Prodamus, CDEK + PVZ Map, Russian Post, Ozon Delivery + Delivery Webhook Secret, and Email/SMTP.
- **Strict secret masking & safety:**
  - Secret fields always render masked (`••••last4`, `env://...`, `vault://...`, `fernet://••••...`, or masked `DATABASE_URL`).
  - Leaving a password input blank keeps the existing saved value (explicit clearing requires the **Clear** checkbox).
  - Updates are written atomically to `.env` (with a timestamped backup and `0600` permissions on POSIX); newline/NUL injection is rejected.
  - Optional Fernet key generation and encrypted `service-secrets.vault.json` backup are available when `marketbase[crypto]` (`cryptography`) is installed.
- **Per-service "Check" buttons & "Check all":** probes Django system checks & pending migrations, DB `SELECT 1`, Telegram `getMe`, MAX `/me`, YooKassa `/v3/me`, Robokassa signature self-test, Prodamus HMAC self-test, CDEK OAuth, Russian Post (Otpravka API or public tariff fallback), Ozon Delivery OAuth, and SMTP socket/login. All errors redact secrets.
- **Deploy & lifecycle actions:** run `migrate` / `collectstatic`, copy canonical webhook URLs, register Telegram webhook (HTTPS only), download a masked `.env` template (no plaintext secrets), and trigger a safe service restart via `restart_service_callback`, `MARKETBASE_WSGI_RELOAD_FILE`, or allowlisted server-side `MARKETBASE_SERVICE_RESTART_CMD` (`shell=False`). Arbitrary shell commands from the browser are forbidden.
- **One-click root launcher (`setup_assistant.bat` / `setup_assistant.sh`):** from the repository root, double-click `setup_assistant.bat` on Windows (or run `./setup_assistant.sh` / `python run_setup_assistant.py`). It auto-detects `.venv`, automatically runs `migrate --noinput` (disable with `--no-migrate` / `--skip-migrate`; `--auto-migrate` stays accepted for compatibility), checks for an active superuser and offers interactive `createsuperuser` (never using hardcoded passwords), supports `--data-dir` (loads `local_settings.py` if present) and `MARKETBASE_LOCAL_DATA_DIR`, exits `0` gracefully if the target port is already running, and pauses on errors in `.bat` only in interactive terminals. Default port is `127.0.0.1:8092`, opening the Tools Hub (`--page wizard|hub|demo|service-setup|database-tools|admin`; `--check-only` is strictly non-destructive).

---

## 9. Unified Tools Hub, Seller Onboarding Wizard & Safe Demo Mode (`/admin/seller-wizard/`)

`install_db_admin()` now connects four cohesive, superuser-only, plain-Russian web tabs inspired by `wb-sales-helper` (with zero heavy desktop dependencies):

1. **Tab 1 — Onboarding Wizard (`/admin/seller-wizard/`):** 8-step visual chain (`Seller & tax regime -> Warehouse -> Categories -> Products -> Storefront -> Payment -> Delivery -> Orders & receipts`), step-by-step guided cards explaining where/how to enter data and where products appear, plus a live 7-item readiness checklist with progress bar.
2. **Tab 2 — Safe Interactive Demo Mode (`/admin/seller-wizard/?tab=demo`):** idempotent loader creating isolated `[ДЕМО-МАСТЕР]` sample records (dedicated valid-checksum INN `500100732322`, `is_default=False`) and a matching confirmation-gated cleanup button that deletes ONLY tagged demo records while protecting all user-created data (including real products referencing a demo category or real orders referencing a demo product).
3. **Tab 3 — Service Setup (`/admin/service-setup/`):** all 12 Phase 3 integration sections (including T-Bank and Yandex Delivery, Boxberry removed) with masked secrets and quick-jump section links.
4. **Tab 4 — Database & Migration (`/admin/database-tools/`):** backups, portable JSON snapshots, restore, and provider switching wizard.
