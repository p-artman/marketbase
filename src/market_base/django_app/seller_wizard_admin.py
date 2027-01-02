"""Superuser-only Django Admin Seller Onboarding Wizard & Safe Demo Mode view."""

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
from market_base.django_app.seller_wizard import (
    build_admin_links,
    build_architecture_chain,
    build_demo_walkthrough_steps,
    build_onboarding_cards,
    evaluate_store_readiness,
    inspect_safe_demo_records,
    remove_safe_demo_records,
    seed_safe_demo_records,
)
from market_base.django_app.service_tools import (
    read_effective_service_config,
    resolve_env_file_path,
)
from market_base.django_app.themes import (
    DEFAULT_THEME_SLUG,
    default_theme_registry,
    normalize_theme_slug,
)

SELLER_WIZARD_URL_NAME = 'market_base_seller_wizard'


def build_tools_shell_context(
    admin_site_name: str,
    *,
    active_tab: str,
    service_name: str = 'MarketBase',
    env_file_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    storefront_url: str = '',
) -> dict[str, Any]:
    """Build shared header, tab navigation, and live readiness context for all Tools Hub views."""
    resolved_env = resolve_env_file_path(os.getenv('MARKETBASE_ENV_FILE') or env_file_path)
    resolved_backup = resolve_backup_dir(backup_dir)
    admin_links = build_admin_links(admin_site_name, storefront_url=storefront_url)
    readiness = evaluate_store_readiness(
        env_file_path=resolved_env,
        backup_dir=resolved_backup,
        admin_site_name=admin_site_name,
        storefront_url=storefront_url,
    )
    demo_inventory = inspect_safe_demo_records(admin_site_name=admin_site_name)
    return {
        'active_tools_tab': active_tab,
        'tools_service_name': service_name,
        'tools_admin_links': admin_links,
        'tools_readiness': readiness,
        'tools_demo_inventory': demo_inventory,
        'tools_storefront_url': (storefront_url or '').strip(),
    }


def make_seller_wizard_view(
    admin_site: admin.AdminSite,
    *,
    env_file_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    service_name: str = 'MarketBase',
    storefront_url: str = '',
) -> Callable[[HttpRequest], HttpResponse]:
    """Create the superuser-only `/admin/seller-wizard/` view (Tabs 1 & 2 of the Tools Hub)."""

    @csrf_protect
    def seller_wizard_view(request: HttpRequest) -> HttpResponse:
        if not request.user.is_authenticated:
            login_url = reverse(f'{admin_site.name}:login')
            return redirect(f'{login_url}?next={request.get_full_path()}')
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied(
                'Мастер нового продавца и демо-режим доступны только суперпользователю.'
            )

        raw_tab = (request.POST.get('active_tab') or request.GET.get('tab') or 'wizard').strip().lower()
        active_tab = 'demo' if raw_tab == 'demo' else 'wizard'
        demo_action_result = None

        if request.method == 'POST':
            action = (request.POST.get('action') or '').strip()
            if action == 'load_demo':
                active_tab = 'demo'
                try:
                    demo_action_result = seed_safe_demo_records()
                    if demo_action_result.ok:
                        messages.success(request, demo_action_result.message)
                    else:
                        messages.error(request, demo_action_result.message)
                except Exception as exc:
                    messages.error(request, f'Не удалось загрузить учебные демо-примеры: {exc}')
            elif action == 'clear_demo':
                active_tab = 'demo'
                if request.POST.get('confirm_clear_demo') != 'on':
                    messages.warning(
                        request,
                        'Подтвердите удаление демо-примеров, отметив флажок подтверждения. '
                        'Ничего не было удалено.',
                    )
                else:
                    try:
                        demo_action_result = remove_safe_demo_records()
                        if demo_action_result.ok:
                            messages.success(request, demo_action_result.message)
                        else:
                            messages.error(request, demo_action_result.message)
                    except Exception as exc:
                        messages.error(request, f'Ошибка безопасного удаления демо-примеров: {exc}')

        shell_ctx = build_tools_shell_context(
            admin_site.name,
            active_tab=active_tab,
            service_name=service_name,
            env_file_path=env_file_path,
            backup_dir=backup_dir,
            storefront_url=storefront_url,
        )
        resolved_env = resolve_env_file_path(os.getenv('MARKETBASE_ENV_FILE') or env_file_path)
        svc_config = read_effective_service_config(resolved_env)
        active_web_theme = normalize_theme_slug(svc_config.get('STOREFRONT_THEME')) or DEFAULT_THEME_SLUG
        if not default_theme_registry.has(active_web_theme):
            active_web_theme = DEFAULT_THEME_SLUG
        active_miniapp_theme = normalize_theme_slug(svc_config.get('MINIAPP_THEME'))
        if active_miniapp_theme and not default_theme_registry.has(active_miniapp_theme):
            active_miniapp_theme = ''
        storefront_theme_cards = default_theme_registry.build_preview_cards(
            storefront_url or '/marketplace/'
        )
        active_web_theme_obj = default_theme_registry.get(active_web_theme)
        active_miniapp_theme_obj = (
            default_theme_registry.get(active_miniapp_theme) if active_miniapp_theme else active_web_theme_obj
        )
        links = shell_ctx['tools_admin_links']
        readiness = shell_ctx['tools_readiness']
        title = (
            f'Демо-режим для нового продавца ({service_name})'
            if active_tab == 'demo'
            else f'Мастер нового продавца ({service_name})'
        )
        context = {
            **admin_site.each_context(request),
            **shell_ctx,
            'title': title,
            'subtitle': 'Понятное руководство, живой чек-лист готовности и безопасные учебные примеры',
            'service_name': service_name,
            'readiness': readiness,
            'arch_chain': build_architecture_chain(links),
            'onboarding_cards': build_onboarding_cards(links, readiness),
            'demo_inventory': shell_ctx['tools_demo_inventory'],
            'demo_walkthrough_steps': build_demo_walkthrough_steps(links),
            'demo_action_result': demo_action_result,
            'admin_links': links,
            'storefront_theme_cards': storefront_theme_cards,
            'active_web_theme': active_web_theme,
            'active_miniapp_theme': active_miniapp_theme,
            'active_web_theme_obj': active_web_theme_obj,
            'active_miniapp_theme_obj': active_miniapp_theme_obj,
        }
        return render(request, 'admin/market_base/seller_wizard.html', context)

    return seller_wizard_view
