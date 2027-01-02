# Подключаемые темы витрины (`market_base.django_app.themes`)

> 🌐 **Языки:** [English](../storefront-themes.md) | **Русский**

В `marketbase` встроен лёгкий движок тем витрины без SQL-запросов и без записи в сессию. Он позволяет безопасно переключать оформление для **сайта**, **Telegram Mini App** и **MAX Mini App**.

## Встроенные темы

| Код (`slug`) | Название | Назначение |
| :--- | :--- | :--- |
| `classic` *(по умолчанию)* | Классическая (ArtMarket) | Полностью сохраняет исходный контрастный дизайн для мгновенного безопасного отката. Не может быть удалена из реестра. |
| `soul_editorial` | Тёплая галерея (SOUL) | Тёплая кремовая палитра (`#F7F3EE`, `#EFE7DE`, `#CBB1AB`, `#8B9474`, `#2B2420`), антиква для заголовков, органические рамки и компактная адаптация для Mini Apps. |

## Основные компоненты

- `ThemeDefinition`: неизменяемый dataclass с валидацией `slug` (`^[a-z][a-z0-9_-]{0,47}$`), названиями, описаниями, `base_template`, `template_prefix`, `css_files`, `js_files`, `body_class` и палитрой.
- `ThemeRegistry`: реестр тем с защитой `classic`, безопасным откатом на `classic` для неизвестных/некорректных слагов и генерацией карточек предпросмотра (`build_preview_cards()`).
- `detect_storefront_channel(request)`: определяет канал (`web`, `telegram`, `max`) по `/marketplace/max`, заголовкам initData, `?channel=`, параметрам `tgWebApp*` и `Referer` без обращений к БД и сессии.
- `resolve_storefront_theme(request)`: учитывает `STOREFRONT_THEME`, опциональный `MINIAPP_THEME` (пустое значение наследует тему сайта) и безопасный live-предпросмотр `?theme=<slug>` при `STOREFRONT_THEME_PREVIEW_ENABLED=True`.
- `resolve_theme_template(base_template, request)`: возвращает `[f'{prefix}/{rel}', base_template]`, чтобы тема переопределяла только нужные шаблоны.
- `storefront_theme(request)`: контекст-процессор Django с переменными `storefront_theme`, `storefront_theme_slug`, `storefront_channel`, `storefront_is_miniapp`, `storefront_base_template`, параметрами предпросмотра и `available_storefront_themes`.

## Конфигурация

```env
STOREFRONT_THEME=classic
# Необязательное переопределение для Telegram / MAX Mini Apps (пусто = как на сайте)
# MINIAPP_THEME=classic
```

В Django `settings.py` подключите `'market_base.django_app.themes.storefront_theme'` в `TEMPLATES[0]['OPTIONS']['context_processors']`.

## Управление в админ-панели

Суперпользователи могут переключать темы и открывать предпросмотр сайта, MAX и Telegram в:
- `/admin/service-setup/#section-storefront-theme` (защищено CSRF, `action=save_storefront_theme`, валидация по `default_theme_registry`, атомарное сохранение в `.env` и мгновенное обновление `django.conf.settings`).
- `/admin/seller-wizard/` (компактная карточка активной темы со ссылками предпросмотра и переходом к настройкам).

## Регистрация собственной темы

```python
from market_base.django_app.themes import ThemeDefinition, default_theme_registry

default_theme_registry.register(
    ThemeDefinition(
        slug='nordic_linen',
        name='Северный лён',
        name_en='Nordic Linen',
        description='Минималистичная светлая витрина.',
        base_template='marketplace/themes/nordic_linen/base.html',
        template_prefix='marketplace/themes/nordic_linen',
        css_files=('marketplace/css/themes/nordic_linen.css',),
        accent_swatches=('#F4F5F6', '#D8DEE4', '#263238'),
    )
)
```
