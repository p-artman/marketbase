"""Reusable database inspection, backup, portable snapshot, and migration tools.

Designed for Django projects built on ``market_base`` (SQLite, PostgreSQL,
MySQL/MariaDB). Passwords and raw secret URLs are never exposed in return
values, error messages, or logs.
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connections, transaction

DEFAULT_SNAPSHOT_EXCLUDES: tuple[str, ...] = (
    'contenttypes',
    'auth.permission',
    'sessions.session',
    'admin.logentry',
)

DEFAULT_MAX_SNAPSHOT_BYTES = 25 * 1024 * 1024  # 25 MiB

_PROVIDER_SCHEMES: dict[str, str] = {
    'sqlite': 'sqlite',
    'sqlite3': 'sqlite',
    'postgres': 'postgresql',
    'postgresql': 'postgresql',
    'pgsql': 'postgresql',
    'mysql': 'mysql',
    'mariadb': 'mysql',
}

_DJANGO_ENGINES: dict[str, str] = {
    'sqlite': 'django.db.backends.sqlite3',
    'postgresql': 'django.db.backends.postgresql',
    'mysql': 'django.db.backends.mysql',
}

_DEFAULT_PORTS: dict[str, int] = {
    'postgresql': 5432,
    'mysql': 3306,
}

_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


class DatabaseToolsError(Exception):
    """Base error for database management operations."""


class SnapshotValidationError(DatabaseToolsError):
    """Raised when an uploaded or provided snapshot fails validation."""


class DemoOverwriteProtectionError(DatabaseToolsError):
    """Raised when demo initialization would overwrite non-empty data without opt-in."""


@dataclass(frozen=True)
class DatabaseStatus:
    """Sanitized overview of the active Django database."""

    alias: str
    provider: str
    engine: str
    masked_target: str
    sqlite_path: Optional[str]
    sqlite_size_bytes: Optional[int]
    applied_migrations_count: int
    pending_migrations_count: int
    pending_migrations: list[str] = field(default_factory=list)
    model_counts: list[dict[str, Any]] = field(default_factory=list)
    total_rows: int = 0
    is_demo_mode: bool = False
    demo_reason: str = ''


@dataclass(frozen=True)
class ConnectionTestResult:
    """Outcome of checking driver availability and target DB connectivity."""

    ok: bool
    provider: str
    masked_url: str
    driver: str
    message: str
    server_version: str = ''


@dataclass(frozen=True)
class RestoreResult:
    """Outcome of restoring a portable JSON snapshot with safety backup."""

    restored_objects: int
    safety_backup_path: str
    models_touched: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ModelCountComparison:
    """Row count comparison between source and target databases for one model."""

    model_label: str
    source_count: int
    target_count: int

    @property
    def matches(self) -> bool:
        return self.source_count == self.target_count


@dataclass(frozen=True)
class MigrationReport:
    """Verification report produced by ``migrate_data_to_target_database``."""

    ok: bool
    source_provider: str
    target_provider: str
    target_masked_url: str
    safety_backup_path: str
    exported_objects: int
    comparisons: list[ModelCountComparison] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)
    message: str = ''


@dataclass(frozen=True)
class DemoDbStatus:
    """Summary of demo-mode markers and existing business rows."""

    is_demo_mode: bool
    demo_reason: str
    has_existing_data: bool
    counts: dict[str, int] = field(default_factory=dict)
    total_checked_rows: int = 0


@dataclass(frozen=True)
class DemoInitResult:
    """Result returned by ``init_isolated_demo_db``."""

    db_path: str
    created_or_migrated: bool
    seeded: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d-%H%M%S')


def _normalize_provider(raw: str) -> str:
    key = (raw or '').strip().lower()
    if key not in _PROVIDER_SCHEMES:
        raise DatabaseToolsError(
            f'Неподдерживаемый тип базы данных: {raw!r}. Допустимы sqlite, postgresql, mysql.'
        )
    return _PROVIDER_SCHEMES[key]


def _redact_text(text: str, secret: str) -> str:
    """Strip any literal occurrence of a secret from error diagnostics."""
    if not text:
        return ''
    out = str(text)
    if secret:
        out = out.replace(secret, '***')
        encoded = quote(secret, safe='')
        if encoded and encoded != secret:
            out = out.replace(encoded, '***')
    out = re.sub(r'(://[^:/@\s]+):([^@\s]+)@', r'\1:***@', out)
    return out


def build_database_url(
    provider: str,
    *,
    name: str = '',
    user: str = '',
    password: str = '',
    host: str = '',
    port: Optional[int | str] = None,
    sslmode: str = '',
    query_params: Optional[dict[str, str]] = None,
) -> str:
    """Build a normalized ``DATABASE_URL`` for SQLite, PostgreSQL, or MySQL."""
    norm = _normalize_provider(provider)
    if norm == 'sqlite':
        db_path = (name or '').strip()
        if not db_path:
            raise DatabaseToolsError('Для SQLite укажите путь к файлу базы данных.')
        if db_path == ':memory:':
            return 'sqlite:///:memory:'
        posix_path = db_path.replace('\\', '/')
        if not posix_path.startswith('/') and not re.match(r'^[A-Za-z]:/', posix_path):
            return f'sqlite:///{posix_path}'
        return f'sqlite:///{posix_path}'

    clean_host = (host or '').strip()
    clean_name = (name or '').strip().lstrip('/')
    clean_user = (user or '').strip()
    if not clean_host:
        raise DatabaseToolsError('Укажите хост сервера базы данных.')
    if not clean_name:
        raise DatabaseToolsError('Укажите имя базы данных.')

    port_int: Optional[int]
    if port is None or str(port).strip() == '':
        port_int = _DEFAULT_PORTS.get(norm)
    else:
        try:
            port_int = int(str(port).strip())
        except ValueError as exc:
            raise DatabaseToolsError('Порт базы данных должен быть числом.') from exc
        if not (1 <= port_int <= 65535):
            raise DatabaseToolsError('Порт базы данных должен быть в диапазоне 1..65535.')

    auth = ''
    if clean_user:
        auth = quote(clean_user, safe='')
        if password:
            auth += ':' + quote(password, safe='')
        auth += '@'

    netloc_host = f'[{clean_host}]' if ':' in clean_host and not clean_host.startswith('[') else clean_host
    netloc = f'{auth}{netloc_host}:{port_int}' if port_int else f'{auth}{netloc_host}'

    params: dict[str, str] = {}
    if query_params:
        params.update({k: str(v) for k, v in query_params.items() if v is not None and str(v) != ''})
    if sslmode:
        params['sslmode'] = sslmode.strip()

    query = urlencode(params)
    return urlunsplit((norm, netloc, f'/{clean_name}', query, ''))


def parse_and_mask_database_url(url: str) -> dict[str, Any]:
    """Parse a database URL and return structured fields with password strictly masked."""
    raw = (url or '').strip()
    if not raw:
        raise DatabaseToolsError('Пустая строка подключения к базе данных.')

    parsed = urlsplit(raw)
    provider = _normalize_provider(parsed.scheme)

    if provider == 'sqlite':
        path_part = unquote(parsed.path or '')
        if path_part.startswith('/') and re.match(r'^/[A-Za-z]:/', path_part):
            path_part = path_part[1:]
        if parsed.netloc and parsed.netloc != '':
            path_part = f'{parsed.netloc}{path_part}'
        if not path_part:
            path_part = ':memory:'
        return {
            'provider': 'sqlite',
            'engine': _DJANGO_ENGINES['sqlite'],
            'user': '',
            'host': '',
            'port': None,
            'name': path_part,
            'query': dict(parse_qsl(parsed.query)),
            'has_password': False,
            'masked_url': f'sqlite:///{path_part.replace(os.sep, "/")}',
            'env_template_url': f'sqlite:///{path_part.replace(os.sep, "/")}',
        }

    username = unquote(parsed.username or '')
    password = unquote(parsed.password or '')
    host = parsed.hostname or ''
    try:
        port = parsed.port
    except ValueError as exc:
        raise DatabaseToolsError('Некорректный порт в строке подключения.') from exc
    db_name = unquote((parsed.path or '').lstrip('/'))
    query = dict(parse_qsl(parsed.query))

    if not host or not db_name:
        raise DatabaseToolsError('В строке подключения должны быть указаны хост и имя базы данных.')

    host_disp = f'[{host}]' if ':' in host else host
    netloc_base = f'{host_disp}:{port}' if port else host_disp
    if username:
        if password:
            masked_netloc = f'{quote(username, safe="")}:****@{netloc_base}'
            env_netloc = f'{quote(username, safe="")}:<ПАРОЛЬ>@{netloc_base}'
        else:
            masked_netloc = f'{quote(username, safe="")}@{netloc_base}'
            env_netloc = masked_netloc
    else:
        masked_netloc = netloc_base
        env_netloc = netloc_base

    query_str = urlencode(query)
    masked_url = urlunsplit((provider, masked_netloc, f'/{db_name}', query_str, ''))
    env_template_url = urlunsplit((provider, env_netloc, f'/{db_name}', query_str, ''))

    return {
        'provider': provider,
        'engine': _DJANGO_ENGINES[provider],
        'user': username,
        'host': host,
        'port': port or _DEFAULT_PORTS.get(provider),
        'name': db_name,
        'query': query,
        'has_password': bool(password),
        'masked_url': masked_url,
        'env_template_url': env_template_url,
    }


def database_url_to_django_config(database_url: str, *, timeout_seconds: int = 5) -> dict[str, Any]:
    """Convert a database URL into a Django ``DATABASES`` dictionary without mutating global settings."""
    info = parse_and_mask_database_url(database_url)
    parsed = urlsplit(database_url.strip())
    provider = info['provider']

    if provider == 'sqlite':
        return {
            'ENGINE': _DJANGO_ENGINES['sqlite'],
            'NAME': info['name'],
            'ATOMIC_REQUESTS': False,
            'AUTOCOMMIT': True,
            'CONN_MAX_AGE': 0,
            'CONN_HEALTH_CHECKS': False,
            'OPTIONS': {'timeout': timeout_seconds},
            'TIME_ZONE': None,
        }

    password = unquote(parsed.password or '')
    options: dict[str, Any] = dict(info['query'])
    if provider == 'postgresql':
        options.setdefault('connect_timeout', int(timeout_seconds))
    elif provider == 'mysql':
        options.setdefault('connect_timeout', int(timeout_seconds))

    return {
        'ENGINE': _DJANGO_ENGINES[provider],
        'NAME': info['name'],
        'USER': info['user'],
        'PASSWORD': password,
        'HOST': info['host'],
        'PORT': str(info['port'] or _DEFAULT_PORTS[provider]),
        'ATOMIC_REQUESTS': False,
        'AUTOCOMMIT': True,
        'CONN_MAX_AGE': 0,
        'CONN_HEALTH_CHECKS': False,
        'OPTIONS': options,
        'TIME_ZONE': None,
    }


def test_database_connection(database_url: str, *, timeout_seconds: int = 5) -> ConnectionTestResult:
    """Check driver availability and attempt a real connection without leaking passwords."""
    parsed_raw = urlsplit((database_url or '').strip())
    raw_password = unquote(parsed_raw.password or '')
    try:
        info = parse_and_mask_database_url(database_url)
    except DatabaseToolsError as exc:
        return ConnectionTestResult(
            ok=False,
            provider='other',
            masked_url='',
            driver='',
            message=_redact_text(str(exc), raw_password),
        )

    provider = info['provider']
    masked = info['masked_url']

    if provider == 'sqlite':
        db_name = info['name']
        try:
            if db_name == ':memory:':
                conn = sqlite3.connect(':memory:', timeout=timeout_seconds)
            else:
                path = Path(db_name)
                if not path.parent.exists():
                    return ConnectionTestResult(
                        ok=False,
                        provider='sqlite',
                        masked_url=masked,
                        driver='sqlite3',
                        message=f'Каталог для файла SQLite не существует: {path.parent}',
                    )
                conn = sqlite3.connect(str(path), timeout=timeout_seconds)
            try:
                version = conn.execute('SELECT sqlite_version()').fetchone()[0]
                conn.execute('SELECT 1').fetchone()
            finally:
                conn.close()
            return ConnectionTestResult(
                ok=True,
                provider='sqlite',
                masked_url=masked,
                driver='sqlite3',
                message='Подключение к SQLite успешно проверено.',
                server_version=f'SQLite {version}',
            )
        except Exception as exc:
            return ConnectionTestResult(
                ok=False,
                provider='sqlite',
                masked_url=masked,
                driver='sqlite3',
                message=f'Ошибка подключения к SQLite: {_redact_text(str(exc), raw_password)}',
            )

    if provider == 'postgresql':
        driver_name = ''
        connect_fn = None
        try:
            import psycopg  # type: ignore[import-not-found]

            driver_name = 'psycopg'
            connect_fn = 'psycopg'
        except ImportError:
            try:
                import psycopg2  # type: ignore[import-not-found]

                driver_name = 'psycopg2'
                connect_fn = 'psycopg2'
            except ImportError:
                return ConnectionTestResult(
                    ok=False,
                    provider='postgresql',
                    masked_url=masked,
                    driver='',
                    message=(
                        'Драйвер PostgreSQL не установлен. Установите пакет '
                        'psycopg[binary] (рекомендуется для Django 6).'
                    ),
                )

        try:
            kwargs: dict[str, Any] = {
                'dbname': info['name'],
                'user': info['user'],
                'password': raw_password,
                'host': info['host'],
                'port': info['port'] or 5432,
                'connect_timeout': int(timeout_seconds),
            }
            if 'sslmode' in info['query']:
                kwargs['sslmode'] = info['query']['sslmode']
            if connect_fn == 'psycopg':
                conn = psycopg.connect(**kwargs)
            else:
                conn = psycopg2.connect(**kwargs)
            try:
                with conn.cursor() as cur:
                    cur.execute('SELECT version()')
                    version = str(cur.fetchone()[0]).split(',')[0]
            finally:
                conn.close()
            return ConnectionTestResult(
                ok=True,
                provider='postgresql',
                masked_url=masked,
                driver=driver_name,
                message='Подключение к PostgreSQL успешно проверено.',
                server_version=version,
            )
        except Exception as exc:
            return ConnectionTestResult(
                ok=False,
                provider='postgresql',
                masked_url=masked,
                driver=driver_name,
                message=f'Не удалось подключиться к PostgreSQL: {_redact_text(str(exc), raw_password)}',
            )

    if provider == 'mysql':
        driver_name = ''
        module = None
        try:
            import MySQLdb  # type: ignore[import-not-found]

            driver_name = 'mysqlclient'
            module = MySQLdb
        except ImportError:
            try:
                import pymysql  # type: ignore[import-not-found]

                driver_name = 'PyMySQL'
                module = pymysql
            except ImportError:
                return ConnectionTestResult(
                    ok=False,
                    provider='mysql',
                    masked_url=masked,
                    driver='',
                    message=(
                        'Драйвер MySQL/MariaDB не установлен. Установите mysqlclient или PyMySQL.'
                    ),
                )
        try:
            conn = module.connect(
                host=info['host'],
                port=int(info['port'] or 3306),
                user=info['user'],
                passwd=raw_password,
                db=info['name'],
                connect_timeout=int(timeout_seconds),
            ) if driver_name == 'mysqlclient' else module.connect(
                host=info['host'],
                port=int(info['port'] or 3306),
                user=info['user'],
                password=raw_password,
                database=info['name'],
                connect_timeout=int(timeout_seconds),
            )
            try:
                with conn.cursor() as cur:
                    cur.execute('SELECT VERSION()')
                    version = str(cur.fetchone()[0])
            finally:
                conn.close()
            return ConnectionTestResult(
                ok=True,
                provider='mysql',
                masked_url=masked,
                driver=driver_name,
                message='Подключение к MySQL/MariaDB успешно проверено.',
                server_version=version,
            )
        except Exception as exc:
            return ConnectionTestResult(
                ok=False,
                provider='mysql',
                masked_url=masked,
                driver=driver_name,
                message=f'Не удалось подключиться к MySQL/MariaDB: {_redact_text(str(exc), raw_password)}',
            )

    return ConnectionTestResult(
        ok=False,
        provider='other',
        masked_url=masked,
        driver='',
        message='Неизвестный тип базы данных.',
    )


def _vendor_to_provider(vendor: str) -> str:
    if vendor == 'sqlite':
        return 'sqlite'
    if vendor == 'postgresql':
        return 'postgresql'
    if vendor == 'mysql':
        return 'mysql'
    return 'other'


def _mask_connection_settings(conn_settings: dict[str, Any]) -> str:
    engine = str(conn_settings.get('ENGINE', ''))
    name = str(conn_settings.get('NAME', ''))
    if 'sqlite' in engine:
        return f'sqlite:///{name.replace(os.sep, "/")}'
    user = str(conn_settings.get('USER', '') or '')
    host = str(conn_settings.get('HOST', '') or 'localhost')
    port = str(conn_settings.get('PORT', '') or '')
    has_pw = bool(conn_settings.get('PASSWORD'))
    scheme = 'postgresql' if 'postgres' in engine else ('mysql' if 'mysql' in engine else 'db')
    auth = ''
    if user:
        auth = f'{quote(user, safe="")}:****@' if has_pw else f'{quote(user, safe="")}@'
    host_port = f'{host}:{port}' if port else host
    return f'{scheme}://{auth}{host_port}/{name}'


def _iter_registered_models(
    app_labels: Optional[Iterable[str]] = None,
    *,
    exclude: Iterable[str] = DEFAULT_SNAPSHOT_EXCLUDES,
) -> list[Any]:
    exclude_set = {item.lower() for item in exclude}
    filter_apps = {a.lower() for a in app_labels} if app_labels is not None else None
    models_out: list[Any] = []
    for model in apps.get_models():
        meta = model._meta
        if meta.proxy or not meta.managed:
            continue
        app_label = meta.app_label.lower()
        model_label = f'{app_label}.{meta.model_name.lower()}'
        if filter_apps is not None and app_label not in filter_apps:
            continue
        if app_label in exclude_set or model_label in exclude_set:
            continue
        models_out.append(model)
    return models_out


def get_demo_db_status(
    *,
    using: str = 'default',
    check_models: Optional[Iterable[str]] = None,
) -> DemoDbStatus:
    """Detect whether the active DB looks like a demo DB and count key business rows."""
    conn = connections[using]
    db_name = str(conn.settings_dict.get('NAME', ''))
    env_demo = os.getenv('MARKETBASE_DEMO_DB_PATH', '').strip()
    is_demo = False
    reasons: list[str] = []

    if env_demo:
        is_demo = True
        reasons.append('Задана переменная MARKETBASE_DEMO_DB_PATH')
    if getattr(settings, 'MARKETBASE_DEMO_MODE', False):
        is_demo = True
        reasons.append('Включён флаг MARKETBASE_DEMO_MODE')
    if 'demo' in Path(db_name).name.lower():
        is_demo = True
        reasons.append(f'Имя файла БД содержит «demo» ({Path(db_name).name})')

    counts: dict[str, int] = {}
    if check_models is not None:
        target_labels = list(check_models)
        for label in target_labels:
            try:
                model = apps.get_model(label)
                counts[label] = model.objects.using(using).count()
            except Exception:
                counts[label] = 0
    else:
        for model in _iter_registered_models():
            model_name = model._meta.model_name
            if model_name in {'product', 'order', 'seller', 'sellerprofile', 'category'}:
                label = f'{model._meta.app_label}.{model_name}'
                try:
                    counts[label] = model.objects.using(using).count()
                except Exception:
                    counts[label] = 0

    total = sum(counts.values())
    return DemoDbStatus(
        is_demo_mode=is_demo,
        demo_reason='; '.join(reasons) if reasons else 'Рабочий / основной контур БД',
        has_existing_data=total > 0,
        counts=counts,
        total_checked_rows=total,
    )


def inspect_database(
    *,
    using: str = 'default',
    app_labels: Optional[Iterable[str]] = None,
) -> DatabaseStatus:
    """Inspect active DB provider, size, migration state, row counts, and demo status."""
    from django.db.migrations.executor import MigrationExecutor

    conn = connections[using]
    engine = str(conn.settings_dict.get('ENGINE', ''))
    provider = _vendor_to_provider(conn.vendor)
    masked_target = _mask_connection_settings(conn.settings_dict)

    sqlite_path: Optional[str] = None
    sqlite_size_bytes: Optional[int] = None
    if provider == 'sqlite':
        raw_name = str(conn.settings_dict.get('NAME', ''))
        if raw_name and raw_name != ':memory:':
            sqlite_path = str(Path(raw_name))
            p = Path(raw_name)
            if p.exists():
                sqlite_size_bytes = p.stat().st_size

    applied_count = 0
    pending_list: list[str] = []
    try:
        executor = MigrationExecutor(conn)
        targets = executor.loader.graph.leaf_nodes()
        applied_count = len(executor.loader.applied_migrations)
        plan = executor.migration_plan(targets)
        pending_list = [f'{mig.app_label}.{mig.name}' for mig, backwards in plan if not backwards]
    except Exception:
        pass

    model_counts: list[dict[str, Any]] = []
    total_rows = 0
    for model in _iter_registered_models(app_labels=app_labels):
        meta = model._meta
        label = f'{meta.app_label}.{meta.model_name}'
        try:
            count = model.objects.using(using).count()
        except Exception:
            count = -1
        if count >= 0:
            total_rows += count
        model_counts.append(
            {
                'label': label,
                'app_label': meta.app_label,
                'verbose_name': str(meta.verbose_name_plural).capitalize(),
                'count': count,
            }
        )

    demo_status = get_demo_db_status(using=using)
    return DatabaseStatus(
        alias=using,
        provider=provider,
        engine=engine,
        masked_target=masked_target,
        sqlite_path=sqlite_path,
        sqlite_size_bytes=sqlite_size_bytes,
        applied_migrations_count=applied_count,
        pending_migrations_count=len(pending_list),
        pending_migrations=pending_list,
        model_counts=model_counts,
        total_rows=total_rows,
        is_demo_mode=demo_status.is_demo_mode,
        demo_reason=demo_status.demo_reason,
    )


def resolve_backup_dir(backup_dir: Optional[str | Path] = None) -> Path:
    """Resolve and create the server-side backup directory."""
    if backup_dir is not None and str(backup_dir).strip():
        target = Path(backup_dir)
    else:
        configured = getattr(settings, 'MARKETBASE_DB_BACKUP_DIR', None) or os.getenv(
            'MARKETBASE_DB_BACKUP_DIR', ''
        )
        if configured:
            target = Path(str(configured))
        else:
            base_dir = getattr(settings, 'BASE_DIR', Path.cwd())
            target = Path(base_dir) / 'db_backups'
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_safe_backup_path(backup_dir: str | Path, filename: str) -> Path:
    """Resolve ``filename`` strictly inside ``backup_dir``, rejecting path traversal."""
    root = Path(backup_dir).resolve()
    raw = (filename or '').strip()
    if not raw or '/' in raw or '\\' in raw or '..' in raw or Path(raw).is_absolute():
        raise DatabaseToolsError('Недопустимое имя файла резервной копии.')
    cleaned = _SAFE_FILENAME_RE.sub('_', raw)
    if cleaned != raw:
        raise DatabaseToolsError('Имя файла резервной копии содержит недопустимые символы.')
    candidate = (root / cleaned).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise DatabaseToolsError('Обнаружена попытка выхода за пределы каталога резервных копий.') from exc
    return candidate


def export_portable_snapshot(
    *,
    using: str = 'default',
    app_labels: Optional[Iterable[str]] = None,
    exclude: Iterable[str] = DEFAULT_SNAPSHOT_EXCLUDES,
    indent: int = 2,
) -> bytes:
    """Export a cross-provider JSON snapshot excluding ephemeral/system tables."""
    args = list(app_labels) if app_labels is not None else []
    buf = io.StringIO()
    call_command(
        'dumpdata',
        *args,
        database=using,
        exclude=list(exclude),
        natural_foreign=True,
        indent=indent,
        stdout=buf,
    )
    return buf.getvalue().encode('utf-8')


def save_portable_snapshot(
    backup_dir: Optional[str | Path] = None,
    *,
    filename: Optional[str] = None,
    using: str = 'default',
    app_labels: Optional[Iterable[str]] = None,
    exclude: Iterable[str] = DEFAULT_SNAPSHOT_EXCLUDES,
) -> Path:
    """Save a portable JSON snapshot inside ``backup_dir`` and return its path."""
    target_dir = resolve_backup_dir(backup_dir)
    name = filename or f'marketbase-snapshot-{_utc_stamp()}.json'
    dest = resolve_safe_backup_path(target_dir, name)
    data = export_portable_snapshot(using=using, app_labels=app_labels, exclude=exclude)
    dest.write_bytes(data)
    return dest


def create_sqlite_backup(dest_path: str | Path, *, using: str = 'default') -> Path:
    """Create a safe online binary backup of a SQLite database via ``sqlite3.Connection.backup``."""
    conn = connections[using]
    if conn.vendor != 'sqlite':
        raise DatabaseToolsError(
            'Бинарное горячее резервное копирование доступно только для SQLite.'
        )
    source_name = str(conn.settings_dict.get('NAME', ''))
    if not source_name:
        raise DatabaseToolsError('Не задан путь к файлу SQLite.')

    dest = Path(dest_path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Flush Django connection state before taking backup
    conn.ensure_connection()
    if source_name == ':memory:':
        src_conn = conn.connection
        dst_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
        return dest

    src_conn = sqlite3.connect(source_name)
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return dest


def validate_snapshot_payload(
    raw_bytes_or_obj: bytes | str | list[Any],
    *,
    max_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
    allowed_models: Optional[Iterable[str]] = None,
    excluded_models: Iterable[str] = DEFAULT_SNAPSHOT_EXCLUDES,
) -> list[dict[str, Any]]:
    """Strictly validate snapshot byte size, JSON format, schema, and model allowlist."""
    if isinstance(raw_bytes_or_obj, (bytes, bytearray)):
        if len(raw_bytes_or_obj) > max_bytes:
            raise SnapshotValidationError(
                f'Размер файла снимка превышает лимит {max_bytes // (1024 * 1024)} МБ.'
            )
        if not raw_bytes_or_obj.strip():
            raise SnapshotValidationError('Файл снимка пуст.')
        try:
            text = raw_bytes_or_obj.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise SnapshotValidationError('Файл снимка должен быть в кодировке UTF-8.') from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SnapshotValidationError(f'Некорректный JSON-файл снимка: {exc.msg}.') from exc
    elif isinstance(raw_bytes_or_obj, str):
        raw_len = len(raw_bytes_or_obj.encode('utf-8'))
        if raw_len > max_bytes:
            raise SnapshotValidationError(
                f'Размер снимка превышает лимит {max_bytes // (1024 * 1024)} МБ.'
            )
        try:
            data = json.loads(raw_bytes_or_obj)
        except json.JSONDecodeError as exc:
            raise SnapshotValidationError(f'Некорректный JSON-файл снимка: {exc.msg}.') from exc
    else:
        data = raw_bytes_or_obj
        encoded_len = len(json.dumps(data, ensure_ascii=False).encode('utf-8'))
        if encoded_len > max_bytes:
            raise SnapshotValidationError(
                f'Размер снимка превышает лимит {max_bytes // (1024 * 1024)} МБ.'
            )

    if not isinstance(data, list):
        raise SnapshotValidationError('Снимок должен содержать JSON-массив записей.')

    registered = {
        f'{m._meta.app_label.lower()}.{m._meta.model_name.lower()}'
        for m in apps.get_models()
        if not m._meta.proxy and m._meta.managed
    }
    excluded_set = {item.lower() for item in excluded_models}
    allowed_set = (
        {item.lower() for item in allowed_models}
        if allowed_models is not None
        else registered
    )

    validated: list[dict[str, Any]] = []
    for idx, entry in enumerate(data):
        if not isinstance(entry, dict):
            raise SnapshotValidationError(f'Запись #{idx + 1} в снимке должна быть объектом.')
        model_label = entry.get('model')
        fields = entry.get('fields')
        if not isinstance(model_label, str) or '.' not in model_label:
            raise SnapshotValidationError(f'Запись #{idx + 1}: некорректное поле "model".')
        if not isinstance(fields, dict):
            raise SnapshotValidationError(f'Запись #{idx + 1}: поле "fields" должно быть словарём.')

        norm_label = model_label.strip().lower()
        app_label = norm_label.split('.', 1)[0]
        if app_label in excluded_set or norm_label in excluded_set:
            raise SnapshotValidationError(
                f'Запись #{idx + 1}: системная модель «{norm_label}» запрещена в переносимом снимке.'
            )
        if norm_label not in allowed_set or norm_label not in registered:
            raise SnapshotValidationError(
                f'Запись #{idx + 1}: модель «{norm_label}» не зарегистрирована или не разрешена.'
            )
        validated.append(entry)

    return validated


def _create_safety_backup(backup_dir: Optional[str | Path], *, using: str) -> Path:
    target_dir = resolve_backup_dir(backup_dir)
    stamp = _utc_stamp()
    conn = connections[using]
    if conn.vendor == 'sqlite':
        backup_path = resolve_safe_backup_path(target_dir, f'pre-restore-{stamp}-{uuid.uuid4().hex[:6]}.sqlite3')
        return create_sqlite_backup(backup_path, using=using)
    backup_path = resolve_safe_backup_path(target_dir, f'pre-restore-{stamp}-{uuid.uuid4().hex[:6]}.json')
    return save_portable_snapshot(target_dir, filename=backup_path.name, using=using)


def _reset_sequences(using: str) -> None:
    conn = connections[using]
    if conn.vendor not in ('postgresql', 'mysql'):
        return
    try:
        sql_list = conn.ops.sequence_reset_sql(None, _iter_registered_models())
    except Exception:
        sql_list = []
    if sql_list:
        with conn.cursor() as cursor:
            for sql in sql_list:
                cursor.execute(sql)


def restore_portable_snapshot(
    raw_bytes_or_obj: bytes | str | list[Any],
    *,
    using: str = 'default',
    backup_dir: Optional[str | Path] = None,
    max_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
    allowed_models: Optional[Iterable[str]] = None,
    create_safety_backup: bool = True,
) -> RestoreResult:
    """Validate and atomically restore a portable JSON snapshot after taking a safety backup."""
    validated = validate_snapshot_payload(
        raw_bytes_or_obj,
        max_bytes=max_bytes,
        allowed_models=allowed_models,
    )

    safety_path_str = ''
    if create_safety_backup:
        safety_path_str = str(_create_safety_backup(backup_dir, using=using))

    models_touched = sorted({str(item['model']).lower() for item in validated})
    if not validated:
        return RestoreResult(
            restored_objects=0,
            safety_backup_path=safety_path_str,
            models_touched=[],
        )

    tmp_fd, tmp_name = tempfile.mkstemp(prefix='mb_restore_', suffix='.json')
    try:
        with os.fdopen(tmp_fd, 'w', encoding='utf-8') as fh:
            json.dump(validated, fh, ensure_ascii=False)
        with transaction.atomic(using=using):
            call_command('loaddata', tmp_name, database=using, verbosity=0)
        _reset_sequences(using)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass

    return RestoreResult(
        restored_objects=len(validated),
        safety_backup_path=safety_path_str,
        models_touched=models_touched,
    )


def _register_temp_db_alias(database_url: str, *, timeout_seconds: int = 5) -> tuple[str, dict[str, Any]]:
    alias = f'_mb_temp_{uuid.uuid4().hex[:10]}'
    db_cfg = database_url_to_django_config(database_url, timeout_seconds=timeout_seconds)
    connections.databases[alias] = db_cfg
    return alias, db_cfg


def _cleanup_temp_db_alias(alias: str) -> None:
    try:
        conn = connections[alias]
        conn.close()
    except Exception:
        pass
    connections.databases.pop(alias, None)
    try:
        if hasattr(connections._connections, alias):
            delattr(connections._connections, alias)
    except Exception:
        pass


def migrate_data_to_target_database(
    target_url: str,
    *,
    source_using: str = 'default',
    backup_dir: Optional[str | Path] = None,
    app_labels: Optional[Iterable[str]] = None,
    exclude: Iterable[str] = DEFAULT_SNAPSHOT_EXCLUDES,
    timeout_seconds: int = 5,
) -> MigrationReport:
    """Copy data from ``source_using`` to ``target_url`` and verify per-model row counts."""
    info = parse_and_mask_database_url(target_url)
    target_masked = info['masked_url']
    parsed_raw = urlsplit(target_url.strip())
    raw_password = unquote(parsed_raw.password or '')

    source_conn = connections[source_using]
    source_provider = _vendor_to_provider(source_conn.vendor)

    # Guard against migrating a SQLite file onto itself
    if source_provider == 'sqlite' and info['provider'] == 'sqlite':
        src_name = str(source_conn.settings_dict.get('NAME', ''))
        if src_name != ':memory:' and info['name'] != ':memory:':
            if Path(src_name).resolve() == Path(info['name']).resolve():
                raise DatabaseToolsError('Целевая база SQLite совпадает с текущей базой.')

    conn_check = test_database_connection(target_url, timeout_seconds=timeout_seconds)
    if not conn_check.ok:
        raise DatabaseToolsError(conn_check.message)

    safety_backup = _create_safety_backup(backup_dir, using=source_using)
    snapshot_bytes = export_portable_snapshot(
        using=source_using,
        app_labels=app_labels,
        exclude=exclude,
    )
    snapshot_records = json.loads(snapshot_bytes.decode('utf-8'))

    alias, _ = _register_temp_db_alias(target_url, timeout_seconds=timeout_seconds)
    comparisons: list[ModelCountComparison] = []
    mismatches: list[str] = []
    try:
        call_command('migrate', database=alias, interactive=False, verbosity=0)

        tmp_fd, tmp_name = tempfile.mkstemp(prefix='mb_migrate_', suffix='.json')
        try:
            with os.fdopen(tmp_fd, 'w', encoding='utf-8') as fh:
                fh.write(snapshot_bytes.decode('utf-8'))
            with transaction.atomic(using=alias):
                call_command('loaddata', tmp_name, database=alias, verbosity=0)
            _reset_sequences(alias)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

        for model in _iter_registered_models(app_labels=app_labels, exclude=exclude):
            label = f'{model._meta.app_label}.{model._meta.model_name}'
            src_count = model.objects.using(source_using).count()
            dst_count = model.objects.using(alias).count()
            cmp_item = ModelCountComparison(
                model_label=label,
                source_count=src_count,
                target_count=dst_count,
            )
            comparisons.append(cmp_item)
            if not cmp_item.matches:
                mismatches.append(f'{label}: источник={src_count}, цель={dst_count}')
    except Exception as exc:
        raise DatabaseToolsError(
            f'Ошибка переноса данных в целевую БД: {_redact_text(str(exc), raw_password)}'
        ) from exc
    finally:
        _cleanup_temp_db_alias(alias)

    ok = len(mismatches) == 0
    message = (
        f'Перенос завершён успешно: перенесено {len(snapshot_records)} записей, все счётчики таблиц совпали.'
        if ok
        else f'Перенос выполнен с расхождениями в таблицах: {", ".join(mismatches)}'
    )
    return MigrationReport(
        ok=ok,
        source_provider=source_provider,
        target_provider=info['provider'],
        target_masked_url=target_masked,
        safety_backup_path=str(safety_backup),
        exported_objects=len(snapshot_records),
        comparisons=comparisons,
        mismatches=mismatches,
        message=message,
    )


def init_isolated_demo_db(
    db_path: str | Path,
    *,
    confirm_overwrite: bool = False,
    seed_callback: Optional[Callable[[str], Any]] = None,
    check_models: Optional[Iterable[str]] = None,
) -> DemoInitResult:
    """Create/migrate an isolated SQLite demo DB with an overwrite protection guard."""
    target = Path(db_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target_url = build_database_url('sqlite', name=str(target))

    alias, _ = _register_temp_db_alias(target_url)
    try:
        call_command('migrate', database=alias, interactive=False, verbosity=0)

        existing = 0
        counts: dict[str, int] = {}
        labels_to_check = list(check_models) if check_models is not None else []
        if labels_to_check:
            for label in labels_to_check:
                model = apps.get_model(label)
                cnt = model.objects.using(alias).count()
                counts[label] = cnt
                existing += cnt
        else:
            for model in _iter_registered_models():
                if model._meta.model_name in {'product', 'order', 'seller', 'sellerprofile'}:
                    label = f'{model._meta.app_label}.{model._meta.model_name}'
                    cnt = model.objects.using(alias).count()
                    counts[label] = cnt
                    existing += cnt

        if existing > 0 and not confirm_overwrite:
            raise DemoOverwriteProtectionError(
                'Целевая база данных уже содержит записи '
                f'({existing} шт.). Для перезаписи явно передайте confirm_overwrite=True.'
            )

        details: dict[str, Any] = {'previous_counts': copy.deepcopy(counts)}
        seeded = False
        if seed_callback is not None:
            result = seed_callback(alias)
            seeded = True
            if isinstance(result, dict):
                details.update(result)

        return DemoInitResult(
            db_path=str(target),
            created_or_migrated=True,
            seeded=seeded,
            message='Изолированная демо-база успешно подготовлена.',
            details=details,
        )
    finally:
        _cleanup_temp_db_alias(alias)
