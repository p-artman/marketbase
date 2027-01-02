"""Offline unit tests for pluggable storefront themes and admin theme selector."""

from __future__ import annotations

import pytest
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from market_base.django_app import (
    CLASSIC_THEME,
    DEFAULT_THEME_SLUG,
    SOUL_EDITORIAL_SLUG,
    SOUL_EDITORIAL_THEME,
    ThemeDefinition,
    ThemeRegistry,
    default_theme_registry,
    detect_storefront_channel,
    get_available_themes,
    resolve_storefront_theme,
    resolve_theme_template,
    storefront_theme,
)
from market_base.django_app.service_tools import (
    SERVICE_SECTIONS,
    ServiceToolsError,
    load_env_file,
    save_service_config,
    validate_theme_config_updates,
)

pytestmark = pytest.mark.spec_django_app


def test_theme_definition_validation_and_defaults():
    custom = ThemeDefinition(
        slug=' Warm_Linen-1 ',
        name='Тёплый лён',
        name_en='Warm Linen',
        description='Спокойная льняная тема',
    )
    assert custom.slug == 'warm_linen-1'
    assert custom.body_class == 'theme-warm-linen-1'
    assert custom.html_data_theme == 'warm_linen-1'
    assert custom.description_en == 'Спокойная льняная тема'
    assert custom.miniapp_supported is True

    with pytest.raises(ValueError):
        ThemeDefinition(slug='../etc/passwd', name='Bad', name_en='Bad', description='Bad')
    with pytest.raises(ValueError):
        ThemeDefinition(slug='123invalid', name='Bad', name_en='Bad', description='Bad')


def test_theme_registry_registration_ordering_and_safe_fallback():
    reg = ThemeRegistry([CLASSIC_THEME])
    assert reg.has('classic') is True
    assert reg.has('unknown') is False
    assert reg.has('../secret') is False

    # Unknown / malformed slugs safely fall back to classic
    assert reg.get('missing_theme').slug == DEFAULT_THEME_SLUG
    assert reg.get('../../etc/passwd').slug == DEFAULT_THEME_SLUG
    assert reg.get(None).slug == DEFAULT_THEME_SLUG

    # Register custom theme, reject duplicate without replace=True
    custom = ThemeDefinition(
        slug='nordic_mist',
        name='Северный туман',
        name_en='Nordic Mist',
        description='Минимализм',
        accent_swatches=('#F4F6F8', '#22303C'),
    )
    reg.register(custom)
    with pytest.raises(ValueError):
        reg.register(custom)
    reg.register(custom, replace=True)

    ordered = [t.slug for t in reg.list_themes()]
    assert ordered == ['classic', 'nordic_mist']

    choices = reg.choices(include_inherit_option=True)
    assert choices[0][0] == ''
    assert ('classic', 'Классическая (ArtMarket) (classic)') in choices

    cards = reg.build_preview_cards('/marketplace/')
    assert len(cards) == 2
    assert cards[1]['web_preview_url'] == '/marketplace/?theme=nordic_mist'
    assert cards[1]['miniapp_preview_url'] == '/marketplace/max/?theme=nordic_mist'
    assert cards[1]['telegram_preview_url'] == '/marketplace/?theme=nordic_mist&channel=telegram'

    # Cannot unregister default classic fallback
    with pytest.raises(ValueError):
        reg.unregister('classic')
    reg.unregister('nordic_mist')
    assert reg.has('nordic_mist') is False

    # Built-in default registry includes classic and soul_editorial
    built_in = [t.slug for t in get_available_themes()]
    assert built_in[:2] == [DEFAULT_THEME_SLUG, SOUL_EDITORIAL_SLUG]
    assert default_theme_registry.get(SOUL_EDITORIAL_SLUG) == SOUL_EDITORIAL_THEME


def test_detect_storefront_channel_and_template_resolution():
    rf = RequestFactory()
    assert detect_storefront_channel(None) == 'web'
    assert detect_storefront_channel(rf.get('/marketplace/')) == 'web'
    assert detect_storefront_channel(rf.get('/marketplace/max/')) == 'max'
    assert detect_storefront_channel(rf.get('/marketplace/', HTTP_X_MAX_INIT_DATA='sig=1')) == 'max'
    assert detect_storefront_channel(rf.get('/marketplace/', HTTP_X_TELEGRAM_INIT_DATA='sig=1')) == 'telegram'
    assert detect_storefront_channel(rf.get('/marketplace/?channel=telegram')) == 'telegram'
    assert detect_storefront_channel(rf.get('/marketplace/?channel=max')) == 'max'
    assert detect_storefront_channel(rf.get('/marketplace/?tgWebAppPlatform=ios')) == 'telegram'
    assert detect_storefront_channel(rf.get('/marketplace/', HTTP_REFERER='https://web.max.ru/')) == 'max'
    assert detect_storefront_channel(rf.get('/marketplace/', HTTP_REFERER='https://web.telegram.org/')) == 'telegram'

    # Template candidate ordering
    assert resolve_theme_template('marketplace/marketplace.html', CLASSIC_THEME) == [
        'marketplace/marketplace.html'
    ]
    assert resolve_theme_template('marketplace/marketplace.html', SOUL_EDITORIAL_THEME) == [
        'marketplace/themes/soul_editorial/marketplace.html',
        'marketplace/marketplace.html',
    ]
    assert resolve_theme_template('marketplace/max/home.html', SOUL_EDITORIAL_THEME) == [
        'marketplace/themes/soul_editorial/max/home.html',
        'marketplace/max/home.html',
    ]


@override_settings(STOREFRONT_THEME='classic', MINIAPP_THEME='', STOREFRONT_THEME_PREVIEW_ENABLED=True)
def test_resolve_storefront_theme_channels_preview_and_context_processor():
    rf = RequestFactory()

    # Default classic on web and miniapp
    req_web = rf.get('/marketplace/')
    ctx = storefront_theme(req_web)
    assert ctx['storefront_theme_slug'] == 'classic'
    assert ctx['storefront_channel'] == 'web'
    assert ctx['storefront_is_miniapp'] is False
    assert ctx['storefront_theme_is_preview'] is False
    assert ctx['storefront_base_template'] == 'base.html'

    # Preview valid theme
    req_preview = rf.get('/marketplace/?theme=soul_editorial')
    res_preview = resolve_storefront_theme(req_preview)
    assert res_preview.theme.slug == 'soul_editorial'
    assert res_preview.is_preview is True
    assert res_preview.preview_query_suffix == '?theme=soul_editorial'
    assert res_preview.preview_query_amp == '&theme=soul_editorial'

    # Invalid / traversal preview ignored safely
    res_bad = resolve_storefront_theme(rf.get('/marketplace/?theme=../../etc/passwd'))
    assert res_bad.theme.slug == 'classic'
    assert res_bad.is_preview is False
    assert res_bad.preview_query_suffix == ''

    # Web = soul_editorial, MiniApp inherits soul_editorial when MINIAPP_THEME=''
    with override_settings(STOREFRONT_THEME='soul_editorial', MINIAPP_THEME=''):
        assert resolve_storefront_theme(rf.get('/marketplace/')).theme.slug == 'soul_editorial'
        max_res = resolve_storefront_theme(rf.get('/marketplace/max/'))
        assert max_res.theme.slug == 'soul_editorial'
        assert max_res.is_miniapp is True
        tg_res = resolve_storefront_theme(rf.get('/marketplace/?channel=telegram'))
        assert tg_res.theme.slug == 'soul_editorial'
        assert tg_res.is_miniapp is True

    # Independent override: Web = soul_editorial, MiniApp = classic
    with override_settings(STOREFRONT_THEME='soul_editorial', MINIAPP_THEME='classic'):
        assert resolve_storefront_theme(rf.get('/marketplace/')).theme.slug == 'soul_editorial'
        assert resolve_storefront_theme(rf.get('/marketplace/max/')).theme.slug == 'classic'
        assert resolve_storefront_theme(rf.get('/marketplace/?channel=telegram')).theme.slug == 'classic'

    # Unknown configured themes safely fall back to classic
    with override_settings(STOREFRONT_THEME='nonexistent_theme', MINIAPP_THEME='also_missing'):
        assert resolve_storefront_theme(rf.get('/marketplace/')).theme.slug == 'classic'
        assert resolve_storefront_theme(rf.get('/marketplace/max/')).theme.slug == 'classic'

    # Preview disabled flag
    with override_settings(STOREFRONT_THEME='classic', STOREFRONT_THEME_PREVIEW_ENABLED=False):
        res_no_prev = resolve_storefront_theme(rf.get('/marketplace/?theme=soul_editorial'))
        assert res_no_prev.theme.slug == 'classic'
        assert res_no_prev.is_preview is False


def test_validate_theme_config_updates_and_save_rejects_unknown(tmp_path):
    validate_theme_config_updates({'STOREFRONT_THEME': 'classic', 'MINIAPP_THEME': ''})
    validate_theme_config_updates({'STOREFRONT_THEME': 'soul_editorial', 'MINIAPP_THEME': 'classic'})

    with pytest.raises(ServiceToolsError):
        validate_theme_config_updates({'STOREFRONT_THEME': 'unknown_slug'})
    with pytest.raises(ServiceToolsError):
        validate_theme_config_updates({'MINIAPP_THEME': '../bad'})

    env_file = tmp_path / '.env'
    with pytest.raises(ServiceToolsError):
        save_service_config(env_file, {'STOREFRONT_THEME': 'not_registered'}, apply_to_environ=False)
    assert not env_file.exists()
    assert len(SERVICE_SECTIONS) == 12


@override_settings(
    ROOT_URLCONF='demo_project.urls',
    STOREFRONT_THEME='classic',
    MINIAPP_THEME='',
    MIDDLEWARE=[
        'django.middleware.security.SecurityMiddleware',
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
)
def test_admin_theme_selector_and_preview_links(demo_django_env, tmp_path, monkeypatch):
    del demo_django_env
    from django.contrib.auth import get_user_model

    env_path = tmp_path / '.env'
    backup_dir = tmp_path / 'backups'
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv('MARKETBASE_ENV_FILE', str(env_path))
    monkeypatch.setenv('MARKETBASE_DB_BACKUP_DIR', str(backup_dir))

    User = get_user_model()
    staff, _ = User.objects.get_or_create(
        username='theme_staff',
        defaults={'is_staff': True, 'is_superuser': False},
    )
    staff.set_password('pw')
    staff.save()
    su, _ = User.objects.get_or_create(
        username='theme_su',
        defaults={'email': 'theme_su@example.com', 'is_staff': True, 'is_superuser': True},
    )
    su.set_password('pw')
    su.save()

    svc_url = reverse('admin:market_base_service_setup')
    wiz_url = reverse('admin:market_base_seller_wizard')

    # Non-superuser forbidden
    sc = Client()
    sc.force_login(staff)
    assert sc.get(svc_url).status_code == 403
    assert sc.get(wiz_url).status_code == 403

    # Superuser sees theme selector & preview links on both pages
    c = Client()
    c.force_login(su)
    svc_html = c.get(svc_url).content.decode('utf-8')
    assert 'id="section-storefront-theme"' in svc_html
    assert '?theme=soul_editorial' in svc_html
    assert '?theme=classic' in svc_html
    assert 'Тёплая галерея (SOUL)' in svc_html

    wiz_html = c.get(wiz_url).content.decode('utf-8')
    assert 'Тема оформления витрины' in wiz_html
    assert '#section-storefront-theme' in wiz_html

    # Save valid theme selection persists to .env and updates UI
    r_save = c.post(
        svc_url,
        {
            'action': 'save_storefront_theme',
            'cfg__STOREFRONT_THEME': 'soul_editorial',
            'cfg__MINIAPP_THEME': 'classic',
        },
    )
    assert r_save.status_code == 200
    saved_env = load_env_file(env_path)
    assert saved_env['STOREFRONT_THEME'] == 'soul_editorial'
    assert saved_env['MINIAPP_THEME'] == 'classic'
    assert 'Сайт: soul_editorial' in r_save.content.decode('utf-8')

    # Reject unknown theme slug cleanly
    r_bad = c.post(
        svc_url,
        {
            'action': 'save_storefront_theme',
            'cfg__STOREFRONT_THEME': 'invalid_theme',
            'cfg__MINIAPP_THEME': '',
        },
    )
    assert r_bad.status_code == 200
    assert 'Неизвестная тема витрины' in r_bad.content.decode('utf-8')
    assert load_env_file(env_path)['STOREFRONT_THEME'] == 'soul_editorial'
