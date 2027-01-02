"""Offline unit & Django Admin view tests for Deploy & Service Setup Assistant."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from market_base.django_app.service_tools import (
    SERVICE_SECTIONS,
    ServiceToolsError,
    build_deploy_checklist,
    build_webhook_urls,
    export_masked_env_template,
    generate_fernet_key,
    load_encrypted_secrets_vault,
    load_env_file,
    mask_secret_value,
    read_effective_service_config,
    redact_secrets_in_text,
    register_telegram_webhook,
    restart_service,
    run_all_service_checks,
    run_django_deploy_steps,
    run_service_check,
    save_encrypted_secrets_vault,
    save_service_config,
)

pytestmark = pytest.mark.spec_admin_database_tools


class _FakeFernet:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def encrypt(self, data: bytes) -> bytes:
        return base64.urlsafe_b64encode(self._key + b'::' + data)

    def decrypt(self, token: bytes) -> bytes:
        raw = base64.urlsafe_b64decode(token)
        prefix, sep, body = raw.partition(b'::')
        if not sep or prefix != self._key:
            raise ValueError('bad key')
        return body


def test_masking_redaction_and_masked_env_template():
    assert mask_secret_value('') == ''
    assert mask_secret_value('123456:ABCDEF1234') == '••••1234'
    assert mask_secret_value('short') == '••••••'
    assert mask_secret_value('env://MY_KEY') == 'env://MY_KEY'
    assert mask_secret_value('vault://shop/yk') == 'vault://shop/yk'
    assert mask_secret_value('fernet://AAAAABBBBB1234').startswith('fernet://••••')

    db_masked = mask_secret_value('postgresql://u:SuperPw99@db.local:5432/shop', key='DATABASE_URL')
    assert 'SuperPw99' not in db_masked
    assert '****' in db_masked

    raw_err = 'Failed connecting to postgresql://u:SuperPw99@db.local:5432/shop with token TokXYZ999'
    redacted = redact_secrets_in_text(raw_err, ['TokXYZ999'])
    assert 'SuperPw99' not in redacted
    assert 'TokXYZ999' not in redacted
    assert '****' in redacted

    tpl = export_masked_env_template(
        {
            'WEBAPP_URL': 'https://shop.example/marketplace/',
            'TELEGRAM_BOT_TOKEN': '123456:REAL_SECRET_TOKEN',
            'DATABASE_URL': 'postgresql://u:DbRealPw@db.local:5432/shop',
        }
    )
    assert 'REAL_SECRET_TOKEN' not in tpl
    assert 'DbRealPw' not in tpl
    assert '<СЕКРЕТ>' in tpl
    assert '<ПАРОЛЬ>' in tpl
    assert 'https://shop.example/marketplace/' in tpl


def test_save_service_config_preserves_comments_no_wipe_and_rejects_injection(tmp_path, monkeypatch):
    env_file = tmp_path / '.env'
    backup_dir = tmp_path / 'backups'
    env_file.write_text(
        '# Existing comment\nUNMANAGED_VAR=keep_me\nTELEGRAM_BOT_TOKEN=111:OLD_SECRET\n',
        encoding='utf-8',
    )
    monkeypatch.delenv('TELEGRAM_BOT_TOKEN', raising=False)

    # Blank secret input must NOT wipe existing secret
    report = save_service_config(
        env_file,
        {
            'TELEGRAM_BOT_TOKEN': '',
            'WEBAPP_URL': 'https://shop.example/marketplace/',
        },
        backup_dir=backup_dir,
        apply_to_environ=False,
    )
    assert 'TELEGRAM_BOT_TOKEN' not in report['updated_keys']
    assert report['backup_path'] and Path(report['backup_path']).is_file()

    text = env_file.read_text(encoding='utf-8')
    assert '# Existing comment' in text
    assert 'UNMANAGED_VAR=keep_me' in text
    assert 'TELEGRAM_BOT_TOKEN=111:OLD_SECRET' in text
    assert 'WEBAPP_URL=https://shop.example/marketplace/' in text

    # Explicit clear removes secret
    save_service_config(
        env_file,
        {},
        clear_keys=['TELEGRAM_BOT_TOKEN'],
        backup_dir=backup_dir,
        apply_to_environ=False,
    )
    assert load_env_file(env_file)['TELEGRAM_BOT_TOKEN'] == ''

    # CRLF injection rejected
    with pytest.raises(ServiceToolsError):
        save_service_config(env_file, {'WEBAPP_URL': 'https://ok\nEVIL=1'}, apply_to_environ=False)

    # read_effective_service_config merges file + env
    monkeypatch.setenv('ROBOKASSA_MERCHANT_LOGIN', 'rk_from_env')
    eff = read_effective_service_config(env_file)
    assert eff['ROBOKASSA_MERCHANT_LOGIN'] == 'rk_from_env'
    assert eff['WEBAPP_URL'] == 'https://shop.example/marketplace/'
    assert len(SERVICE_SECTIONS) == 12
    section_keys = {sec.key for sec in SERVICE_SECTIONS}
    assert 'tbank' in section_keys
    assert 'yandex_delivery' in section_keys


def test_fernet_key_and_encrypted_vault_roundtrip(tmp_path):
    key = generate_fernet_key()
    assert len(base64.urlsafe_b64decode(key)) == 32

    vault_path = tmp_path / 'service-secrets.vault.json'
    cfg = {
        'TELEGRAM_BOT_TOKEN': '123:super-tg-token',
        'YOOMONEY_SECRET_KEY': 'live_super_yk_key',
        'SELLER_CREDENTIALS_ENCRYPTION_KEY': key,
        'WEBAPP_URL': 'https://shop.example/marketplace/',
    }
    save_encrypted_secrets_vault(vault_path, cfg, encryption_key=key, fernet_cls=_FakeFernet)
    raw_text = vault_path.read_text(encoding='utf-8')
    assert 'super-tg-token' not in raw_text
    assert 'live_super_yk_key' not in raw_text
    data = json.loads(raw_text)
    assert data['format'] == 'marketbase-fernet-vault-v1'
    assert data['keys_count'] == 2

    loaded = load_encrypted_secrets_vault(vault_path, encryption_key=key, fernet_cls=_FakeFernet)
    assert loaded == {
        'TELEGRAM_BOT_TOKEN': '123:super-tg-token',
        'YOOMONEY_SECRET_KEY': 'live_super_yk_key',
    }


def test_all_service_checks_offline_and_redacted(demo_django_env):
    del demo_django_env
    cfg = {
        'WEBAPP_URL': 'https://shop.example/marketplace/',
        'MAX_WEBAPP_URL': 'https://shop.example/marketplace/max/',
        'DEBUG': 'false',
        'DJANGO_SECRET_KEY': 'x' * 50,
        'PAYMENT_RETURN_URL': 'https://shop.example/marketplace/orders/',
        'TELEGRAM_BOT_TOKEN': '123456:REALTGSECRET',
        'MAX_BOT_TOKEN': 'max-secret-token',
        'YOOMONEY_SHOP_ID': '12345',
        'YOOMONEY_SECRET_KEY': 'live_yk_secret',
        'YOOKASSA_TAX_MODE': 'npd_manual',
        'ROBOKASSA_MERCHANT_LOGIN': 'myshop',
        'ROBOKASSA_PASSWORD_1': 'rk_pw1_secret',
        'ROBOKASSA_PASSWORD_2': 'rk_pw2_secret',
        'ROBOKASSA_HASH_ALGO': 'sha256',
        'ROBOKASSA_IS_TEST': 'true',
        'PRODAMUS_ENABLED': 'true',
        'PRODAMUS_SHOP_URL': 'https://demo.payform.ru',
        'PRODAMUS_SECRET_KEY': 'prd_secret_key',
        'CDEK_CLIENT_ID': 'cdek_id',
        'CDEK_CLIENT_SECRET': 'cdek_secret',
        'CDEK_TEST': 'true',
        'RUSSIAN_POST_ACCESS_TOKEN': 'rp_tok',
        'RUSSIAN_POST_USER_KEY': 'rp_key',
        'RUSSIAN_POST_FROM_INDEX': '360000',
        'OZON_DELIVERY_CLIENT_ID': 'oz_id',
        'OZON_DELIVERY_CLIENT_SECRET': 'oz_secret',
        'TBANK_TERMINAL_KEY': '1234567890DEMO',
        'TBANK_PASSWORD': 'tb_super_password',
        'TBANK_IS_TEST': 'true',
        'TBANK_MULTICALC_ENABLED': 'true',
        'TBANK_TAXATION': 'usn_income',
        'YANDEX_DELIVERY_TOKEN': 'yd_oauth_secret_token',
        'YANDEX_DELIVERY_SOURCE_STATION_ID': 'station-001',
        'YANDEX_DELIVERY_TEST': 'true',
        'YANDEX_DELIVERY_WEBHOOK_SECRET': 'yd_wh_secret',
        'EMAIL_PROVIDER': 'django',
        'EMAIL_HOST': 'smtp.example.com',
        'EMAIL_PORT': '587',
        'EMAIL_HOST_USER': 'mailer',
        'EMAIL_HOST_PASSWORD': 'smtp_secret_password',
        'EMAIL_USE_TLS': 'true',
    }

    def _fake_get(url, **kwargs):
        del kwargs
        r = MagicMock()
        r.ok = True
        r.status_code = 200
        r.content = b'{"ok": true}'
        if 'api.telegram.org' in url:
            r.json.return_value = {'ok': True, 'result': {'username': 'demo_bot'}}
        elif 'platform-api2.max.ru' in url:
            r.json.return_value = {'username': 'max_demo'}
        elif 'api.yookassa.ru' in url:
            r.json.return_value = {'status': 'enabled', 'test': True}
        else:
            r.json.return_value = {'ok': True}
        return r

    def _fake_post(url, **kwargs):
        del url, kwargs
        r = MagicMock()
        r.ok = True
        r.status_code = 200
        r.content = b'{"access_token": "tok"}'
        r.json.return_value = {'access_token': 'tok'}
        return r

    smtp_cm = MagicMock()
    smtp_cm.__enter__.return_value = smtp_cm
    smtp_cm.__exit__.return_value = False

    with (
        patch('market_base.django_app.service_tools.requests.get', side_effect=_fake_get),
        patch('market_base.django_app.service_tools.requests.post', side_effect=_fake_post),
        patch('market_base.django_app.service_tools.smtplib.SMTP', return_value=smtp_cm),
        patch('market_base.django_app.service_tools.ssl_verify_arg', return_value=True),
    ):
        results = run_all_service_checks(cfg)
        assert results['telegram'].ok is True
        assert results['max'].ok is True
        assert results['yookassa'].ok is True
        assert results['robokassa'].ok is True
        assert results['prodamus'].ok is True
        assert results['cdek'].ok is True
        assert results['russian_post'].ok is True
        assert results['ozon_delivery'].ok is True
        assert results['tbank'].ok is True
        assert results['yandex_delivery'].ok is True
        assert results['email'].ok is True
        assert results['database'].ok is True
        assert results['django_deploy'].ok is True

    # Ensure Telegram error redacts token from exception text
    with patch(
        'market_base.django_app.service_tools.requests.get',
        side_effect=RuntimeError('Connection failed for 123456:REALTGSECRET'),
    ):
        bad_tg = run_service_check('telegram', cfg)
        assert bad_tg.ok is False
        assert 'REALTGSECRET' not in bad_tg.message
        assert '****' in bad_tg.message

    # Russian Post public fallback when tokens absent
    rp_cfg = {'RUSSIAN_POST_FROM_INDEX': '360000'}
    with patch('market_base.django_app.service_tools.requests.get', side_effect=_fake_get):
        rp_res = run_service_check('russian_post', rp_cfg)
        assert rp_res.ok is True
        assert rp_res.status == 'warning'

    # Prodamus skipped when disabled
    assert run_service_check('prodamus', {'PRODAMUS_ENABLED': 'false'}).status == 'skipped'
    # Phase 3 IE/LLC integrations skipped when keys absent
    assert run_service_check('tbank', {}).status == 'skipped'
    assert run_service_check('yandex_delivery', {}).status == 'skipped'
    # Yandex Delivery redacts token on failure
    with patch(
        'market_base.django_app.service_tools.requests.post',
        side_effect=RuntimeError('Denied bearer yd_oauth_secret_token'),
    ):
        bad_yd = run_service_check('yandex_delivery', cfg)
        assert bad_yd.ok is False
        assert 'yd_oauth_secret_token' not in bad_yd.message
        assert '****' in bad_yd.message
    # Console email ok
    assert run_service_check('email', {'EMAIL_PROVIDER': 'console'}).ok is True
    # Unknown check key rejected
    with pytest.raises(ServiceToolsError):
        run_service_check('unknown_service', {})


def test_webhooks_checklist_deploy_steps_and_restart_safety(demo_django_env, tmp_path, monkeypatch):
    del demo_django_env
    urls = build_webhook_urls('https://shop.example/marketplace/')
    assert any('/api/webhooks/payment/robokassa/' in u['url'] for u in urls)
    assert any('/api/webhooks/payment/tbank/' in u['url'] for u in urls)
    assert any('/api/webhooks/delivery/cdek/' in u['url'] for u in urls)
    assert any('/api/webhooks/delivery/yandex_delivery/' in u['url'] for u in urls)
    assert build_webhook_urls('') == []

    # Reject HTTP webhook registration
    bad_wh = register_telegram_webhook(
        {'TELEGRAM_BOT_TOKEN': '123:tok', 'WEBAPP_URL': 'http://localhost:8000/'}
    )
    assert bad_wh.ok is False

    ok_resp = MagicMock(ok=True, status_code=200, content=b'{"ok": true}')
    ok_resp.json.return_value = {'ok': True}
    with patch('market_base.django_app.service_tools.requests.post', return_value=ok_resp) as post_mock:
        ok_wh = register_telegram_webhook(
            {
                'TELEGRAM_BOT_TOKEN': '123:tok',
                'WEBAPP_URL': 'https://shop.example/marketplace/',
                'TELEGRAM_WEBHOOK_SECRET': 'whsec',
            }
        )
        assert ok_wh.ok is True
        assert post_mock.call_args.kwargs['json']['secret_token'] == 'whsec'

    checklist = build_deploy_checklist(
        {
            'DEBUG': 'false',
            'DJANGO_SECRET_KEY': 'a' * 40,
            'WEBAPP_URL': 'https://shop.example/marketplace/',
            'PAYMENT_RETURN_URL': 'https://shop.example/marketplace/orders/',
            'TELEGRAM_BOT_TOKEN': '123:live',
            'ROBOKASSA_MERCHANT_LOGIN': 'shop',
            'ROBOKASSA_PASSWORD_1': 'p1',
            'ROBOKASSA_PASSWORD_2': 'p2',
        }
    )
    assert all(item['ok'] for item in checklist)

    with patch('market_base.django_app.service_tools.call_command') as cmd_mock:
        dep = run_django_deploy_steps(run_migrate=True, run_collectstatic=True)
        assert dep.ok is True
        assert cmd_mock.call_count == 2

    # Priority 1: callback
    called = []
    cb_res = restart_service(restart_callback=lambda: called.append(1) or 'restarted')
    assert cb_res.ok is True and cb_res.status == 'ok' and called == [1]

    # Priority 2: WSGI reload file
    wsgi = tmp_path / 'wsgi.py'
    wsgi.write_text('# wsgi', encoding='utf-8')
    monkeypatch.setenv('MARKETBASE_WSGI_RELOAD_FILE', str(wsgi))
    monkeypatch.delenv('MARKETBASE_SERVICE_RESTART_CMD', raising=False)
    wsgi_res = restart_service()
    assert wsgi_res.ok is True and wsgi_res.status == 'ok'

    # Priority 3: allowlisted command succeeds, disallowed command blocked
    monkeypatch.delenv('MARKETBASE_WSGI_RELOAD_FILE', raising=False)
    monkeypatch.setenv('MARKETBASE_SERVICE_RESTART_CMD', 'rm -rf /')
    blocked = restart_service()
    assert blocked.ok is False and 'белый список' in blocked.message

    monkeypatch.setenv('MARKETBASE_SERVICE_RESTART_CMD', 'systemctl restart artmarket')
    fake_proc = SimpleNamespace(returncode=0, stdout='restarted', stderr='')
    with patch('market_base.django_app.service_tools.subprocess.run', return_value=fake_proc) as run_mock:
        ok_cmd = restart_service()
        assert ok_cmd.ok is True and ok_cmd.status == 'ok'
        assert run_mock.call_args.kwargs['shell'] is False

    # Fallback: instructions
    monkeypatch.delenv('MARKETBASE_SERVICE_RESTART_CMD', raising=False)
    fallback = restart_service()
    assert fallback.status == 'warning'
    assert fallback.commands


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    MIDDLEWARE=[
        'django.middleware.security.SecurityMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.context_processors.auth' if False else 'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
)
def test_service_setup_admin_view_permissions_masking_and_actions(demo_django_env, tmp_path, monkeypatch):
    del demo_django_env
    from django.contrib.auth import get_user_model

    env_path = tmp_path / '.env'
    backup_dir = tmp_path / 'backups'
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(env_path))
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(backup_dir))

    User = get_user_model()
    staff, _ = User.objects.get_or_create(
        username='svc_staff',
        defaults={'is_staff': True, 'is_superuser': False},
    )
    staff.set_password('pw')
    staff.save()
    su, _ = User.objects.get_or_create(
        username='svc_su',
        defaults={'email': 'svc_su@example.com', 'is_staff': True, 'is_superuser': True},
    )
    su.set_password('pw')
    su.save()

    url = reverse('admin:market_base_service_setup')
    assert url == '/admin/service-setup/'

    # Anonymous -> 302 login
    r_anon = Client().get(url)
    assert r_anon.status_code == 302
    assert '/admin/login/' in r_anon['Location']

    # Non-superuser staff -> 403
    sc = Client()
    sc.force_login(staff)
    assert sc.get(url).status_code == 403

    # Superuser index link & page
    c = Client()
    c.force_login(su)
    assert '/admin/service-setup/' in c.get('/admin/').content.decode('utf-8')
    assert c.get(url).status_code == 200

    # Save section with secret: plaintext must NEVER appear in rendered HTML
    secret_tok = '999888:TOP_SECRET_TG_TOKEN_VALUE'
    r_save = c.post(
        url,
        {
            'action': 'save_section',
            'section_key': 'telegram',
            'cfg__MESSENGER_PLATFORM': 'telegram',
            'cfg__TELEGRAM_BOT_TOKEN': secret_tok,
            'cfg__TELEGRAM_BOT_USERNAME': 'my_art_bot',
        },
    )
    assert r_save.status_code == 200
    html = r_save.content.decode('utf-8')
    assert secret_tok not in html
    assert '••••ALUE' in html
    assert load_env_file(env_path)['TELEGRAM_BOT_TOKEN'] == secret_tok

    # Check single with mocked requests
    ok_resp = MagicMock(ok=True, status_code=200, content=b'{"ok": true}')
    ok_resp.json.return_value = {'ok': True, 'result': {'username': 'my_art_bot'}}
    with patch('market_base.django_app.service_tools.requests.get', return_value=ok_resp):
        r_chk = c.post(
            url,
            {
                'action': 'save_and_check',
                'section_key': 'telegram',
                'cfg__MESSENGER_PLATFORM': 'telegram',
                'cfg__TELEGRAM_BOT_TOKEN': '',
                'cfg__TELEGRAM_BOT_USERNAME': 'my_art_bot',
            },
        )
        assert r_chk.status_code == 200
        chk_html = r_chk.content.decode('utf-8')
        assert secret_tok not in chk_html
        assert 'my_art_bot' in chk_html
        assert load_env_file(env_path)['TELEGRAM_BOT_TOKEN'] == secret_tok

    # Masked .env download contains no plaintext secret
    r_dl = c.post(url, {'action': 'download_masked_env'})
    assert r_dl.status_code == 200
    dl_text = r_dl.content.decode('utf-8')
    assert secret_tok not in dl_text
    assert '<СЕКРЕТ>' in dl_text

    # Restart requires explicit confirmation checkbox
    r_warn = c.post(url, {'action': 'restart_service'})
    assert 'Подтвердите перезапуск' in r_warn.content.decode('utf-8')

    r_rst = c.post(url, {'action': 'restart_service', 'confirm_restart': 'on'})
    assert r_rst.status_code == 200

    # Generate Fernet key & verify it is masked
    r_key = c.post(url, {'action': 'generate_encryption_key'})
    assert r_key.status_code == 200
    gen_key = load_env_file(env_path)['SELLER_CREDENTIALS_ENCRYPTION_KEY']
    assert gen_key and gen_key not in r_key.content.decode('utf-8')

    # Save encrypted vault via mocked cryptography.fernet.Fernet
    fake_cryptography = SimpleNamespace(fernet=SimpleNamespace(Fernet=_FakeFernet))
    with patch.dict(
        sys.modules,
        {'cryptography': fake_cryptography, 'cryptography.fernet': fake_cryptography.fernet},
    ):
        r_vault = c.post(url, {'action': 'save_encrypted_vault'})
        assert r_vault.status_code == 200
        vault_file = backup_dir / 'service-secrets.vault.json'
        assert vault_file.is_file()
        assert secret_tok not in vault_file.read_text(encoding='utf-8')

    # CSRF enforced
    csrf_c = Client(enforce_csrf_checks=True)
    csrf_c.force_login(su)
    assert csrf_c.post(url, {'action': 'check_all'}).status_code == 403


def test_root_setup_assistant_launcher_check_only(capsys):
    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / 'setup_assistant.bat').is_file()
    assert (repo_root / 'setup_assistant.sh').is_file()
    assert (repo_root / 'run_setup_assistant.py').is_file()

    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    import run_setup_assistant

    assert run_setup_assistant.build_assistant_url('127.0.0.1', 8092, 'service-setup') == (
        'http://127.0.0.1:8092/admin/service-setup/'
    )
    assert run_setup_assistant.build_assistant_url('127.0.0.1', 8092, 'database-tools') == (
        'http://127.0.0.1:8092/admin/database-tools/'
    )
    args = run_setup_assistant.parse_args(['--port', '8095', '--page', 'database-tools', '--check-only'])
    assert args.port == 8095 and args.page == 'database-tools' and args.check_only is True

    rc = run_setup_assistant.main(['--check-only', '--no-browser'])
    assert rc == 0
    assert 'Check OK' in capsys.readouterr().out
