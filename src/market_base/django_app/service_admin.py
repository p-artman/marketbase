"""Superuser-only Django Admin Deploy & Service Setup Assistant at ``/admin/service-setup/``."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Optional

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect

from market_base.django_app.db_tools import resolve_backup_dir
from market_base.django_app.service_tools import (
    ALL_FIELDS_BY_KEY,
    CHECK_LABELS,
    SECTION_BY_KEY,
    SERVICE_SECTIONS,
    ServiceActionResult,
    ServiceCheckResult,
    ServiceToolsError,
    build_deploy_checklist,
    build_webhook_urls,
    export_masked_env_template,
    generate_fernet_key,
    is_fernet_available,
    mask_secret_value,
    read_effective_service_config,
    register_telegram_webhook,
    resolve_env_file_path,
    restart_service,
    run_all_service_checks,
    run_django_deploy_steps,
    run_service_check,
    save_encrypted_secrets_vault,
    save_service_config,
    validate_theme_config_updates,
)
from market_base.django_app.themes import (
    DEFAULT_THEME_SLUG,
    default_theme_registry,
    normalize_theme_slug,
)

SERVICE_SETUP_URL_NAME = 'market_base_service_setup'


def _extract_updates_for_keys(post: Any, keys: list[str]) -> tuple[dict[str, str], list[str]]:
    updates: dict[str, str] = {}
    clear_keys: list[str] = []
    for key in keys:
        spec = ALL_FIELDS_BY_KEY[key]
        if post.get(f'clear__{key}') == 'on':
            clear_keys.append(key)
            continue
        if spec.field_type == 'bool':
            updates[key] = 'true' if post.get(f'cfg__{key}') == 'on' else 'false'
        elif f'cfg__{key}' in post:
            updates[key] = str(post.get(f'cfg__{key}') or '').strip()
    return updates, clear_keys


def _build_sections_view_model(
    config: dict[str, str],
    check_results: dict[str, ServiceCheckResult],
) -> list[dict[str, Any]]:
    sections_vm: list[dict[str, Any]] = []
    for section in SERVICE_SECTIONS:
        fields_vm: list[dict[str, Any]] = []
        for spec in section.fields:
            raw = str(config.get(spec.key) or '')
            is_secret = spec.field_type == 'secret'
            is_set = bool(raw.strip())
            fields_vm.append(
                {
                    'spec': spec,
                    'is_secret': is_secret,
                    'is_set': is_set,
                    'display_value': '' if is_secret else raw,
                    'masked_hint': mask_secret_value(raw, key=spec.key) if is_secret and is_set else '',
                    'bool_checked': raw.strip().lower() in ('1', 'true', 'yes', 'on') if spec.field_type == 'bool' else False,
                }
            )
        sections_vm.append(
            {
                'spec': section,
                'fields': fields_vm,
                'check_result': check_results.get(section.check_key) if section.check_key else None,
            }
        )
    return sections_vm


def make_service_setup_view(
    admin_site: admin.AdminSite,
    *,
    env_file_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    restart_service_callback: Optional[Callable[[], Any]] = None,
    service_name: str = 'MarketBase',
    storefront_url: str = '',
) -> Callable[[HttpRequest], HttpResponse]:
    """Create the superuser-only `/admin/service-setup/` Django view."""

    @csrf_protect
    def service_setup_view(request: HttpRequest) -> HttpResponse:
        if not request.user.is_authenticated:
            login_url = reverse(f'{admin_site.name}:login')
            return redirect(f'{login_url}?next={request.get_full_path()}')
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied('Настройка и деплой сервиса доступны только суперпользователю.')

        resolved_env_path = resolve_env_file_path(os.getenv('MARKETBASE_ENV_FILE') or env_file_path)
        resolved_backup_dir = resolve_backup_dir(backup_dir)
        check_results: dict[str, ServiceCheckResult] = {}
        action_result: Optional[ServiceActionResult] = None
        config = read_effective_service_config(resolved_env_path)

        if request.method == 'POST':
            action = (request.POST.get('action') or '').strip()
            section_key = (request.POST.get('section_key') or '').strip()
            check_key = (request.POST.get('check_key') or '').strip()

            try:
                if action == 'download_masked_env':
                    content = export_masked_env_template(config)
                    resp = HttpResponse(content.encode('utf-8'), content_type='text/plain; charset=utf-8')
                    resp['Content-Disposition'] = 'attachment; filename=".env.service.masked"'
                    return resp

                elif action == 'save_storefront_theme':
                    raw_web = normalize_theme_slug(request.POST.get('cfg__STOREFRONT_THEME'))
                    raw_mini = normalize_theme_slug(request.POST.get('cfg__MINIAPP_THEME'))
                    theme_updates = {
                        'STOREFRONT_THEME': raw_web or DEFAULT_THEME_SLUG,
                        'MINIAPP_THEME': raw_mini,
                    }
                    validate_theme_config_updates(theme_updates)
                    save_service_config(
                        resolved_env_path,
                        theme_updates,
                        backup_dir=resolved_backup_dir,
                    )
                    config = read_effective_service_config(resolved_env_path)
                    web_obj = default_theme_registry.get(theme_updates['STOREFRONT_THEME'])
                    mini_label = (
                        default_theme_registry.get(theme_updates['MINIAPP_THEME']).name
                        if theme_updates['MINIAPP_THEME']
                        else 'как на сайте'
                    )
                    messages.success(
                        request,
                        f'Тема витрины сохранена: сайт — «{web_obj.name}», Mini App — {mini_label}.',
                    )

                elif action in ('save_section', 'save_and_check'):
                    sec = SECTION_BY_KEY.get(section_key)
                    if sec is None:
                        messages.error(request, 'Неизвестная секция настроек.')
                    else:
                        updates, clear_keys = _extract_updates_for_keys(
                            request.POST,
                            [f.key for f in sec.fields],
                        )
                        report = save_service_config(
                            resolved_env_path,
                            updates,
                            clear_keys=clear_keys,
                            backup_dir=resolved_backup_dir,
                        )
                        config = read_effective_service_config(resolved_env_path)
                        messages.success(
                            request,
                            f'Секция «{sec.title}» сохранена (обновлено полей: {len(report["updated_keys"])}, '
                            f'очищено: {len(report["cleared_keys"])}).',
                        )
                        if action == 'save_and_check' and sec.check_key:
                            res = run_service_check(sec.check_key, config)
                            check_results[sec.check_key] = res
                            if res.status == 'ok':
                                messages.success(request, f'{res.label}: {res.message}')
                            elif res.status in ('warning', 'skipped'):
                                messages.warning(request, f'{res.label}: {res.message}')
                            else:
                                messages.error(request, f'{res.label}: {res.message}')

                elif action == 'save_all':
                    updates, clear_keys = _extract_updates_for_keys(
                        request.POST,
                        list(ALL_FIELDS_BY_KEY.keys()),
                    )
                    report = save_service_config(
                        resolved_env_path,
                        updates,
                        clear_keys=clear_keys,
                        backup_dir=resolved_backup_dir,
                    )
                    config = read_effective_service_config(resolved_env_path)
                    messages.success(
                        request,
                        f'Все настройки сохранены в {resolved_env_path.name} '
                        f'(обновлено полей: {len(report["updated_keys"])}, очищено: {len(report["cleared_keys"])}).',
                    )

                elif action == 'check_single':
                    if check_key not in CHECK_LABELS:
                        messages.error(request, 'Неизвестная проверка сервиса.')
                    else:
                        res = run_service_check(check_key, config)
                        check_results[check_key] = res
                        if res.status == 'ok':
                            messages.success(request, f'{res.label}: {res.message}')
                        elif res.status in ('warning', 'skipped'):
                            messages.warning(request, f'{res.label}: {res.message}')
                        else:
                            messages.error(request, f'{res.label}: {res.message}')

                elif action == 'check_all':
                    check_results = run_all_service_checks(config)
                    errors_cnt = sum(1 for r in check_results.values() if r.status == 'error')
                    ok_cnt = sum(1 for r in check_results.values() if r.status == 'ok')
                    if errors_cnt:
                        messages.warning(
                            request,
                            f'Проверка завершена: успешно {ok_cnt}, ошибок {errors_cnt}.',
                        )
                    else:
                        messages.success(
                            request,
                            f'Проверка всех сервисов завершена: успешно {ok_cnt}, ошибок 0.',
                        )

                elif action == 'run_migrate':
                    action_result = run_django_deploy_steps(run_migrate=True, run_collectstatic=False)
                    if action_result.ok:
                        messages.success(request, action_result.message)
                    else:
                        messages.error(request, action_result.message)

                elif action == 'run_collectstatic':
                    action_result = run_django_deploy_steps(run_migrate=False, run_collectstatic=True)
                    if action_result.ok:
                        messages.success(request, action_result.message)
                    else:
                        messages.error(request, action_result.message)

                elif action == 'register_telegram_webhook':
                    res = register_telegram_webhook(config)
                    check_results['telegram'] = res
                    if res.ok:
                        messages.success(request, res.message)
                    else:
                        messages.error(request, res.message)

                elif action == 'generate_encryption_key':
                    new_key = generate_fernet_key()
                    save_service_config(
                        resolved_env_path,
                        {'SELLER_CREDENTIALS_ENCRYPTION_KEY': new_key},
                        backup_dir=resolved_backup_dir,
                    )
                    config = read_effective_service_config(resolved_env_path)
                    messages.success(
                        request,
                        'Новый ключ шифрования Fernet сгенерирован и сохранён в конфигурацию (значение скрыто).',
                    )

                elif action == 'save_encrypted_vault':
                    enc_key = str(config.get('SELLER_CREDENTIALS_ENCRYPTION_KEY') or '').strip()
                    if not enc_key:
                        messages.error(
                            request,
                            'Сначала задайте или сгенерируйте SELLER_CREDENTIALS_ENCRYPTION_KEY.',
                        )
                    else:
                        vault_path = resolved_backup_dir / 'service-secrets.vault.json'
                        save_encrypted_secrets_vault(vault_path, config, encryption_key=enc_key)
                        messages.success(
                            request,
                            f'Зашифрованный снимок секретов (Fernet) сохранён: {vault_path.name}',
                        )

                elif action == 'restart_service':
                    if request.POST.get('confirm_restart') != 'on':
                        messages.warning(
                            request,
                            'Подтвердите перезапуск сервиса, отметив флажок подтверждения.',
                        )
                    else:
                        action_result = restart_service(restart_callback=restart_service_callback)
                        if action_result.status == 'ok':
                            messages.success(request, action_result.message)
                        elif action_result.status == 'warning':
                            messages.warning(request, action_result.message)
                        else:
                            messages.error(request, action_result.message)

            except ServiceToolsError as exc:
                messages.error(request, str(exc))
            except Exception as exc:
                messages.error(request, f'Ошибка выполнения операции: {exc}')

        from market_base.django_app.seller_wizard_admin import build_tools_shell_context

        shell_ctx = build_tools_shell_context(
            admin_site.name,
            active_tab='service-setup',
            service_name=service_name,
            env_file_path=resolved_env_path,
            backup_dir=resolved_backup_dir,
            storefront_url=storefront_url,
        )
        checklist = build_deploy_checklist(config)
        checklist_ok = sum(1 for item in checklist if item['ok'])
        active_web_theme = normalize_theme_slug(config.get('STOREFRONT_THEME')) or DEFAULT_THEME_SLUG
        if not default_theme_registry.has(active_web_theme):
            active_web_theme = DEFAULT_THEME_SLUG
        active_miniapp_theme = normalize_theme_slug(config.get('MINIAPP_THEME'))
        if active_miniapp_theme and not default_theme_registry.has(active_miniapp_theme):
            active_miniapp_theme = ''
        storefront_theme_cards = default_theme_registry.build_preview_cards(
            storefront_url or '/marketplace/'
        )
        context = {
            **admin_site.each_context(request),
            **shell_ctx,
            'title': f'Настройка и деплой сервиса ({service_name})',
            'subtitle': 'Маскированные токены, проверка интеграций, миграции, webhooks и перезапуск',
            'service_name': service_name,
            'env_file_name': str(resolved_env_path),
            'env_file_exists': resolved_env_path.is_file(),
            'backup_dir_display': str(resolved_backup_dir),
            'fernet_available': is_fernet_available(),
            'encryption_key_configured': bool(str(config.get('SELLER_CREDENTIALS_ENCRYPTION_KEY') or '').strip()),
            'sections_vm': _build_sections_view_model(config, check_results),
            'storefront_theme_cards': storefront_theme_cards,
            'active_web_theme': active_web_theme,
            'active_miniapp_theme': active_miniapp_theme,
            'theme_choices': default_theme_registry.choices(),
            'miniapp_theme_choices': default_theme_registry.choices(include_inherit_option=True),
            'check_results': check_results,
            'database_check': check_results.get('database'),
            'webhook_urls': build_webhook_urls(
                config.get('WEBAPP_URL', ''),
                config.get('MAX_WEBAPP_URL', ''),
            ),
            'checklist': checklist,
            'checklist_ok': checklist_ok,
            'checklist_total': len(checklist),
            'action_result': action_result,
            'has_restart_callback': restart_service_callback is not None,
        }
        return render(request, 'admin/market_base/service_setup.html', context)

    return service_setup_view
