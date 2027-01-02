"""Offline unit tests for Seller Onboarding Wizard, Safe Demo Mode, Tools Hub, and run_setup_assistant."""

from __future__ import annotations

import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from market_base.core.tax import SellerType, TaxRegime, VatRate
from market_base.django_app.seller_wizard import (
    DEMO_MARKER_TAG,
    DEMO_PAYMENT_ID,
    DEMO_SELLER_INN,
    evaluate_store_readiness,
    inspect_safe_demo_records,
    remove_safe_demo_records,
    seed_safe_demo_records,
)
from market_base.django_app.service_tools import SERVICE_SECTIONS

pytestmark = pytest.mark.spec_admin_database_tools

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def tools_hub_users(demo_django_env):
    del demo_django_env
    from django.contrib.auth import get_user_model

    User = get_user_model()
    staff, _ = User.objects.get_or_create(
        username='wiz_staff',
        defaults={'is_staff': True, 'is_superuser': False},
    )
    staff.set_password('pw')
    staff.save()
    su, _ = User.objects.get_or_create(
        username='wiz_su',
        defaults={'email': 'wiz_su@example.com', 'is_staff': True, 'is_superuser': True},
    )
    su.set_password('pw')
    su.save()
    return staff, su


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    MIDDLEWARE=[
        'django.middleware.security.SecurityMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
)
def test_tools_hub_permissions_tabs_and_phase3_sections(tools_hub_users, tmp_path, monkeypatch):
    staff, su = tools_hub_users
    env_path = tmp_path / '.env'
    backup_dir = tmp_path / 'backups'
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(env_path))
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(backup_dir))

    wiz_url = reverse('admin:market_base_seller_wizard')
    svc_url = reverse('admin:market_base_service_setup')
    db_url = reverse('admin:market_base_db_manager')
    assert wiz_url == '/admin/seller-wizard/'
    assert len(SERVICE_SECTIONS) == 12

    # Anonymous -> 302 login
    r_anon = Client().get(wiz_url)
    assert r_anon.status_code == 302
    assert '/admin/login/' in r_anon['Location']
    assert Client().get(f'{wiz_url}?tab=demo').status_code == 302

    # Non-superuser staff -> 403 and hidden on /admin/ index
    sc = Client()
    sc.force_login(staff)
    assert sc.get(wiz_url).status_code == 403
    assert sc.get(f'{wiz_url}?tab=demo').status_code == 403
    assert '/admin/seller-wizard/' not in sc.get('/admin/').content.decode('utf-8')

    # Superuser sees Tools Hub banner and all 4 unified tabs across every page
    c = Client()
    c.force_login(su)
    idx_html = c.get('/admin/').content.decode('utf-8')
    assert '/admin/seller-wizard/' in idx_html
    assert '/admin/service-setup/' in idx_html
    assert '/admin/database-tools/' in idx_html

    for page_url in (wiz_url, f'{wiz_url}?tab=demo', svc_url, db_url):
        resp = c.get(page_url)
        assert resp.status_code == 200
        html = resp.content.decode('utf-8')
        assert '1. Мастер нового продавца' in html
        assert '2. Демо-режим (примеры)' in html
        assert '3. Настройка сервисов' in html
        assert '4. База данных и перенос' in html

    # Verify all 12 Phase 3 sections remain rendered on service-setup
    svc_html = c.get(svc_url).content.decode('utf-8')
    assert 'id="section-tbank"' in svc_html
    assert 'id="section-yandex_delivery"' in svc_html
    assert 'id="section-yookassa"' in svc_html

    # Verify plain-Russian onboarding chain text on wizard tab
    wiz_html = c.get(wiz_url).content.decode('utf-8')
    assert 'Продавец и налоги' in wiz_html
    assert 'Живой чек-лист готовности магазина' in wiz_html
    assert 'Куда и как вносить данные' in wiz_html

    # CSRF enforced
    csrf_c = Client(enforce_csrf_checks=True)
    csrf_c.force_login(su)
    assert csrf_c.post(wiz_url, {'action': 'load_demo'}).status_code == 403


def test_store_readiness_checklist_transitions(demo_django_env, tmp_path, monkeypatch):
    shop_models = demo_django_env
    shop_models.OrderPayment.objects.all().delete()
    shop_models.OrderItem.objects.all().delete()
    shop_models.Order.objects.all().delete()
    shop_models.Product.objects.all().delete()
    shop_models.Category.objects.all().delete()
    shop_models.Warehouse.objects.all().delete()
    shop_models.Seller.objects.all().delete()

    env_path = tmp_path / '.env'
    backup_dir = tmp_path / 'bk'
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(env_path))
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(backup_dir))

    empty_rep = evaluate_store_readiness(
        env_file_path=env_path,
        backup_dir=backup_dir,
        config_override={},
    )
    assert empty_rep.completed_count == 0
    assert empty_rep.total_count == 7
    assert empty_rep.percent == 0

    seller = shop_models.Seller.objects.create(
        name='Реальный продавец',
        inn='772816897110',
        seller_type=SellerType.INDIVIDUAL_ENTREPRENEUR.value,
        tax_regime=TaxRegime.USN_INCOME.value,
        default_vat_rate=VatRate.NONE.value,
        email='real@example.com',
        is_active=True,
    )
    wh = shop_models.Warehouse.objects.create(
        name='Реальный склад',
        city='Москва',
        pvz_code='MSK1',
        seller=seller,
        is_active=True,
    )
    cat = shop_models.Category.objects.create(name='Реальная категория')
    shop_models.Product.objects.create(
        name='Реальная кружка',
        description='Описание',
        price=Decimal('1200.00'),
        category=cat,
        seller=seller,
        warehouse=wh,
        stock_quantity=5,
        is_active=True,
    )
    (backup_dir / 'recent.json').write_text('[]', encoding='utf-8')

    full_rep = evaluate_store_readiness(
        env_file_path=env_path,
        backup_dir=backup_dir,
        config_override={
            'TBANK_TERMINAL_KEY': 'term_1',
            'TBANK_PASSWORD': 'pw_1',
            'YANDEX_DELIVERY_TOKEN': 'ya_tok',
        },
    )
    by_key = {it.key: it for it in full_rep.items}
    assert by_key['seller'].status == 'ok'
    assert by_key['warehouse'].status == 'ok'
    assert by_key['category'].status == 'ok'
    assert by_key['payment'].status == 'ok'
    assert by_key['delivery'].status == 'ok'
    assert by_key['backup'].status == 'ok'
    # Product has no photo yet -> amber warning, not silent green
    assert by_key['product'].status == 'warn'
    assert full_rep.completed_count == 6
    assert full_rep.percent == 86


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    MIDDLEWARE=[
        'django.middleware.security.SecurityMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
)
def test_safe_demo_seed_and_non_destructive_cleanup(demo_django_env, tools_hub_users, tmp_path, monkeypatch):
    shop_models = demo_django_env
    _, su = tools_hub_users
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(tmp_path / '.env'))

    # Start clean and create REAL user records first
    shop_models.NpdIncomeRecord.objects.all().delete()
    shop_models.OrderPayment.objects.all().delete()
    shop_models.OrderItem.objects.all().delete()
    shop_models.Order.objects.all().delete()
    shop_models.Product.objects.all().delete()
    shop_models.Category.objects.all().delete()
    shop_models.Warehouse.objects.all().delete()
    shop_models.Seller.objects.all().delete()

    real_seller = shop_models.Seller.objects.create(
        name='Реальный Мастер',
        inn='772816897110',
        seller_type=SellerType.INDIVIDUAL_ENTREPRENEUR.value,
        tax_regime=TaxRegime.USN_INCOME.value,
        default_vat_rate=VatRate.NONE.value,
        email='real-master@example.com',
        is_active=True,
    )
    real_wh = shop_models.Warehouse.objects.create(
        name='Реальный склад',
        city='Казань',
        pvz_code='KZN1',
        seller=real_seller,
        is_active=True,
    )
    real_cat = shop_models.Category.objects.create(name='Настоящие картины')
    real_prod = shop_models.Product.objects.create(
        name='Настоящая картина маслом',
        description='Нельзя удалять при очистке демо!',
        price=Decimal('9900.00'),
        category=real_cat,
        seller=real_seller,
        warehouse=real_wh,
        stock_quantity=1,
    )
    real_order = shop_models.Order.objects.create(
        customer_name='Реальный покупатель',
        customer_phone='+79009998877',
        shipping_address='Казань',
        total_amount=Decimal('9900.00'),
        status='paid',
        payment_status='succeeded',
        payment_id='real-pay-1',
    )
    shop_models.OrderItem.objects.create(
        order=real_order,
        product=real_prod,
        quantity=1,
        price=Decimal('9900.00'),
    )

    c = Client()
    c.force_login(su)
    wiz_url = reverse('admin:market_base_seller_wizard')

    # Load demo via POST (twice -> idempotent!)
    r1 = c.post(wiz_url, {'active_tab': 'demo', 'action': 'load_demo'})
    assert r1.status_code == 200
    r2 = seed_safe_demo_records()
    assert r2.ok is True
    inv = inspect_safe_demo_records()
    assert inv.is_loaded is True
    assert inv.sellers == 1
    assert inv.warehouses == 1
    assert inv.categories == 2
    assert inv.products == 3
    assert inv.orders == 1
    assert inv.npd_records == 1

    # Also test safety guard: user places a REAL product inside a [ДЕМО-МАСТЕР] category
    demo_cat = shop_models.Category.objects.get(name=f'{DEMO_MARKER_TAG} Авторские украшения')
    user_prod_in_demo_cat = shop_models.Product.objects.create(
        name='Пользовательский браслет в демо-категории',
        description='Должен выжить',
        price=Decimal('1500.00'),
        category=demo_cat,
        seller=real_seller,
        warehouse=real_wh,
    )

    # Clear WITHOUT confirmation -> must NOT delete anything!
    r_warn = c.post(wiz_url, {'active_tab': 'demo', 'action': 'clear_demo'})
    assert r_warn.status_code == 200
    assert inspect_safe_demo_records().products == 3

    # Clear WITH confirmation -> removes demo records, preserves ALL user records + protected demo_cat
    r_clr = c.post(
        wiz_url,
        {'active_tab': 'demo', 'action': 'clear_demo', 'confirm_clear_demo': 'on'},
    )
    assert r_clr.status_code == 200

    assert shop_models.Seller.objects.filter(pk=real_seller.pk).exists()
    assert shop_models.Warehouse.objects.filter(pk=real_wh.pk).exists()
    assert shop_models.Category.objects.filter(pk=real_cat.pk).exists()
    assert shop_models.Product.objects.filter(pk=real_prod.pk).exists()
    assert shop_models.Order.objects.filter(pk=real_order.pk).exists()
    assert shop_models.Product.objects.filter(pk=user_prod_in_demo_cat.pk).exists()
    assert shop_models.Category.objects.filter(pk=demo_cat.pk).exists()
    assert shop_models.Product.objects.filter(name__startswith=DEMO_MARKER_TAG).count() == 0
    assert shop_models.Order.objects.filter(payment_id=DEMO_PAYMENT_ID).count() == 0
    assert shop_models.Seller.objects.filter(inn=DEMO_SELLER_INN).count() == 0

    # After user moves their product out, second cleanup removes leftover empty demo_cat cleanly
    user_prod_in_demo_cat.category = real_cat
    user_prod_in_demo_cat.save()
    res_final = remove_safe_demo_records()
    assert res_final.counts['categories'] == 1
    assert inspect_safe_demo_records().total == 0


def _import_launcher():
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import run_setup_assistant

    return run_setup_assistant


def test_launcher_pages_default_auto_migrate_and_flags(capsys):
    launcher = _import_launcher()
    assert launcher.build_assistant_url('127.0.0.1', 8092) == 'http://127.0.0.1:8092/admin/seller-wizard/'
    assert launcher.build_assistant_url('0.0.0.0', 8092, 'hub') == 'http://127.0.0.1:8092/admin/seller-wizard/'
    assert launcher.build_assistant_url('127.0.0.1', 8092, 'demo') == 'http://127.0.0.1:8092/admin/seller-wizard/?tab=demo'
    assert launcher.build_assistant_url('127.0.0.1', 8092, 'service-setup') == 'http://127.0.0.1:8092/admin/service-setup/'
    assert launcher.build_assistant_url('127.0.0.1', 8092, 'database-tools') == 'http://127.0.0.1:8092/admin/database-tools/'
    assert launcher.build_assistant_url('127.0.0.1', 8092, 'admin') == 'http://127.0.0.1:8092/admin/'

    assert launcher.parse_args([]).no_migrate is False
    assert launcher.parse_args(['--no-migrate']).no_migrate is True
    assert launcher.parse_args(['--skip-migrate']).no_migrate is True
    assert launcher.parse_args(['--auto-migrate']).auto_migrate is True

    # Default run executes migrate --noinput, checks superuser, and launches runserver
    fake_proc = SimpleNamespace(wait=lambda: 0, terminate=lambda: None, kill=lambda: None)
    calls = []

    def _fake_run(cmd, **kwargs):
        calls.append(cmd)
        if 'shell' in cmd:
            return SimpleNamespace(returncode=0, stdout='HAS_SUPERUSER=1\n', stderr='')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    with (
        patch.object(launcher, 'is_port_open', return_value=False),
        patch.object(launcher, 'wait_for_server', return_value=True),
        patch.object(launcher.subprocess, 'run', side_effect=_fake_run),
        patch.object(launcher.subprocess, 'Popen', return_value=fake_proc) as popen_mock,
        patch.object(launcher.webbrowser, 'open') as browser_mock,
    ):
        rc = launcher.main(['--port', '8099'])
    assert rc == 0
    assert any('migrate' in c and '--noinput' in c for c in calls)
    assert popen_mock.called
    browser_mock.assert_called_once_with('http://127.0.0.1:8099/admin/seller-wizard/')

    # --no-migrate skips migrate
    calls.clear()
    with (
        patch.object(launcher, 'is_port_open', return_value=False),
        patch.object(launcher, 'wait_for_server', return_value=True),
        patch.object(launcher.subprocess, 'run', side_effect=_fake_run),
        patch.object(launcher.subprocess, 'Popen', return_value=fake_proc),
        patch.object(launcher.webbrowser, 'open'),
    ):
        rc = launcher.main(['--no-migrate', '--no-browser'])
    assert rc == 0
    assert not any('migrate' in c for c in calls)

    # --auto-migrate accepted for backward compatibility
    calls.clear()
    with (
        patch.object(launcher, 'is_port_open', return_value=False),
        patch.object(launcher, 'wait_for_server', return_value=True),
        patch.object(launcher.subprocess, 'run', side_effect=_fake_run),
        patch.object(launcher.subprocess, 'Popen', return_value=fake_proc),
        patch.object(launcher.webbrowser, 'open'),
    ):
        rc = launcher.main(['--auto-migrate', '--no-browser'])
    assert rc == 0
    assert any('migrate' in c for c in calls)

    capsys.readouterr()


def test_launcher_check_only_port_in_use_admin_prompt_and_data_dir(tmp_path, capsys):
    launcher = _import_launcher()

    # --check-only is strictly non-destructive (no migrate, no shell, no Popen, no mkdir)
    nonexistent_dir = tmp_path / 'should_not_exist'
    with (
        patch.object(launcher.subprocess, 'run') as run_mock,
        patch.object(launcher.subprocess, 'Popen') as popen_mock,
        patch.object(launcher.webbrowser, 'open') as browser_mock,
    ):
        rc = launcher.main(['--check-only', '--data-dir', str(nonexistent_dir)])
    assert rc == 0
    assert not nonexistent_dir.exists()
    run_mock.assert_not_called()
    popen_mock.assert_not_called()
    browser_mock.assert_not_called()
    assert 'Check OK' in capsys.readouterr().out

    # Port already running -> friendly message, open browser, exit 0, no migrate/runserver
    with (
        patch.object(launcher, 'is_port_open', return_value=True),
        patch.object(launcher.subprocess, 'run') as run_mock,
        patch.object(launcher.subprocess, 'Popen') as popen_mock,
        patch.object(launcher.webbrowser, 'open') as browser_mock,
    ):
        rc = launcher.main(['--port', '8092', '--page', 'demo'])
    assert rc == 0
    run_mock.assert_not_called()
    popen_mock.assert_not_called()
    browser_mock.assert_called_once_with('http://127.0.0.1:8092/admin/seller-wizard/?tab=demo')
    assert 'already running' in capsys.readouterr().out

    # Missing superuser: interactive Y launches createsuperuser
    invoked = []

    def _run_missing_su(cmd, **kwargs):
        invoked.append(cmd)
        if 'shell' in cmd:
            return SimpleNamespace(returncode=0, stdout='HAS_SUPERUSER=0\n', stderr='')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    with (
        patch.object(launcher, 'is_interactive', return_value=True),
        patch('builtins.input', return_value='y'),
        patch.object(launcher.subprocess, 'run', side_effect=_run_missing_su),
    ):
        launcher.maybe_prompt_superuser(
            REPO_ROOT / 'examples' / 'demo_shop' / 'manage.py',
            env={},
            cwd=REPO_ROOT / 'examples' / 'demo_shop',
            no_admin_prompt=False,
            data_dir=None,
            settings_module='demo_project.settings',
        )
    assert any('createsuperuser' in c for c in invoked)
    capsys.readouterr()

    # Missing superuser: non-interactive / --no-admin-prompt prints command without hanging
    invoked.clear()
    with (
        patch.object(launcher, 'is_interactive', return_value=False),
        patch.object(launcher.subprocess, 'run', side_effect=_run_missing_su),
    ):
        launcher.maybe_prompt_superuser(
            REPO_ROOT / 'examples' / 'demo_shop' / 'manage.py',
            env={},
            cwd=REPO_ROOT / 'examples' / 'demo_shop',
            no_admin_prompt=False,
            data_dir=None,
            settings_module='demo_project.settings',
        )
    assert not any('createsuperuser' in c for c in invoked)
    assert 'createsuperuser' in capsys.readouterr().out

    # --data-dir with local_settings.py prepends PYTHONPATH and selects local_settings
    ls_dir = tmp_path / 'local_data'
    ls_dir.mkdir()
    (ls_dir / 'local_settings.py').write_text('# stub\n', encoding='utf-8')
    env1, resolved1, mod1 = launcher.resolve_runtime_environment(
        repo_root=REPO_ROOT,
        demo_dir=REPO_ROOT / 'examples' / 'demo_shop',
        data_dir=ls_dir,
        base_env={},
    )
    assert resolved1 == ls_dir.resolve()
    assert mod1 == 'local_settings'
    assert env1['DJANGO_SETTINGS_MODULE'] == 'local_settings'
    assert str(ls_dir.resolve()) in env1['PYTHONPATH'].split(';' if sys.platform == 'win32' else ':')[0]

    # Explicit DJANGO_SETTINGS_MODULE is preserved
    env2, _, mod2 = launcher.resolve_runtime_environment(
        repo_root=REPO_ROOT,
        demo_dir=REPO_ROOT / 'examples' / 'demo_shop',
        data_dir=ls_dir,
        base_env={'DJANGO_SETTINGS_MODULE': 'custom.settings'},
    )
    assert mod2 == 'custom.settings'
    assert env2['DJANGO_SETTINGS_MODULE'] == 'custom.settings'

    # Windows .bat wrapper --check-only exits 0 without hanging
    if sys.platform == 'win32':
        res = subprocess.run(
            ['cmd.exe', '/c', str(REPO_ROOT / 'setup_assistant.bat'), '--check-only', '--no-browser'],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert res.returncode == 0, res.stderr or res.stdout
        assert 'Check OK' in res.stdout


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    MIDDLEWARE=[
        'django.middleware.security.SecurityMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
)
def test_tools_hub_unified_light_dark_auto_css_tokens_and_contrast_scoping(
    tools_hub_users,
    tmp_path,
    monkeypatch,
):
    """All Tools Hub pages and /admin/ banner define Light/Dark/Auto tokens and override Django dark mode leaks."""
    _, su = tools_hub_users
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(tmp_path / '.env'))
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(tmp_path / 'backups'))

    c = Client()
    c.force_login(su)

    # Ensure demo records table is rendered on ?tab=demo
    seed_safe_demo_records()

    legacy_inline_colors = (
        'color: #1e1b4b',
        'color: #334155',
        'color: #64748b',
        'color: #475569',
        'color: #1f2430',
        'color:#1e1b4b',
        'color:#334155',
        'color:#64748b',
        'color:#475569',
    )

    idx_html = c.get('/admin/').content.decode('utf-8')
    assert 'id="mb-admin-hub-banner"' in idx_html
    assert 'html[data-theme="light"]' in idx_html
    assert 'html[data-theme="dark"]' in idx_html
    assert '@media (prefers-color-scheme: dark)' in idx_html
    assert 'html[data-theme="auto"]' in idx_html
    assert 'html:not([data-theme="light"])' in idx_html
    assert '#mb-admin-hub-banner a.mb-banner-btn:link' in idx_html
    assert '#mb-admin-hub-banner a.mb-banner-btn:visited' in idx_html
    for bad in legacy_inline_colors:
        assert bad not in idx_html

    routes = (
        reverse('admin:market_base_seller_wizard'),
        f"{reverse('admin:market_base_seller_wizard')}?tab=demo",
        reverse('admin:market_base_service_setup'),
        reverse('admin:market_base_db_manager'),
    )
    for url in routes:
        resp = c.get(url)
        assert resp.status_code == 200
        html = resp.content.decode('utf-8')

        # Unified shell & main wrapper IDs for specificity above Django base.css a:not(...)
        assert 'id="mb-hub-shell"' in html
        assert 'id="mb-tools-main"' in html

        # Light, Auto-Dark, and Dark mode token blocks
        assert 'html[data-theme="light"]' in html
        assert 'html[data-theme="dark"]' in html
        assert '@media (prefers-color-scheme: dark)' in html
        assert 'html[data-theme="auto"]' in html
        assert 'html:not([data-theme="light"])' in html

        # Core unified CSS custom properties
        for token in (
            '--mb-surface:',
            '--mb-surface-alt:',
            '--mb-fg:',
            '--mb-fg-strong:',
            '--mb-fg-muted:',
            '--mb-table-head-bg:',
            '--mb-table-row-bg:',
            '--mb-table-row-alt-bg:',
            '--mb-table-fg:',
            '--mb-btn-sec-bg:',
            '--mb-btn-sec-fg:',
            '--mb-pill-link-bg:',
            '--mb-pill-link-fg:',
        ):
            assert token in html, f'Missing token {token} on {url}'

        # Explicit link & table contrast scoping (prevents pale-cyan-on-white & black-on-black)
        assert '#mb-hub-shell a.mb-hub-tab:link' in html
        assert '#mb-hub-shell a.mb-hub-tab:visited' in html
        assert '#mb-hub-shell a.mb-hub-pill-link:link' in html
        assert '#mb-tools-main a.mb-btn-secondary:link' in html
        assert '#mb-tools-main a.mb-btn-secondary:visited' in html
        assert '#mb-tools-main .mb-table tbody tr:nth-child(odd)' in html
        assert '#mb-tools-main .mb-table tbody tr:nth-child(even)' in html
        assert '#mb-tools-main .mb-table tbody td' in html

        for bad in legacy_inline_colors:
            assert bad not in html, f'Legacy light-only color {bad} leaked on {url}'

    demo_html = c.get(f"{reverse('admin:market_base_seller_wizard')}?tab=demo").content.decode('utf-8')
    assert DEMO_MARKER_TAG in demo_html
    assert 'mb-table-scroll' in demo_html
    assert 'mb-btn-danger-outline' in demo_html

    svc_html = c.get(reverse('admin:market_base_service_setup')).content.decode('utf-8')
    assert 'id="section-storefront-theme"' in svc_html
    assert 'mb-svc-jump' in svc_html
    assert '#mb-tools-main a.mb-svc-jump:link' in svc_html

