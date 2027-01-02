"""Direct unit tests for every public symbol in market_base.django_app.db_tools and db_admin."""

from __future__ import annotations

import json
import sqlite3

import pytest

from market_base.django_app.db_admin import install_db_admin
from market_base.django_app.db_tools import (
    DatabaseToolsError,
    DemoOverwriteProtectionError,
    ModelCountComparison,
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
    resolve_backup_dir,
    resolve_safe_backup_path,
    restore_portable_snapshot,
    save_portable_snapshot,
    test_database_connection as probe_database_connection,
    validate_snapshot_payload,
)

pytestmark = pytest.mark.spec_admin_database_tools


def test_db_tools_url_mask_config_and_comparison(tmp_path):
    url = build_database_url('postgresql', host='db.local', port=5432, name='shop', user='u', password='SECRET!')
    masked = parse_and_mask_database_url(url)
    assert 'SECRET!' not in masked['masked_url']
    cfg = database_url_to_django_config(url)
    assert cfg['ENGINE'] == 'django.db.backends.postgresql'

    db_file = tmp_path / 'probe.sqlite3'
    res = probe_database_connection(f'sqlite:///{db_file.as_posix()}')
    assert res.ok is True
    cmp_ok = ModelCountComparison(model_label='shop.Order', source_count=2, target_count=2)
    assert cmp_ok.matches is True
    cmp_bad = ModelCountComparison(model_label='shop.Order', source_count=2, target_count=1)
    assert cmp_bad.matches is False


def test_db_tools_backup_snapshot_restore_migrate_and_demo_guard(demo_django_env, tmp_path):
    del demo_django_env
    status = inspect_database()
    assert status.provider == 'sqlite'

    bdir = resolve_backup_dir(tmp_path / 'backups')
    assert bdir.is_dir()
    with pytest.raises(DatabaseToolsError):
        resolve_safe_backup_path(bdir, '../../etc/passwd')

    snap_bytes = export_portable_snapshot()
    validated = validate_snapshot_payload(snap_bytes)
    assert isinstance(validated, list)
    with pytest.raises(SnapshotValidationError):
        validate_snapshot_payload(b'{bad-json')

    saved = save_portable_snapshot(backup_dir=bdir, filename='unit_snap.json')
    assert saved.exists()
    assert json.loads(saved.read_text(encoding='utf-8')) == validated

    sqlite_bak = create_sqlite_backup(bdir / 'hot.sqlite3')
    assert sqlite_bak.exists()

    restore_res = restore_portable_snapshot(snap_bytes, backup_dir=bdir)
    assert restore_res.restored_objects >= 0

    target_db = tmp_path / 'migrated.sqlite3'
    report = migrate_data_to_target_database(f'sqlite:///{target_db.as_posix()}', backup_dir=bdir)
    assert report.ok is True

    demo_db = tmp_path / 'demo.sqlite3'
    init_res = init_isolated_demo_db(demo_db)
    assert str(init_res.db_path) == str(demo_db.resolve())
    assert get_demo_db_status().total_checked_rows >= 0

    # Populate a row in a checked table and confirm overwrite guard blocks
    conn = sqlite3.connect(str(demo_db))
    try:
        conn.execute("INSERT INTO shop_category (name, description, created_at) VALUES ('Cat', 'D', '2027-01-01 00:00:00')")
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(DemoOverwriteProtectionError):
        init_isolated_demo_db(demo_db, check_models=['shop.Category'])

    # install_db_admin idempotency check
    from django.contrib import admin

    install_db_admin(admin.site)
    install_db_admin(admin.site)
