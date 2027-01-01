"""Comprehensive tests for market_base.django_app.db_tools and db_admin UI (2027-01-01)."""

from __future__ import annotations

import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from market_base.core.tax import SellerType, TaxRegime, VatRate
from market_base.django_app.db_tools import (
    DatabaseToolsError,
    DemoOverwriteProtectionError,
    SnapshotValidationError,
    build_database_url,
    create_sqlite_backup,
    database_url_to_django_config,
    export_portable_snapshot,
    get_demo_db_status,
    init_isolated_demo_db,
    inspect_database,
    migrate_data_to_target_database,
    parse_and_mask_database_url,
    resolve_safe_backup_path,
    restore_portable_snapshot,
    test_database_connection as probe_database_connection,
    validate_snapshot_payload,
)

DEMO_SHOP_ROOT = Path(__file__).resolve().parent.parent / 'examples' / 'demo_shop'

_FULL_MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]

_FULL_TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]


@pytest.fixture(scope='module')
def demo_db_env():
    if str(DEMO_SHOP_ROOT) not in sys.path:
        sys.path.insert(0, str(DEMO_SHOP_ROOT))

    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            SECRET_KEY='test-secret-key-stage2a',
            DEBUG=True,
            ALLOWED_HOSTS=['*'],
            ROOT_URLCONF='demo_project.urls',
            INSTALLED_APPS=[
                'django.contrib.admin',
                'django.contrib.auth',
                'django.contrib.contenttypes',
                'django.contrib.sessions',
                'django.contrib.messages',
                'django.contrib.staticfiles',
                'market_base.django_app',
                'shop',
            ],
            MIDDLEWARE=_FULL_MIDDLEWARE,
            TEMPLATES=_FULL_TEMPLATES,
            DATABASES={
                'default': {
                    'ENGINE': 'django.db.backends.sqlite3',
                    'NAME': ':memory:',
                }
            },
            DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            STATIC_URL='/static/',
        )
        django.setup()

    from django.core.management import call_command

    call_command('migrate', verbosity=0)

    from shop import admin as _shop_admin  # noqa: F401
    from shop import models as shop_models

    return shop_models


# ---------------------------------------------------------------------------
# Pure URL / validation helpers (no DB writes)
# ---------------------------------------------------------------------------


def test_build_and_mask_database_urls():
    pg_url = build_database_url(
        'postgresql',
        host='db.example.com',
        port=5432,
        name='artmarket',
        user='shop_user',
        password='Super@Secret/Pass!',
        sslmode='require',
    )
    assert pg_url.startswith('postgresql://shop_user:Super%40Secret%2FPass%21@db.example.com:5432/artmarket')
    assert 'sslmode=require' in pg_url

    masked = parse_and_mask_database_url(pg_url)
    assert masked['provider'] == 'postgresql'
    assert masked['host'] == 'db.example.com'
    assert masked['port'] == 5432
    assert masked['name'] == 'artmarket'
    assert masked['user'] == 'shop_user'
    assert masked['has_password'] is True
    assert 'Super' not in masked['masked_url']
    assert 'Secret' not in masked['masked_url']
    assert '****' in masked['masked_url']
    assert '<ПАРОЛЬ>' in masked['env_template_url']

    sq_url = build_database_url('sqlite', name=r'C:\data\demo_test.sqlite3')
    assert sq_url == 'sqlite:///C:/data/demo_test.sqlite3'
    sq_info = parse_and_mask_database_url(sq_url)
    assert sq_info['provider'] == 'sqlite'
    assert sq_info['name'] == 'C:/data/demo_test.sqlite3'

    mysql_url = build_database_url('mariadb', host='127.0.0.1', name='shop', user='u', password='p')
    assert mysql_url.startswith('mysql://')
    assert ':3306/' in mysql_url

    cfg = database_url_to_django_config(pg_url, timeout_seconds=7)
    assert cfg['ENGINE'] == 'django.db.backends.postgresql'
    assert cfg['OPTIONS']['connect_timeout'] == 7

    with pytest.raises(DatabaseToolsError):
        build_database_url('oracle', host='h', name='n')
    with pytest.raises(DatabaseToolsError):
        build_database_url('postgresql', host='h', name='n', port=99999)
    with pytest.raises(DatabaseToolsError):
        build_database_url('postgresql', host='', name='n')


def test_resolve_safe_backup_path_blocks_traversal(tmp_path):
    ok = resolve_safe_backup_path(tmp_path, 'backup-2027-01-01.json')
    assert ok.parent == tmp_path.resolve()

    for bad in ('../evil.json', r'..\evil.json', 'sub/file.json', '/etc/passwd', 'a..b.json', ''):
        with pytest.raises(DatabaseToolsError):
            resolve_safe_backup_path(tmp_path, bad)


def test_connection_check_sqlite_and_redacted_errors(tmp_path):
    db_file = tmp_path / 'probe.sqlite3'
    ok_res = probe_database_connection(build_database_url('sqlite', name=str(db_file)))
    assert ok_res.ok is True
    assert ok_res.driver == 'sqlite3'
    assert 'SQLite' in ok_res.server_version

    bad_dir = probe_database_connection(build_database_url('sqlite', name=str(tmp_path / 'missing_dir' / 'x.sqlite3')))
    assert bad_dir.ok is False

    bad_url_res = probe_database_connection('postgres://user:TopSecretPass@:badport/db')
    assert bad_url_res.ok is False
    assert 'TopSecretPass' not in bad_url_res.message

    # Simulate missing PostgreSQL driver without leaking password
    with patch.dict(sys.modules, {'psycopg': None, 'psycopg2': None}):
        pg_res = probe_database_connection('postgresql://admin:MyHiddenPw@127.0.0.1:5432/prod')
        assert pg_res.ok is False
        assert 'MyHiddenPw' not in pg_res.message
        assert 'MyHiddenPw' not in pg_res.masked_url
        assert 'psycopg' in pg_res.message


# ---------------------------------------------------------------------------
# Snapshot, backup, restore, migration, and demo overwrite guard
# ---------------------------------------------------------------------------


def test_snapshot_validation_backup_restore_and_migration(demo_db_env, tmp_path):
    Category = demo_db_env.Category
    Seller = demo_db_env.Seller
    Product = demo_db_env.Product

    cat, _ = Category.objects.get_or_create(name='Stage2A Категория', defaults={'description': 'Тест'})
    seller, _ = Seller.objects.update_or_create(
        inn='500100732259',
        defaults={
            'name': 'Stage2A Самозанятый',
            'seller_type': SellerType.SELF_EMPLOYED.value,
            'tax_regime': TaxRegime.NPD.value,
            'default_vat_rate': VatRate.NONE.value,
            'email': 'stage2a@example.com',
            'is_active': True,
        },
    )
    prod, _ = Product.objects.update_or_create(
        name='Stage2A Ваза',
        seller=seller,
        defaults={
            'category': cat,
            'description': 'Тестовая ваза',
            'price': Decimal('1990.00'),
            'stock_quantity': 2,
            'weight_grams': 600,
        },
    )

    # Portable snapshot export excludes ephemeral system tables
    raw_bytes = export_portable_snapshot()
    records = json.loads(raw_bytes.decode('utf-8'))
    models_seen = {r['model'].lower() for r in records}
    assert 'contenttypes.contenttype' not in models_seen
    assert 'auth.permission' not in models_seen
    assert 'sessions.session' not in models_seen
    assert 'admin.logentry' not in models_seen
    assert 'shop.product' in models_seen

    # Snapshot validation checks
    assert len(validate_snapshot_payload(raw_bytes)) == len(records)
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(b'')
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(b'{bad json')
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(b'{"not": "a list"}')
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(raw_bytes, max_bytes=10)
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload([{'model': 'auth.permission', 'fields': {}}])
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload([{'model': 'fakeapp.evilmodel', 'fields': {}}])
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(b'\xff\xfe')

    # SQLite hot binary backup
    backup_dir = tmp_path / 'backups'
    sqlite_backup = create_sqlite_backup(backup_dir / 'hot.sqlite3')
    assert sqlite_backup.exists()
    conn = sqlite3.connect(str(sqlite_backup))
    try:
        cnt = conn.execute('SELECT COUNT(*) FROM shop_product').fetchone()[0]
    finally:
        conn.close()
    assert cnt >= 1

    # Restore creates pre-restore safety backup and restores removed item
    saved_product_id = prod.pk
    prod.delete()
    assert not Product.objects.filter(pk=saved_product_id).exists()

    restore_res = restore_portable_snapshot(raw_bytes, backup_dir=backup_dir)
    assert restore_res.restored_objects == len(records)
    assert Path(restore_res.safety_backup_path).exists()
    assert Product.objects.filter(pk=saved_product_id).exists()

    # Cross-DB migration SQLite -> SQLite with row-count verification
    target_db = tmp_path / 'migrated_target.sqlite3'
    target_url = build_database_url('sqlite', name=str(target_db))
    report = migrate_data_to_target_database(target_url, backup_dir=backup_dir)
    assert report.ok is True, report.mismatches
    assert report.mismatches == []
    assert Path(report.safety_backup_path).exists()
    assert target_db.exists()
    prod_cmp = [c for c in report.comparisons if c.model_label == 'shop.product'][0]
    assert prod_cmp.source_count == prod_cmp.target_count >= 1

    # Inspect DB status
    status = inspect_database()
    assert status.provider == 'sqlite'
    assert status.total_rows >= 1


def test_init_isolated_demo_db_overwrite_guard(demo_db_env, tmp_path):
    demo_path = tmp_path / 'iso_demo.sqlite3'
    seeded_calls = []

    def _seed_marker(alias: str):
        seeded_calls.append(alias)
        Category = demo_db_env.Category
        Category.objects.using(alias).get_or_create(name='IsoCat', defaults={'description': 'd'})
        Seller = demo_db_env.Seller
        Seller.objects.using(alias).get_or_create(
            inn='500100732259',
            defaults={
                'name': 'IsoSeller',
                'seller_type': SellerType.SELF_EMPLOYED.value,
                'tax_regime': TaxRegime.NPD.value,
                'default_vat_rate': VatRate.NONE.value,
            },
        )
        return {'note': 'seeded'}

    res1 = init_isolated_demo_db(demo_path, seed_callback=_seed_marker, check_models=['shop.Seller'])
    assert res1.seeded is True
    assert demo_path.exists()

    with pytest.raises(DemoOverwriteProtectionError):
        init_isolated_demo_db(demo_path, confirm_overwrite=False, check_models=['shop.Seller'])

    res2 = init_isolated_demo_db(
        demo_path,
        confirm_overwrite=True,
        seed_callback=_seed_marker,
        check_models=['shop.Seller'],
    )
    assert res2.seeded is True
    assert len(seeded_calls) == 2

    demo_status = get_demo_db_status(check_models=['shop.Product', 'shop.Seller'])
    assert isinstance(demo_status.has_existing_data, bool)


# ---------------------------------------------------------------------------
# Admin DB UI views (permissions, CSRF, backup/restore, password masking)
# ---------------------------------------------------------------------------


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    MIDDLEWARE=_FULL_MIDDLEWARE,
    TEMPLATES=_FULL_TEMPLATES,
)
def test_db_admin_permissions_actions_and_secret_masking(demo_db_env, tmp_path, settings):
    from django.contrib.auth import get_user_model

    settings.MARKETBASE_DB_BACKUP_DIR = str(tmp_path / 'admin_backups')
    User = get_user_model()
    staff, _ = User.objects.get_or_create(
        username='mb_staff_only',
        defaults={'is_staff': True, 'is_superuser': False},
    )
    staff.set_password('pw123')
    staff.save()
    su, _ = User.objects.get_or_create(
        username='mb_super',
        defaults={'email': 'su@example.com', 'is_staff': True, 'is_superuser': True},
    )
    su.set_password('pw123')
    su.save()

    db_url = reverse('admin:market_base_db_manager')
    assert db_url == '/admin/database-tools/'

    # Anonymous -> 302 login redirect
    anon = Client()
    r_anon = anon.get(db_url)
    assert r_anon.status_code == 302
    assert '/admin/login/' in r_anon['Location']

    # Staff non-superuser -> 403
    staff_client = Client()
    staff_client.force_login(staff)
    assert staff_client.get(db_url).status_code == 403
    assert '/admin/database-tools/' not in staff_client.get('/admin/').content.decode('utf-8')

    # Superuser GET /admin/ & /admin/database-tools/
    c = Client()
    c.force_login(su)
    assert '/admin/database-tools/' in c.get('/admin/').content.decode('utf-8')
    page = c.get(db_url)
    assert page.status_code == 200
    assert 'Управление базой данных' in page.content.decode('utf-8')

    # Download JSON snapshot
    r_json = c.post(db_url, {'action': 'download_json'})
    assert r_json.status_code == 200
    assert r_json['Content-Type'].startswith('application/json')
    parsed = json.loads(r_json.content.decode('utf-8'))
    assert isinstance(parsed, list)

    # Save backup on server
    r_save = c.post(db_url, {'action': 'save_server_backup'}, follow=True)
    assert r_save.status_code == 200
    saved_files = list((tmp_path / 'admin_backups').glob('marketbase-snapshot-*.json'))
    assert len(saved_files) == 1

    # Download SQLite binary hot backup
    r_sq = c.post(db_url, {'action': 'download_sqlite'})
    assert r_sq.status_code == 200
    assert r_sq.content.startswith(b'SQLite format 3')

    # Reject invalid JSON upload
    bad_upload = SimpleUploadedFile('bad.json', b'{"not": "list"}', content_type='application/json')
    r_bad = c.post(db_url, {'action': 'restore_json', 'snapshot_file': bad_upload})
    assert r_bad.status_code == 200
    assert 'Снимок отклонён' in r_bad.content.decode('utf-8')

    # Valid JSON upload succeeds with safety backup notice
    good_upload = SimpleUploadedFile('good.json', r_json.content, content_type='application/json')
    r_good = c.post(db_url, {'action': 'restore_json', 'snapshot_file': good_upload})
    assert r_good.status_code == 200
    assert 'Восстановлено записей' in r_good.content.decode('utf-8')

    # Wizard connection test NEVER leaks plaintext password
    secret_pw = 'UltraSecretDbPw!2027'
    r_wiz = c.post(
        db_url,
        {
            'action': 'wizard_test',
            'provider': 'postgresql',
            'host': '127.0.0.1',
            'port': '5432',
            'db_name': 'shop_prod',
            'db_user': 'shop_user',
            'db_password': secret_pw,
            'sslmode': 'require',
        },
    )
    assert r_wiz.status_code == 200
    wiz_html = r_wiz.content.decode('utf-8')
    assert secret_pw not in wiz_html
    assert '&lt;ПАРОЛЬ&gt;' in wiz_html or '<ПАРОЛЬ>' in wiz_html

    # Env snippet download never contains plaintext password
    r_env = c.post(
        db_url,
        {
            'action': 'download_env_snippet',
            'provider': 'postgresql',
            'host': '127.0.0.1',
            'port': '5432',
            'db_name': 'shop_prod',
            'db_user': 'shop_user',
            'db_password': secret_pw,
            'sslmode': 'require',
        },
    )
    assert r_env.status_code == 200
    env_text = r_env.content.decode('utf-8')
    assert secret_pw not in env_text
    assert '<ПАРОЛЬ>' in env_text

    # CSRF check enforced
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(su)
    assert csrf_client.post(db_url, {'action': 'save_server_backup'}).status_code == 403
