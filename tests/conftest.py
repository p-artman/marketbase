"""Shared pytest fixtures for marketbase unit and Django integration tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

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


@pytest.fixture(scope='session')
def demo_django_env():
    """Configure Django once with demo_shop models, admin URLs, and migrated :memory: SQLite."""
    if str(DEMO_SHOP_ROOT) not in sys.path:
        sys.path.insert(0, str(DEMO_SHOP_ROOT))

    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            SECRET_KEY='test-secret-key-sdd-tdd',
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
            MAILERS={
                'default': {
                    'BACKEND': 'django.core.mail.backends.locmem.EmailBackend',
                }
            },
        )
        django.setup()

    from django.core.management import call_command

    call_command('migrate', verbosity=0)
    from shop import models as shop_models

    return shop_models
