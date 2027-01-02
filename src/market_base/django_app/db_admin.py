"""Superuser-only Django Admin Database Management UI at ``/admin/database-tools/``."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.views.decorators.csrf import csrf_protect

from market_base.django_app.db_tools import (
    DEFAULT_MAX_SNAPSHOT_BYTES,
    DatabaseToolsError,
    SnapshotValidationError,
    build_database_url,
    create_sqlite_backup,
    export_portable_snapshot,
    get_demo_db_status,
    inspect_database,
    migrate_data_to_target_database,
    parse_and_mask_database_url,
    resolve_backup_dir,
    restore_portable_snapshot,
    save_portable_snapshot,
    test_database_connection,
)

from market_base.django_app.seller_wizard_admin import (
    SELLER_WIZARD_URL_NAME,
    build_tools_shell_context,
    make_seller_wizard_view,
)
from market_base.django_app.service_admin import (
    SERVICE_SETUP_URL_NAME,
    make_service_setup_view,
)

DB_MANAGER_URL_NAME = 'market_base_db_manager'


def _format_bytes(num_bytes: Optional[int]) -> str:
    if num_bytes is None:
        return '—'
    if num_bytes < 1024:
        return f'{num_bytes} Б'
    if num_bytes < 1024 * 1024:
        return f'{num_bytes / 1024:.1f} КБ'
    return f'{num_bytes / (1024 * 1024):.2f} МБ'


def _build_env_snippet(provider: str, env_template_url: str, backup_dir: Path) -> str:
    return (
        f'# Тип базы данных: {provider.upper()}\n'
        '# Вставьте реальный пароль на сервере вручную (не передавайте его через чат).\n'
        f'DATABASE_URL={env_template_url}\n'
        f'MARKETBASE_DB_BACKUP_DIR={backup_dir.as_posix()}\n'
    )


def _extract_wizard_params(post: Any) -> dict[str, Any]:
    provider = (post.get('provider') or 'postgresql').strip().lower()
    host = (post.get('host') or '').strip()
    port = (post.get('port') or '').strip()
    name = (post.get('db_name') or '').strip()
    user = (post.get('db_user') or '').strip()
    password = post.get('db_password') or ''
    sslmode = (post.get('sslmode') or '').strip()
    return {
        'provider': provider,
        'host': host,
        'port': port,
        'db_name': name,
        'db_user': user,
        'db_password': password,
        'sslmode': sslmode,
    }


def _safe_wizard_state(params: dict[str, Any]) -> dict[str, Any]:
    """Copy wizard form fields while discarding plaintext password."""
    return {
        'provider': params['provider'],
        'host': params['host'],
        'port': params['port'],
        'db_name': params['db_name'],
        'db_user': params['db_user'],
        'sslmode': params['sslmode'],
    }


def _make_db_manager_view(
    admin_site: admin.AdminSite,
    *,
    app_labels: Optional[Iterable[str]] = None,
    seed_demo_callback: Optional[Callable[..., Any]] = None,
    purge_test_data_callback: Optional[Callable[..., Any]] = None,
    check_demo_models: Optional[Iterable[str]] = None,
    backup_dir: Optional[str | Path] = None,
    max_snapshot_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
    env_file_path: Optional[str | Path] = None,
    service_name: str = 'MarketBase',
    storefront_url: str = '',
) -> Callable[[HttpRequest], HttpResponse]:
    @csrf_protect
    def db_manager_view(request: HttpRequest) -> HttpResponse:
        if not request.user.is_authenticated:
            login_url = reverse(f'{admin_site.name}:login')
            return redirect(f'{login_url}?next={request.get_full_path()}')
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied('Управление базой данных доступно только суперпользователю.')

        resolved_backup_dir = resolve_backup_dir(backup_dir)
        wizard_state: dict[str, Any] = {
            'provider': 'postgresql',
            'host': '127.0.0.1',
            'port': '5432',
            'db_name': 'marketbase',
            'db_user': 'marketbase_user',
            'sslmode': 'prefer',
        }
        connection_result = None
        migration_report = None
        env_snippet = ''

        if request.method == 'POST':
            action = (request.POST.get('action') or '').strip()

            if action == 'download_json':
                try:
                    data = export_portable_snapshot(app_labels=app_labels)
                    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d-%H%M%S')
                    resp = HttpResponse(data, content_type='application/json; charset=utf-8')
                    resp['Content-Disposition'] = f'attachment; filename="marketbase-snapshot-{stamp}.json"'
                    return resp
                except Exception as exc:
                    messages.error(request, f'Не удалось выгрузить снимок: {exc}')

            elif action == 'save_server_backup':
                try:
                    saved = save_portable_snapshot(resolved_backup_dir, app_labels=app_labels)
                    messages.success(
                        request,
                        f'Переносимый JSON-снимок сохранён на сервере: {saved.name}',
                    )
                except Exception as exc:
                    messages.error(request, f'Не удалось сохранить резервную копию: {exc}')

            elif action == 'download_sqlite':
                tmp_fd, tmp_name = tempfile.mkstemp(prefix='mb_sqlite_', suffix='.sqlite3')
                os.close(tmp_fd)
                try:
                    create_sqlite_backup(tmp_name)
                    payload = Path(tmp_name).read_bytes()
                    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d-%H%M%S')
                    resp = HttpResponse(payload, content_type='application/x-sqlite3')
                    resp['Content-Disposition'] = f'attachment; filename="marketbase-backup-{stamp}.sqlite3"'
                    return resp
                except DatabaseToolsError as exc:
                    messages.error(request, str(exc))
                except Exception as exc:
                    messages.error(request, f'Не удалось создать копию SQLite: {exc}')
                finally:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass

            elif action == 'restore_json':
                uploaded = request.FILES.get('snapshot_file')
                if not uploaded:
                    messages.error(request, 'Выберите JSON-файл снимка для восстановления.')
                elif uploaded.size and uploaded.size > max_snapshot_bytes:
                    messages.error(
                        request,
                        f'Файл слишком большой. Максимальный размер: {max_snapshot_bytes // (1024 * 1024)} МБ.',
                    )
                else:
                    try:
                        raw = uploaded.read(max_snapshot_bytes + 1)
                        result = restore_portable_snapshot(
                            raw,
                            backup_dir=resolved_backup_dir,
                            max_bytes=max_snapshot_bytes,
                        )
                        backup_name = Path(result.safety_backup_path).name if result.safety_backup_path else '—'
                        messages.success(
                            request,
                            f'Восстановлено записей: {result.restored_objects}. '
                            f'Предварительная страховочная копия: {backup_name}.',
                        )
                    except SnapshotValidationError as exc:
                        messages.error(request, f'Снимок отклонён при проверке: {exc}')
                    except DatabaseToolsError as exc:
                        messages.error(request, str(exc))
                    except Exception as exc:
                        messages.error(request, f'Ошибка восстановления из снимка: {exc}')

            elif action == 'seed_demo':
                if seed_demo_callback is None:
                    messages.error(request, 'Функция загрузки демо-данных не подключена в этом проекте.')
                else:
                    demo_status = get_demo_db_status(check_models=check_demo_models)
                    confirm_overwrite = request.POST.get('confirm_overwrite') == 'on'
                    if demo_status.has_existing_data and not confirm_overwrite:
                        messages.warning(
                            request,
                            'В базе уже есть данные. Поставьте галочку подтверждения перезаписи/дополнения демо-данными.',
                        )
                    else:
                        try:
                            seed_demo_callback(confirm_overwrite=confirm_overwrite)
                            messages.success(request, 'Демонстрационные данные успешно загружены.')
                        except Exception as exc:
                            messages.error(request, f'Ошибка загрузки демо-данных: {exc}')

            elif action == 'purge_test_data':
                if purge_test_data_callback is None:
                    messages.error(request, 'Функция очистки тестовых заказов не подключена в этом проекте.')
                elif request.POST.get('confirm_purge') != 'on':
                    messages.warning(
                        request,
                        'Подтвердите очистку тестовых заказов, отметив соответствующий флажок.',
                    )
                else:
                    try:
                        purge_test_data_callback()
                        messages.success(
                            request,
                            'Тестовые заказы, оплаты, записи НПД, корзины и сессии успешно очищены. Товары и настройки сохранены.',
                        )
                    except Exception as exc:
                        messages.error(request, f'Ошибка очистки тестовых данных: {exc}')

            elif action in ('wizard_test', 'wizard_migrate', 'download_env_snippet'):
                params = _extract_wizard_params(request.POST)
                wizard_state = _safe_wizard_state(params)
                try:
                    target_url = build_database_url(
                        params['provider'],
                        name=params['db_name'],
                        user=params['db_user'],
                        password=params['db_password'],
                        host=params['host'],
                        port=params['port'] or None,
                        sslmode=params['sslmode'],
                    )
                    parsed_info = parse_and_mask_database_url(target_url)
                    env_snippet = _build_env_snippet(
                        parsed_info['provider'],
                        parsed_info['env_template_url'],
                        resolved_backup_dir,
                    )

                    if action == 'download_env_snippet':
                        resp = HttpResponse(env_snippet.encode('utf-8'), content_type='text/plain; charset=utf-8')
                        resp['Content-Disposition'] = 'attachment; filename=".env.database.example"'
                        return resp

                    connection_result = test_database_connection(target_url, timeout_seconds=5)
                    if action == 'wizard_test':
                        if connection_result.ok:
                            messages.success(request, connection_result.message)
                        else:
                            messages.error(request, connection_result.message)
                    elif action == 'wizard_migrate':
                        if request.POST.get('confirm_migrate') != 'on':
                            messages.warning(
                                request,
                                'Подтвердите запуск переноса данных в новую базу данных.',
                            )
                        elif not connection_result.ok:
                            messages.error(
                                request,
                                f'Перенос остановлен: {connection_result.message}',
                            )
                        else:
                            migration_report = migrate_data_to_target_database(
                                target_url,
                                backup_dir=resolved_backup_dir,
                                app_labels=app_labels,
                            )
                            if migration_report.ok:
                                messages.success(request, migration_report.message)
                            else:
                                messages.warning(request, migration_report.message)
                except DatabaseToolsError as exc:
                    messages.error(request, str(exc))

        db_status = inspect_database(app_labels=app_labels)
        demo_status = get_demo_db_status(check_models=check_demo_models)

        recent_backups: list[dict[str, Any]] = []
        try:
            files = sorted(
                (p for p in resolved_backup_dir.iterdir() if p.is_file() and p.suffix in {'.json', '.sqlite3'}),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:10]
            for f in files:
                recent_backups.append(
                    {
                        'name': f.name,
                        'size': _format_bytes(f.stat().st_size),
                        'modified': datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).strftime(
                            '%Y-%m-%d %H:%M UTC'
                        ),
                    }
                )
        except Exception:
            pass

        shell_ctx = build_tools_shell_context(
            admin_site.name,
            active_tab='database-tools',
            service_name=service_name,
            env_file_path=env_file_path,
            backup_dir=resolved_backup_dir,
            storefront_url=storefront_url,
        )
        context = {
            **admin_site.each_context(request),
            **shell_ctx,
            'title': 'Управление базой данных',
            'subtitle': 'Обзор, резервное копирование, восстановление, демо-данные и перенос БД',
            'db_status': db_status,
            'sqlite_size_human': _format_bytes(db_status.sqlite_size_bytes),
            'demo_status': demo_status,
            'backup_dir_display': str(resolved_backup_dir),
            'recent_backups': recent_backups,
            'has_seed_callback': seed_demo_callback is not None,
            'has_purge_callback': purge_test_data_callback is not None,
            'wizard_state': wizard_state,
            'connection_result': connection_result,
            'migration_report': migration_report,
            'env_snippet': env_snippet,
            'max_snapshot_mb': max_snapshot_bytes // (1024 * 1024),
        }
        return render(request, 'admin/market_base/db_manager.html', context)

    return db_manager_view


def install_db_admin(
    admin_site: admin.AdminSite = admin.site,
    *,
    app_labels: Optional[Iterable[str]] = None,
    seed_demo_callback: Optional[Callable[..., Any]] = None,
    purge_test_data_callback: Optional[Callable[..., Any]] = None,
    check_demo_models: Optional[Iterable[str]] = None,
    backup_dir: Optional[str | Path] = None,
    max_snapshot_bytes: int = DEFAULT_MAX_SNAPSHOT_BYTES,
    env_file_path: Optional[str | Path] = None,
    restart_service_callback: Optional[Callable[[], Any]] = None,
    service_name: str = 'MarketBase',
    storefront_url: str = '',
) -> admin.AdminSite:
    """Attach Tools Hub views (``seller-wizard/``, ``database-tools/``, ``service-setup/``) to ``admin_site``."""
    base_get_urls = getattr(admin_site, '_market_base_orig_get_urls', admin_site.get_urls)
    admin_site._market_base_orig_get_urls = base_get_urls  # type: ignore[attr-defined]
    admin_site.index_template = 'admin/market_base/index.html'

    wizard_view = make_seller_wizard_view(
        admin_site,
        env_file_path=env_file_path,
        backup_dir=backup_dir,
        service_name=service_name,
        storefront_url=storefront_url,
    )
    manager_view = _make_db_manager_view(
        admin_site,
        app_labels=app_labels,
        seed_demo_callback=seed_demo_callback,
        purge_test_data_callback=purge_test_data_callback,
        check_demo_models=check_demo_models,
        backup_dir=backup_dir,
        max_snapshot_bytes=max_snapshot_bytes,
        env_file_path=env_file_path,
        service_name=service_name,
        storefront_url=storefront_url,
    )
    service_view = make_service_setup_view(
        admin_site,
        env_file_path=env_file_path,
        backup_dir=backup_dir,
        restart_service_callback=restart_service_callback,
        service_name=service_name,
        storefront_url=storefront_url,
    )

    def get_urls():
        custom = [
            path(
                'seller-wizard/',
                admin_site.admin_view(wizard_view),
                name=SELLER_WIZARD_URL_NAME,
            ),
            path(
                'database-tools/',
                admin_site.admin_view(manager_view),
                name=DB_MANAGER_URL_NAME,
            ),
            path(
                'service-setup/',
                admin_site.admin_view(service_view),
                name=SERVICE_SETUP_URL_NAME,
            ),
        ]
        return custom + base_get_urls()

    admin_site.get_urls = get_urls  # type: ignore[method-assign]
    return admin_site
