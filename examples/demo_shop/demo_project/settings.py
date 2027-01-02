import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

_local_data_raw = (
    os.getenv('MARKETBASE_LOCAL_DATA_DIR')
    or os.getenv('ARTMARKET_LOCAL_DATA_DIR')
    or ''
).strip()
LOCAL_DATA_DIR = Path(_local_data_raw).resolve() if _local_data_raw else None
_demo_db_raw = os.getenv('MARKETBASE_DEMO_DB_PATH', '').strip()

if _demo_db_raw:
    _db_path = Path(_demo_db_raw).resolve()
    MARKETBASE_DEMO_MODE = True
elif LOCAL_DATA_DIR is not None:
    _db_path = LOCAL_DATA_DIR / 'db.sqlite3'
    MARKETBASE_DEMO_MODE = False
else:
    _db_path = BASE_DIR / 'db.sqlite3'
    MARKETBASE_DEMO_MODE = False

SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'demo-secret-key-for-reference-only')
DEBUG = True
ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'market_base.django_app',
    'shop',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]

ROOT_URLCONF = 'demo_project.urls'

TEMPLATES = [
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

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': _db_path,
    }
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

STATIC_URL = '/static/'
MEDIA_URL = '/media/'
MEDIA_ROOT = Path(
    os.getenv(
        'MEDIA_ROOT',
        str((LOCAL_DATA_DIR / 'media') if LOCAL_DATA_DIR is not None else (BASE_DIR / 'media')),
    )
)
MARKETBASE_DB_BACKUP_DIR = os.getenv(
    'MARKETBASE_DB_BACKUP_DIR',
    str((LOCAL_DATA_DIR / 'db_backups') if LOCAL_DATA_DIR is not None else (BASE_DIR / 'db_backups')),
)

MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    }
}
