"""Seller onboarding wizard, live readiness checklist, and safe demo mode engine."""

from __future__ import annotations

import shutil
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.urls import NoReverseMatch, reverse

from market_base.core.tax import PaymentSubjectType, SellerType, TaxRegime, VatRate
from market_base.django_app.db_tools import resolve_backup_dir
from market_base.django_app.service_tools import (
    read_effective_service_config,
    resolve_env_file_path,
)

DEMO_MARKER_TAG = '[ДЕМО-МАСТЕР]'
DEMO_SELLER_INN = '500100732322'
DEMO_PAYMENT_ID = 'demo-wizard-pay-2027-0001'
DEMO_TRACKING_NUMBER = 'DEMO-WIZARD-20270001'
DEMO_USERNAME = 'demo-wizard-seller'
DEMO_TIMESTAMP = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
DEMO_BACKUP_MAX_AGE_DAYS = 14

_SYSTEM_APP_LABELS: frozenset[str] = frozenset(
    {
        'admin',
        'auth',
        'contenttypes',
        'sessions',
        'messages',
        'staticfiles',
        'market_base',
    }
)


@dataclass(frozen=True)
class StoreModels:
    """Discovered concrete Django models for a store built on marketbase."""

    seller: Any = None
    seller_profile: Any = None
    warehouse: Any = None
    warehouse_carrier: Any = None
    category: Any = None
    product: Any = None
    order: Any = None
    order_item: Any = None
    order_payment: Any = None
    npd_record: Any = None
    sub_order: Any = None
    shipment_record: Any = None


@dataclass(frozen=True)
class ReadinessCheckItem:
    """Single live readiness check item displayed in the Onboarding Wizard."""

    key: str
    title: str
    status: str  # ok | warn | missing
    summary: str
    hint: str
    action_label: str
    action_url: str

    @property
    def ok(self) -> bool:
        return self.status == 'ok'


@dataclass(frozen=True)
class StoreReadinessReport:
    """Aggregate live store readiness status and progress bar values."""

    items: list[ReadinessCheckItem] = field(default_factory=list)
    completed_count: int = 0
    total_count: int = 0
    percent: int = 0


@dataclass(frozen=True)
class DemoInventory:
    """Current inventory of safe tagged [ДЕМО-МАСТЕР] records in the database."""

    sellers: int = 0
    seller_profiles: int = 0
    warehouses: int = 0
    categories: int = 0
    products: int = 0
    orders: int = 0
    npd_records: int = 0
    total: int = 0
    is_loaded: bool = False
    preview_items: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class DemoActionResult:
    """Outcome of loading or safely removing tagged demo records."""

    ok: bool
    action: str  # load | clear
    counts: dict[str, int] = field(default_factory=dict)
    skipped_protected: int = 0
    message: str = ''


def _model_field_names(model: Any) -> set[str]:
    if model is None:
        return set()
    return {f.name for f in model._meta.get_fields()}


def _is_truthy(val: Any) -> bool:
    return str(val or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _safe_reverse(view_name: str, *, args: Optional[Iterable[Any]] = None) -> str:
    try:
        return reverse(view_name, args=list(args) if args is not None else None)
    except NoReverseMatch:
        return ''


def _admin_url_pair(model: Any, admin_site_name: str) -> tuple[str, str]:
    if model is None:
        return '', ''
    meta = model._meta
    list_url = _safe_reverse(f'{admin_site_name}:{meta.app_label}_{meta.model_name}_changelist')
    add_url = _safe_reverse(f'{admin_site_name}:{meta.app_label}_{meta.model_name}_add')
    return list_url, add_url


def _admin_change_url(model: Any, pk: Any, admin_site_name: str) -> str:
    if model is None or pk is None:
        return ''
    meta = model._meta
    return _safe_reverse(
        f'{admin_site_name}:{meta.app_label}_{meta.model_name}_change',
        args=[pk],
    )


def discover_store_models() -> StoreModels:
    """Discover concrete store models in installed Django apps (supports artmarket & demo_shop)."""
    from market_base.django_app.models import (
        AbstractCategory,
        AbstractNpdIncomeRecord,
        AbstractOrder,
        AbstractOrderItem,
        AbstractOrderPayment,
        AbstractProduct,
        AbstractSeller,
        AbstractShipmentRecord,
        AbstractSubOrder,
        AbstractWarehouse,
    )

    candidates = [
        m
        for m in apps.get_models()
        if not m._meta.abstract and m._meta.app_label not in _SYSTEM_APP_LABELS
    ]

    def _find(base_cls: Any, name_fallback: str) -> Any:
        if base_cls is not None:
            for model in candidates:
                if issubclass(model, base_cls):
                    return model
        for model in candidates:
            if model.__name__ == name_fallback:
                return model
        return None

    return StoreModels(
        seller=_find(AbstractSeller, 'Seller'),
        seller_profile=_find(None, 'SellerProfile'),
        warehouse=_find(AbstractWarehouse, 'Warehouse'),
        warehouse_carrier=_find(None, 'WarehouseCarrierConfig'),
        category=_find(AbstractCategory, 'Category'),
        product=_find(AbstractProduct, 'Product'),
        order=_find(AbstractOrder, 'Order'),
        order_item=_find(AbstractOrderItem, 'OrderItem'),
        order_payment=_find(AbstractOrderPayment, 'OrderPayment'),
        npd_record=_find(AbstractNpdIncomeRecord, 'NpdIncomeRecord'),
        sub_order=_find(AbstractSubOrder, 'SubOrder'),
        shipment_record=_find(AbstractShipmentRecord, 'ShipmentRecord'),
    )


def build_admin_links(
    admin_site_name: str = 'admin',
    *,
    storefront_url: str = '',
    store_models: Optional[StoreModels] = None,
) -> dict[str, str]:
    """Build safe reverse-resolved Django Admin and Tools Hub links."""
    models = store_models or discover_store_models()
    wizard_url = _safe_reverse(f'{admin_site_name}:market_base_seller_wizard')
    service_url = _safe_reverse(f'{admin_site_name}:market_base_service_setup')
    db_url = _safe_reverse(f'{admin_site_name}:market_base_db_manager')
    index_url = _safe_reverse(f'{admin_site_name}:index')

    seller_list, seller_add = _admin_url_pair(models.seller, admin_site_name)
    profile_list, profile_add = _admin_url_pair(models.seller_profile, admin_site_name)
    wh_list, wh_add = _admin_url_pair(models.warehouse, admin_site_name)
    cat_list, cat_add = _admin_url_pair(models.category, admin_site_name)
    prod_list, prod_add = _admin_url_pair(models.product, admin_site_name)
    order_list, _ = _admin_url_pair(models.order, admin_site_name)
    npd_list, _ = _admin_url_pair(models.npd_record, admin_site_name)
    seller_requests_url = _safe_reverse(f'{admin_site_name}:marketplace_selleraccountrequest_changelist')

    return {
        'admin_index': index_url or '/admin/',
        'seller_wizard': wizard_url or '/admin/seller-wizard/',
        'demo_mode': f'{wizard_url}?tab=demo' if wizard_url else '/admin/seller-wizard/?tab=demo',
        'service_setup': service_url or '/admin/service-setup/',
        'database_tools': db_url or '/admin/database-tools/',
        'storefront': (storefront_url or '').strip(),
        'seller_requests': seller_requests_url,
        'seller_list': seller_list,
        'seller_add': seller_add,
        'profile_list': profile_list,
        'profile_add': profile_add,
        'warehouse_list': wh_list,
        'warehouse_add': wh_add,
        'category_list': cat_list,
        'category_add': cat_add,
        'product_list': prod_list,
        'product_add': prod_add,
        'order_list': order_list,
        'npd_list': npd_list,
    }


def _find_recent_backup(backup_dir: Optional[str | Path]) -> Optional[tuple[Path, float]]:
    """Return the newest .json/.sqlite3 backup file and its age in days, if present."""
    if backup_dir is None:
        return None
    resolved = resolve_backup_dir(backup_dir)
    if not resolved.is_dir():
        return None
    now_ts = time.time()
    best: Optional[tuple[float, Path]] = None
    try:
        for item in resolved.iterdir():
            if item.is_file() and item.suffix.lower() in {'.json', '.sqlite3'}:
                mtime = item.stat().st_mtime
                if best is None or mtime > best[0]:
                    best = (mtime, item)
    except OSError:
        return None
    if best is None:
        return None
    age_days = max(0.0, (now_ts - best[0]) / 86400.0)
    return best[1], age_days


def _configured_payment_providers(config: Mapping[str, str]) -> list[str]:
    names: list[str] = []
    if (config.get('YOOMONEY_SHOP_ID') or '').strip() and (config.get('YOOMONEY_SECRET_KEY') or '').strip():
        names.append('ЮKassa')
    if (config.get('ROBOKASSA_MERCHANT_LOGIN') or '').strip() and (config.get('ROBOKASSA_PASSWORD_1') or '').strip():
        names.append('Robokassa')
    if (config.get('TBANK_TERMINAL_KEY') or '').strip() and (config.get('TBANK_PASSWORD') or '').strip():
        names.append('Т-Касса')
    if (
        _is_truthy(config.get('PRODAMUS_ENABLED'))
        and (config.get('PRODAMUS_SHOP_URL') or '').strip()
        and (config.get('PRODAMUS_SECRET_KEY') or '').strip()
    ):
        names.append('Prodamus')
    return names


def _configured_delivery_providers(config: Mapping[str, str]) -> list[str]:
    names: list[str] = []
    if (config.get('CDEK_CLIENT_ID') or '').strip() and (config.get('CDEK_CLIENT_SECRET') or '').strip():
        names.append('СДЭК')
    if (
        ((config.get('RUSSIAN_POST_ACCESS_TOKEN') or '').strip() and (config.get('RUSSIAN_POST_USER_KEY') or '').strip())
        or (config.get('RUSSIAN_POST_FROM_INDEX') or '').strip()
    ):
        names.append('Почта России')
    if (
        (config.get('OZON_DELIVERY_CLIENT_ID') or '').strip()
        and (config.get('OZON_DELIVERY_CLIENT_SECRET') or '').strip()
    ):
        names.append('Ozon Доставка')
    if (config.get('YANDEX_DELIVERY_TOKEN') or '').strip():
        names.append('Яндекс Доставка')
    return names


def evaluate_store_readiness(
    *,
    env_file_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    admin_site_name: str = 'admin',
    storefront_url: str = '',
    config_override: Optional[Mapping[str, str]] = None,
    store_models: Optional[StoreModels] = None,
) -> StoreReadinessReport:
    """Inspect real DB tables, effective env configuration, and recent backups."""
    models = store_models or discover_store_models()
    links = build_admin_links(
        admin_site_name,
        storefront_url=storefront_url,
        store_models=models,
    )
    if config_override is not None:
        config = dict(config_override)
    else:
        resolved_env = resolve_env_file_path(env_file_path)
        config = read_effective_service_config(resolved_env)

    items: list[ReadinessCheckItem] = []

    # 1. Seller & tax requisites
    seller_ok = False
    seller_summary = 'Продавец ещё не добавлен.'
    seller_status = 'missing'
    if models.seller is not None:
        s_fields = _model_field_names(models.seller)
        qs = models.seller.objects.all()
        if 'is_active' in s_fields:
            qs = qs.filter(is_active=True)
        valid_count = 0
        for obj in qs:
            if (getattr(obj, 'name', '') or '').strip() and (getattr(obj, 'inn', '') or '').strip():
                valid_count += 1
        profile_count = models.seller_profile.objects.count() if models.seller_profile is not None else 0
        if valid_count >= 1:
            seller_ok = True
            seller_status = 'ok'
            extra = f', профилей мастерских: {profile_count}' if models.seller_profile is not None else ''
            seller_summary = f'Активных продавцов с ИНН: {valid_count}{extra}.'
        elif models.seller.objects.exists():
            seller_status = 'warn'
            seller_summary = 'Есть продавец, но не заполнены имя/ИНН или он отключён.'
    items.append(
        ReadinessCheckItem(
            key='seller',
            title='Продавец и налоговый режим',
            status=seller_status,
            summary=seller_summary,
            hint='Укажите ФИО/название, ИНН и налоговый режим (НПД, УСН или ОСН).',
            action_label='Открыть' if seller_ok else 'Добавить продавца',
            action_url=(links['seller_list'] if seller_ok else (links['seller_add'] or links['seller_list'])),
        )
    )

    # 2. Warehouse & dispatch point
    wh_status = 'missing'
    wh_summary = 'Склад отправки не создан.'
    wh_ok = False
    if models.warehouse is not None:
        w_fields = _model_field_names(models.warehouse)
        qs = models.warehouse.objects.all()
        if 'is_active' in w_fields:
            qs = qs.filter(is_active=True)
        wh_count = qs.count()
        if wh_count >= 1:
            has_city = any((getattr(w, 'city', '') or '').strip() for w in qs)
            has_pvz = any((getattr(w, 'pvz_code', '') or '').strip() for w in qs)
            carrier_cnt = (
                models.warehouse_carrier.objects.filter(is_active=True).count()
                if models.warehouse_carrier is not None
                else 0
            )
            if has_city and (has_pvz or carrier_cnt > 0 or models.warehouse_carrier is None):
                wh_status = 'ok'
                wh_ok = True
                wh_summary = f'Активных складов: {wh_count}' + (
                    f', точек сдачи: {carrier_cnt}.' if models.warehouse_carrier is not None else '.'
                )
            else:
                wh_status = 'warn'
                wh_summary = f'Складов: {wh_count}, но не указан код ПВЗ сдачи или служба доставки.'
    items.append(
        ReadinessCheckItem(
            key='warehouse',
            title='Пункты отправки (ПВЗ)',
            status=wh_status,
            summary=wh_summary,
            hint='Добавьте город отправки, индекс и код ПВЗ, куда вы сдаёте посылки (отдельно от будущих «Складов отгрузки» с учётом остатков).',
            action_label='Открыть' if wh_ok else 'Добавить ПВЗ',
            action_url=(links['warehouse_list'] if wh_ok else (links['warehouse_add'] or links['warehouse_list'])),
        )
    )

    # 3. Categories
    cat_count = models.category.objects.count() if models.category is not None else 0
    cat_ok = cat_count >= 1
    items.append(
        ReadinessCheckItem(
            key='category',
            title='Категории каталога',
            status='ok' if cat_ok else 'missing',
            summary=f'Создано категорий: {cat_count}.' if cat_ok else 'Категории ещё не созданы.',
            hint='Создайте хотя бы одну категорию (например, «Украшения» или «Керамика»).',
            action_label='Открыть' if cat_ok else 'Создать категорию',
            action_url=(links['category_list'] if cat_ok else (links['category_add'] or links['category_list'])),
        )
    )

    # 4. Products (with photo warning if image field exists)
    prod_status = 'missing'
    prod_summary = 'Активных товаров с ценой пока нет.'
    prod_hint = 'Добавьте товар с названием, ценой, весом, габаритами и фото.'
    prod_ok = False
    if models.product is not None:
        p_fields = _model_field_names(models.product)
        qs = models.product.objects.all()
        if 'is_active' in p_fields:
            qs = qs.filter(is_active=True)
        priced = [p for p in qs if (getattr(p, 'price', None) or Decimal('0')) > 0]
        if priced:
            if 'image' in p_fields:
                with_photo = sum(
                    1 for p in priced if bool(getattr(getattr(p, 'image', None), 'name', ''))
                )
                if with_photo >= 1:
                    prod_status = 'ok'
                    prod_ok = True
                    prod_summary = f'Активных товаров с ценой: {len(priced)} (с фото: {with_photo}).'
                else:
                    prod_status = 'warn'
                    prod_summary = f'Активных товаров: {len(priced)}, но пока ни у одного нет фото.'
                    prod_hint = 'Загрузите хотя бы одно фото товара, чтобы витрина выглядела аккуратно.'
            else:
                prod_status = 'ok'
                prod_ok = True
                prod_summary = f'Активных товаров с ценой: {len(priced)}.'
    items.append(
        ReadinessCheckItem(
            key='product',
            title='Товары, цены и фотографии',
            status=prod_status,
            summary=prod_summary,
            hint=prod_hint,
            action_label='Открыть каталог' if prod_ok else 'Добавить товар',
            action_url=(links['product_list'] if prod_ok else (links['product_add'] or links['product_list'])),
        )
    )

    # 5. Payment gateway config
    pay_providers = _configured_payment_providers(config)
    pay_ok = bool(pay_providers)
    items.append(
        ReadinessCheckItem(
            key='payment',
            title='Оплата (ЮKassa / Robokassa / Т-Касса)',
            status='ok' if pay_ok else 'missing',
            summary=(
                f'Настроены шлюзы: {", ".join(pay_providers)}.'
                if pay_ok
                else 'Ни один платёжный шлюз пока не настроен.'
            ),
            hint='Заполните ключи ЮKassa, Robokassa, Т-Кассы или Prodamus во вкладке «Настройка сервисов».',
            action_label='Проверить' if pay_ok else 'Настроить оплату',
            action_url=f"{links['service_setup']}#section-yookassa",
        )
    )

    # 6. Delivery provider config
    deliv_providers = _configured_delivery_providers(config)
    deliv_ok = bool(deliv_providers)
    items.append(
        ReadinessCheckItem(
            key='delivery',
            title='Доставка (СДЭК / Почта РФ / Ozon / Яндекс)',
            status='ok' if deliv_ok else 'missing',
            summary=(
                f'Настроены службы: {", ".join(deliv_providers)}.'
                if deliv_ok
                else 'Ключи или индекс службы доставки ещё не заданы.'
            ),
            hint='Настройте СДЭК, Почту России, Ozon Доставку или Яндекс Доставку во вкладке «Настройка сервисов».',
            action_label='Проверить' if deliv_ok else 'Настроить доставку',
            action_url=f"{links['service_setup']}#section-cdek",
        )
    )

    # 7. Recent backup file
    recent_bk = _find_recent_backup(backup_dir)
    if recent_bk is not None and recent_bk[1] <= DEMO_BACKUP_MAX_AGE_DAYS:
        bk_status = 'ok'
        bk_summary = f'Свежая копия: {recent_bk[0].name} ({recent_bk[1]:.1f} дн. назад).'
    elif recent_bk is not None:
        bk_status = 'warn'
        bk_summary = f'Последняя копия устарела: {recent_bk[0].name} ({recent_bk[1]:.0f} дн. назад).'
    else:
        bk_status = 'missing'
        bk_summary = 'Резервная копия ещё не создавалась.'
    items.append(
        ReadinessCheckItem(
            key='backup',
            title='Резервная копия базы данных',
            status=bk_status,
            summary=bk_summary,
            hint='Сохраните JSON-снимок или копию SQLite во вкладке «База данных и перенос».',
            action_label='Открыть' if bk_status == 'ok' else 'Создать копию',
            action_url=links['database_tools'],
        )
    )

    completed = sum(1 for item in items if item.ok)
    total = len(items)
    percent = round((completed / total) * 100) if total else 0
    return StoreReadinessReport(
        items=items,
        completed_count=completed,
        total_count=total,
        percent=percent,
    )


def build_architecture_chain(links: Mapping[str, str]) -> list[dict[str, str]]:
    """Build the 8-step plain-Russian visual guide explaining how store entities connect."""
    return [
        {
            'step': '1',
            'title': 'Продавец и налоги',
            'desc': 'НПД / ИП / ООО, ИНН и режим чеков',
            'url': links.get('seller_list') or links.get('admin_index', '/admin/'),
        },
        {
            'step': '2',
            'title': 'Пункты отправки (ПВЗ)',
            'desc': 'Город, индекс и ПВЗ сдачи посылок (отдельно от складов хранения)',
            'url': links.get('warehouse_list') or links.get('admin_index', '/admin/'),
        },
        {
            'step': '3',
            'title': 'Категории каталога',
            'desc': 'Разделы витрины и габариты по умолчанию',
            'url': links.get('category_list') or links.get('admin_index', '/admin/'),
        },
        {
            'step': '4',
            'title': 'Товары',
            'desc': 'Фото, описание, цена, остаток и вес',
            'url': links.get('product_list') or links.get('admin_index', '/admin/'),
        },
        {
            'step': '5',
            'title': 'Витрина',
            'desc': 'Сайт, Telegram Mini App и MAX',
            'url': links.get('storefront') or links.get('product_list') or links.get('admin_index', '/admin/'),
        },
        {
            'step': '6',
            'title': 'Оплата',
            'desc': 'ЮKassa, Robokassa, Т-Касса, Prodamus',
            'url': f"{links.get('service_setup', '/admin/service-setup/')}#section-yookassa",
        },
        {
            'step': '7',
            'title': 'Доставка',
            'desc': 'СДЭК, Почта РФ, Ozon, Яндекс',
            'url': f"{links.get('service_setup', '/admin/service-setup/')}#section-cdek",
        },
        {
            'step': '8',
            'title': 'Заказы и чеки',
            'desc': 'Учёт заказов, треки и чеки НПД / 54-ФЗ',
            'url': links.get('order_list') or links.get('npd_list') or links.get('admin_index', '/admin/'),
        },
    ]


def build_onboarding_cards(
    links: Mapping[str, str],
    readiness: StoreReadinessReport,
) -> list[dict[str, Any]]:
    """Build step-by-step plain-Russian cards answering where/how to enter data and publish products."""
    status_by_key = {item.key: item for item in readiness.items}
    return [
        {
            'number': 'Шаг 1',
            'title': 'Продавец и налоговый режим',
            'where': 'Раздел «Продавцы» в админке',
            'description': (
                'Создайте карточку продавца: выберите статус (самозанятый НПД, ИП или ООО), '
                'укажите реальный ИНН и почту для уведомлений. Без продавца нельзя корректно '
                'определить налоговый режим и сформировать чек.'
            ),
            'tip': 'Если вы только запускаетесь как самозанятый, достаточно одного продавца на режиме НПД (422-ФЗ).',
            'status': status_by_key.get('seller'),
            'primary_label': 'Добавить продавца',
            'primary_url': links.get('seller_add') or links.get('seller_list', ''),
            'secondary_label': 'Профиль мастерской' if links.get('profile_list') else 'Все продавцы',
            'secondary_url': links.get('profile_list') or links.get('seller_list', ''),
        },
        {
            'number': 'Шаг 2',
            'title': 'Пункты отправки (ПВЗ)',
            'where': 'Раздел «Пункты отправки (ПВЗ)»',
            'description': (
                'Укажите город, адрес, почтовый индекс и код ПВЗ, куда вы относите посылки '
                '(например, NLCH9 для СДЭК). От этих данных автоматически рассчитываются тарифы доставки для покупателя. '
                'Раздел «Склады отгрузки» зарезервирован для будущего учёта остатков по складам хранения.'
            ),
            'tip': 'Покупатель НЕ видит адрес вашего пункта отправки — он используется только для расчёта цены и сроков доставки.',
            'status': status_by_key.get('warehouse'),
            'primary_label': 'Добавить ПВЗ',
            'primary_url': links.get('warehouse_add') or links.get('warehouse_list', ''),
            'secondary_label': 'Все ПВЗ',
            'secondary_url': links.get('warehouse_list', ''),
        },
        {
            'number': 'Шаг 3',
            'title': 'Категории каталога',
            'where': 'Раздел «Категории»',
            'description': (
                'Разделите ассортимент на понятные разделы («Украшения», «Керамика», «Подарки»). '
                'Можно сразу задать габариты коробки по умолчанию — они подставятся в товары автоматически.'
            ),
            'tip': 'Лучше начинать с 3–5 простых категорий, чтобы покупателям было удобно искать товары с телефона.',
            'status': status_by_key.get('category'),
            'primary_label': 'Создать категорию',
            'primary_url': links.get('category_add') or links.get('category_list', ''),
            'secondary_label': 'Все категории',
            'secondary_url': links.get('category_list', ''),
        },
        {
            'number': 'Шаг 4',
            'title': 'Товары: куда выкладывать и что заполнить',
            'where': 'Раздел «Товары» → попадает сразу на Сайт, в Telegram и MAX',
            'description': (
                'Вы добавляете товар в одном месте (в админке), загружаете фото, цену, остаток, вес в граммах '
                'и габариты упаковки. После сохранения и галочки «Активен» карточка автоматически появляется '
                'на витрине сайта и в мини-приложениях Telegram / MAX.'
            ),
            'tip': 'Используйте чёткие квадратные фото и реальный вес вместе с коробкой — это защитит от доплат в ПВЗ.',
            'status': status_by_key.get('product'),
            'primary_label': 'Добавить товар',
            'primary_url': links.get('product_add') or links.get('product_list', ''),
            'secondary_label': 'Открыть витрину' if links.get('storefront') else 'Список товаров',
            'secondary_url': links.get('storefront') or links.get('product_list', ''),
        },
        {
            'number': 'Шаг 5',
            'title': 'Приём оплаты и службы доставки',
            'where': 'Вкладка «3. Настройка сервисов»',
            'description': (
                'Подключите ключи эквайринга (ЮKassa, Robokassa, Т-Касса или Prodamus) и доставки '
                '(СДЭК, Почта России, Ozon Доставка, Яндекс Доставка). Все секреты сохраняются в .env и скрываются в интерфейсе.'
            ),
            'tip': 'Перед запуском нажмите кнопку «Проверить все сервисы», чтобы убедиться, что ключи и токены рабочие.',
            'status': status_by_key.get('payment'),
            'primary_label': 'Настроить оплату',
            'primary_url': f"{links.get('service_setup', '/admin/service-setup/')}#section-yookassa",
            'secondary_label': 'Настроить доставку',
            'secondary_url': f"{links.get('service_setup', '/admin/service-setup/')}#section-cdek",
        },
        {
            'number': 'Шаг 6',
            'title': 'Заказы, чеки и резервные копии',
            'where': 'Разделы «Заказы», «Записи НПД» и вкладка «4. База данных»',
            'description': (
                'Все оплаченные заказы, трек-номера и задачи на регистрацию чеков НПД («Мой налог») '
                'или 54-ФЗ появляются здесь. Регулярно сохраняйте резервную копию перед крупными изменениями.'
            ),
            'tip': 'Хотите сначала потренироваться без риска? Перейдите во вкладку «2. Демо-режим (примеры)».',
            'status': status_by_key.get('backup'),
            'primary_label': 'Открыть заказы',
            'primary_url': links.get('order_list') or links.get('admin_index', '/admin/'),
            'secondary_label': 'Резервные копии',
            'secondary_url': links.get('database_tools', '/admin/database-tools/'),
        },
    ]


def build_demo_walkthrough_steps(links: Mapping[str, str]) -> list[dict[str, str]]:
    """Return a 6-step plain-Russian interactive walkthrough for safe demo mode."""
    return [
        {
            'step': '1',
            'title': 'Учебный продавец (НПД)',
            'body': 'Создаётся отдельный продавец «[ДЕМО-МАСТЕР] Учебный продавец» с тестовым ИНН. Ваш основной продавец по умолчанию не меняется.',
            'url': links.get('seller_list', ''),
            'link_label': 'Посмотреть продавцов',
        },
        {
            'step': '2',
            'title': 'Учебный склад отправки',
            'body': 'Появляется склад в Москве с кодом ПВЗ DEMO-MSK1, чтобы показать, как к товару привязывается точка отгрузки.',
            'url': links.get('warehouse_list', ''),
            'link_label': 'Посмотреть склады',
        },
        {
            'step': '3',
            'title': '2 учебные категории',
            'body': 'Создаются категории «[ДЕМО-МАСТЕР] Авторские украшения» и «[ДЕМО-МАСТЕР] Интерьер и керамика».',
            'url': links.get('category_list', ''),
            'link_label': 'Посмотреть категории',
        },
        {
            'step': '4',
            'title': '3 примера товаров с ценами и габаритами',
            'body': 'Откройте любой учебный товар и посмотрите, как заполнены описание, цена, вес в граммах, размеры упаковки и фото.',
            'url': links.get('product_list', ''),
            'link_label': 'Посмотреть товары',
        },
        {
            'step': '5',
            'title': 'Пример оплаченного заказа и чека НПД',
            'body': 'Создаётся заказ-пример со статусом «Оплачен», трек-номером DEMO-WIZARD-20270001 и задачей в очереди НПД.',
            'url': links.get('order_list', ''),
            'link_label': 'Посмотреть заказы',
        },
        {
            'step': '6',
            'title': 'Проверьте витрину и потом уберите примеры',
            'body': 'Откройте витрину, чтобы увидеть карточки глазами покупателя. Когда закончите — нажмите «Убрать только демо-примеры»: ваши реальные записи останутся нетронутыми.',
            'url': links.get('storefront') or links.get('product_list', ''),
            'link_label': 'Открыть витрину' if links.get('storefront') else 'К каталогу',
        },
    ]


def _copy_wizard_demo_image(filename: str) -> str:
    """Copy a tracked static demo photo (if available) under a distinct demo_wizard_ name."""
    base_dir = getattr(settings, 'BASE_DIR', None)
    media_root = getattr(settings, 'MEDIA_ROOT', None)
    if not base_dir or not media_root:
        return ''
    src = Path(base_dir) / 'static' / 'marketplace' / 'images' / 'demo' / filename
    if not src.is_file():
        return ''
    dest_dir = Path(media_root) / 'products'
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f'demo_wizard_{filename}'
    dest = dest_dir / dest_name
    if not dest.exists():
        shutil.copy2(src, dest)
    return f'products/{dest_name}'


def _demo_orders_qs(order_model: Any):
    if order_model is None:
        return None
    fields = _model_field_names(order_model)
    q = Q()
    if 'payment_id' in fields:
        q |= Q(payment_id=DEMO_PAYMENT_ID)
    if 'customer_name' in fields:
        q |= Q(customer_name__startswith=DEMO_MARKER_TAG)
    if not q:
        return order_model.objects.none()
    return order_model.objects.filter(q)


def inspect_safe_demo_records(
    *,
    admin_site_name: str = 'admin',
    store_models: Optional[StoreModels] = None,
) -> DemoInventory:
    """Count and preview only records tagged with [ДЕМО-МАСТЕР] / demo-wizard IDs."""
    models = store_models or discover_store_models()
    sellers_qs = (
        models.seller.objects.filter(Q(inn=DEMO_SELLER_INN) | Q(name__startswith=DEMO_MARKER_TAG))
        if models.seller is not None
        else None
    )
    profiles_qs = (
        models.seller_profile.objects.filter(shop_name__startswith=DEMO_MARKER_TAG)
        if models.seller_profile is not None
        else None
    )
    warehouses_qs = (
        models.warehouse.objects.filter(name__startswith=DEMO_MARKER_TAG)
        if models.warehouse is not None
        else None
    )
    categories_qs = (
        models.category.objects.filter(name__startswith=DEMO_MARKER_TAG)
        if models.category is not None
        else None
    )
    products_qs = (
        models.product.objects.filter(name__startswith=DEMO_MARKER_TAG)
        if models.product is not None
        else None
    )
    orders_qs = _demo_orders_qs(models.order)
    npd_qs = (
        models.npd_record.objects.filter(
            Q(payment_id=DEMO_PAYMENT_ID)
            | Q(seller_inn=DEMO_SELLER_INN)
            | Q(service_name__startswith=DEMO_MARKER_TAG)
        )
        if models.npd_record is not None
        else None
    )

    sellers_cnt = sellers_qs.count() if sellers_qs is not None else 0
    profiles_cnt = profiles_qs.count() if profiles_qs is not None else 0
    wh_cnt = warehouses_qs.count() if warehouses_qs is not None else 0
    cat_cnt = categories_qs.count() if categories_qs is not None else 0
    prod_cnt = products_qs.count() if products_qs is not None else 0
    ord_cnt = orders_qs.count() if orders_qs is not None else 0
    npd_cnt = npd_qs.count() if npd_qs is not None else 0
    total = sellers_cnt + profiles_cnt + wh_cnt + cat_cnt + prod_cnt + ord_cnt + npd_cnt

    preview: list[dict[str, str]] = []
    if sellers_qs is not None:
        for obj in sellers_qs[:3]:
            preview.append(
                {
                    'kind': 'Продавец',
                    'label': str(obj),
                    'url': _admin_change_url(models.seller, obj.pk, admin_site_name),
                }
            )
    if warehouses_qs is not None:
        for obj in warehouses_qs[:2]:
            preview.append(
                {
                    'kind': 'Склад',
                    'label': str(obj),
                    'url': _admin_change_url(models.warehouse, obj.pk, admin_site_name),
                }
            )
    if categories_qs is not None:
        for obj in categories_qs[:3]:
            preview.append(
                {
                    'kind': 'Категория',
                    'label': str(obj),
                    'url': _admin_change_url(models.category, obj.pk, admin_site_name),
                }
            )
    if products_qs is not None:
        for obj in products_qs[:5]:
            preview.append(
                {
                    'kind': 'Товар',
                    'label': str(obj),
                    'url': _admin_change_url(models.product, obj.pk, admin_site_name),
                }
            )
    if orders_qs is not None:
        for obj in orders_qs[:3]:
            preview.append(
                {
                    'kind': 'Заказ',
                    'label': str(obj),
                    'url': _admin_change_url(models.order, obj.pk, admin_site_name),
                }
            )

    return DemoInventory(
        sellers=sellers_cnt,
        seller_profiles=profiles_cnt,
        warehouses=wh_cnt,
        categories=cat_cnt,
        products=prod_cnt,
        orders=ord_cnt,
        npd_records=npd_cnt,
        total=total,
        is_loaded=total > 0,
        preview_items=preview,
    )


def seed_safe_demo_records(
    *,
    store_models: Optional[StoreModels] = None,
) -> DemoActionResult:
    """Idempotently load isolated [ДЕМО-МАСТЕР] sample records without touching real data."""
    models = store_models or discover_store_models()
    if models.seller is None or models.category is None or models.product is None:
        return DemoActionResult(
            ok=False,
            action='load',
            message='В проекте не найдены обязательные модели магазина (Seller / Category / Product).',
        )

    counts: dict[str, int] = {
        'sellers': 0,
        'warehouses': 0,
        'categories': 0,
        'products': 0,
        'orders': 0,
        'npd_records': 0,
    }

    with transaction.atomic():
        demo_profile = None
        if models.seller_profile is not None:
            User = get_user_model()
            user_defaults: dict[str, Any] = {'email': 'demo-wizard@example.invalid'}
            u_fields = _model_field_names(User)
            if 'first_name' in u_fields:
                user_defaults['first_name'] = 'Демо'
            if 'last_name' in u_fields:
                user_defaults['last_name'] = 'Мастер'
            if 'is_staff' in u_fields:
                user_defaults['is_staff'] = False
            demo_user, _ = User.objects.get_or_create(username=DEMO_USERNAME, defaults=user_defaults)
            prof_fields = _model_field_names(models.seller_profile)
            prof_defaults: dict[str, Any] = {
                'shop_name': f'{DEMO_MARKER_TAG} Учебная мастерская',
            }
            if 'seller_alias' in prof_fields:
                prof_defaults['seller_alias'] = 'Учебный пример'
            if 'bio' in prof_fields:
                prof_defaults['bio'] = 'Изолированный учебный профиль продавца для знакомства с панелью.'
            if 'working_days' in prof_fields:
                prof_defaults['working_days'] = ['mon', 'tue', 'wed', 'thu', 'fri']
            if 'working_hours' in prof_fields:
                prof_defaults['working_hours'] = '10:00–19:00'
            if 'dispatch_days' in prof_fields:
                prof_defaults['dispatch_days'] = 1
            if 'is_active' in prof_fields:
                prof_defaults['is_active'] = True
            demo_profile, _ = models.seller_profile.objects.update_or_create(
                user=demo_user,
                defaults=prof_defaults,
            )

        s_fields = _model_field_names(models.seller)
        seller_defaults: dict[str, Any] = {
            'name': f'{DEMO_MARKER_TAG} Учебный продавец (Самозанятый НПД)',
            'seller_type': SellerType.SELF_EMPLOYED.value,
            'tax_regime': TaxRegime.NPD.value,
            'default_vat_rate': VatRate.NONE.value,
            'email': 'demo-wizard@example.invalid',
            'is_active': True,
        }
        if 'profile' in s_fields and demo_profile is not None:
            seller_defaults['profile'] = demo_profile
        if 'contact_phone' in s_fields:
            seller_defaults['contact_phone'] = '+7 (900) 000-00-00 (пример)'
        if 'legal_address' in s_fields:
            seller_defaults['legal_address'] = 'г. Москва, ул. Учебная, д. 1 (демо-адрес)'
        if 'is_default' in s_fields:
            seller_defaults['is_default'] = False
        demo_seller, _ = models.seller.objects.update_or_create(
            inn=DEMO_SELLER_INN,
            defaults=seller_defaults,
        )
        counts['sellers'] = 1

        demo_wh = None
        if models.warehouse is not None:
            w_fields = _model_field_names(models.warehouse)
            wh_defaults: dict[str, Any] = {
                'city': 'Москва',
                'address': 'ул. Учебная, д. 1 (пример склада)',
                'postal_code': '125009',
                'pvz_code': 'DEMO-MSK1',
                'supported_providers': ['cdek', 'russian_post', 'ozon_delivery'],
                'is_default': False,
                'is_active': True,
            }
            if 'city_code' in w_fields:
                wh_defaults['city_code'] = 44
            if 'seller' in w_fields:
                seller_rel_model = models.warehouse._meta.get_field('seller').related_model
                if seller_rel_model is models.seller_profile and demo_profile is not None:
                    wh_defaults['seller'] = demo_profile
                elif seller_rel_model is models.seller:
                    wh_defaults['seller'] = demo_seller
            demo_wh, _ = models.warehouse.objects.update_or_create(
                name=f'{DEMO_MARKER_TAG} Учебный склад (Москва)',
                defaults=wh_defaults,
            )
            counts['warehouses'] = 1

            if models.warehouse_carrier is not None:
                models.warehouse_carrier.objects.update_or_create(
                    warehouse=demo_wh,
                    provider='cdek',
                    defaults={
                        'city': 'Москва',
                        'city_code': '44',
                        'pvz_code': 'DEMO-MSK1',
                        'pvz_name': f'{DEMO_MARKER_TAG} ПВЗ Учебный',
                        'address': 'ул. Учебная, д. 1',
                        'postal_code': '125009',
                        'is_active': True,
                    },
                )

        cat_jewelry, _ = models.category.objects.update_or_create(
            name=f'{DEMO_MARKER_TAG} Авторские украшения',
            defaults={'description': 'Учебная категория: кольца, серьги, браслеты ручной работы.'},
        )
        cat_interior, _ = models.category.objects.update_or_create(
            name=f'{DEMO_MARKER_TAG} Интерьер и керамика',
            defaults={'description': 'Учебная категория: вазы, чашки, декор для дома.'},
        )
        counts['categories'] = 2

        p_fields = _model_field_names(models.product)
        demo_specs = [
            {
                'name': f'{DEMO_MARKER_TAG} Кольцо «Лунный свет» (пример)',
                'description': 'Пример карточки товара: серебро 925, регулируемый размер 16.5–18.0.',
                'price': Decimal('3200.00'),
                'category': cat_jewelry,
                'stock_quantity': 4,
                'weight_grams': 120,
                'length_mm': 120,
                'width_mm': 90,
                'height_mm': 50,
                'image_file': 'silver-moonstone-ring.jpg',
            },
            {
                'name': f'{DEMO_MARKER_TAG} Керамическая ваза «Текстура» (пример)',
                'description': 'Пример карточки товара: ручная лепка из шамотной глины, высота 22 см.',
                'price': Decimal('2600.00'),
                'category': cat_interior,
                'stock_quantity': 3,
                'weight_grams': 950,
                'length_mm': 240,
                'width_mm': 160,
                'height_mm': 160,
                'is_fragile': True,
                'image_file': 'ceramic-vase-texture.jpg',
            },
            {
                'name': f'{DEMO_MARKER_TAG} Чайная пара «Горное утро» (пример)',
                'description': 'Пример карточки товара: кружка 320 мл и блюдце с бирюзовой глазурью.',
                'price': Decimal('1750.00'),
                'category': cat_interior,
                'stock_quantity': 6,
                'weight_grams': 580,
                'length_mm': 200,
                'width_mm': 180,
                'height_mm': 120,
                'is_fragile': True,
                'image_file': 'mountain-morning-teaset.jpg',
            },
        ]
        created_products: list[Any] = []
        for spec in demo_specs:
            p_defaults: dict[str, Any] = {
                'description': spec['description'],
                'price': spec['price'],
                'category': spec['category'],
                'stock_quantity': spec['stock_quantity'],
                'weight_grams': spec['weight_grams'],
                'is_active': True,
                'payment_subject': PaymentSubjectType.COMMODITY.value,
            }
            if 'length_mm' in p_fields:
                p_defaults['length_mm'] = spec['length_mm']
            if 'width_mm' in p_fields:
                p_defaults['width_mm'] = spec['width_mm']
            if 'height_mm' in p_fields:
                p_defaults['height_mm'] = spec['height_mm']
            if 'is_fragile' in p_fields:
                p_defaults['is_fragile'] = bool(spec.get('is_fragile', False))
            if 'warehouse' in p_fields and demo_wh is not None:
                p_defaults['warehouse'] = demo_wh
            if 'seller' in p_fields:
                seller_rel_model = models.product._meta.get_field('seller').related_model
                if seller_rel_model is models.seller_profile and demo_profile is not None:
                    p_defaults['seller'] = demo_profile
                elif seller_rel_model is models.seller:
                    p_defaults['seller'] = demo_seller
            if 'legal_seller' in p_fields:
                p_defaults['legal_seller'] = demo_seller
            if 'image' in p_fields:
                copied = _copy_wizard_demo_image(spec['image_file'])
                if copied:
                    p_defaults['image'] = copied

            prod, _ = models.product.objects.update_or_create(
                name=spec['name'],
                defaults=p_defaults,
            )
            created_products.append(prod)
        counts['products'] = len(created_products)

        if models.order is not None and created_products:
            first_prod = created_products[0]
            shipping = Decimal('350.00')
            total = first_prod.price + shipping
            o_fields = _model_field_names(models.order)
            order_defaults: dict[str, Any] = {
                'messenger_platform': 'web',
                'customer_name': f'{DEMO_MARKER_TAG} Покупатель Анна (пример)',
                'customer_phone': '+7 (900) 111-22-33',
                'customer_email': 'demo-buyer@example.invalid',
                'shipping_city': 'Санкт-Петербург',
                'shipping_address': 'ПВЗ СДЭК DEMO-SPB1, Невский пр., д. 1 (пример)',
                'shipping_postal_code': '191186',
                'shipping_cost': shipping,
                'total_amount': total,
                'status': 'paid',
                'payment_status': 'succeeded',
                'delivery_provider': 'cdek',
                'delivery_rate_id': 'cdek_pvz_demo',
                'delivery_service_name': 'СДЭК: до ПВЗ (пример)',
                'tracking_number': DEMO_TRACKING_NUMBER,
            }
            if 'pd_consent' in o_fields:
                order_defaults['pd_consent'] = True
            if 'pd_consent_at' in o_fields:
                order_defaults['pd_consent_at'] = DEMO_TIMESTAMP
            if 'payment_provider' in o_fields:
                order_defaults['payment_provider'] = 'yookassa'
            demo_order, order_created = models.order.objects.get_or_create(
                payment_id=DEMO_PAYMENT_ID,
                defaults=order_defaults,
            )
            counts['orders'] = 1

            if order_created and models.order_item is not None:
                models.order_item.objects.create(
                    order=demo_order,
                    product=first_prod,
                    quantity=1,
                    price=first_prod.price,
                )

            part_obj = None
            if models.order_payment is not None:
                pay_fields = _model_field_names(models.order_payment)
                pay_defaults: dict[str, Any] = {
                    'part_index': 1,
                    'seller_id': str(demo_seller.pk),
                    'seller_name': demo_seller.name,
                    'seller_inn': demo_seller.inn,
                    'tax_regime': demo_seller.tax_regime,
                    'items_amount': first_prod.price,
                    'shipping_amount': shipping,
                    'amount': total,
                    'currency': 'RUB',
                    'payment_status': 'succeeded',
                    'idempotency_key': f'{demo_order.pk}:demo-wizard:1',
                    'receipt_status': 'pending',
                    'warehouse_id': str(demo_wh.pk) if demo_wh is not None else '',
                    'delivery_provider': 'cdek',
                    'delivery_service_name': 'СДЭК: до ПВЗ (пример)',
                    'tracking_number': DEMO_TRACKING_NUMBER,
                }
                if 'legal_seller' in pay_fields:
                    pay_defaults['legal_seller'] = demo_seller
                elif 'seller' in pay_fields:
                    pay_defaults['seller'] = demo_seller
                part_obj, _ = models.order_payment.objects.get_or_create(
                    order=demo_order,
                    payment_id=DEMO_PAYMENT_ID,
                    defaults=pay_defaults,
                )

            if models.npd_record is not None:
                models.npd_record.objects.get_or_create(
                    payment_id=DEMO_PAYMENT_ID,
                    defaults={
                        'order_id': str(demo_order.pk),
                        'part_id': str(part_obj.pk) if part_obj is not None else '',
                        'seller_id': str(demo_seller.pk),
                        'seller_name': demo_seller.name,
                        'seller_inn': demo_seller.inn,
                        'seller_email': demo_seller.email,
                        'service_name': first_prod.name,
                        'amount': total,
                        'currency': 'RUB',
                        'status': 'pending',
                    },
                )
                counts['npd_records'] = 1

    return DemoActionResult(
        ok=True,
        action='load',
        counts=counts,
        message=(
            f'Учебные демо-примеры {DEMO_MARKER_TAG} загружены: '
            f'продавцов {counts["sellers"]}, складов {counts["warehouses"]}, '
            f'категорий {counts["categories"]}, товаров {counts["products"]}, '
            f'заказов {counts["orders"]}. Ваши реальные данные не затронуты.'
        ),
    )


def remove_safe_demo_records(
    *,
    store_models: Optional[StoreModels] = None,
) -> DemoActionResult:
    """Safely remove ONLY tagged [ДЕМО-МАСТЕР] records while preserving all user data."""
    models = store_models or discover_store_models()
    deleted: dict[str, int] = {
        'npd_records': 0,
        'orders': 0,
        'products': 0,
        'categories': 0,
        'warehouses': 0,
        'sellers': 0,
        'seller_profiles': 0,
    }
    skipped_protected = 0

    with transaction.atomic():
        demo_orders_qs = _demo_orders_qs(models.order)
        demo_order_ids = list(demo_orders_qs.values_list('pk', flat=True)) if demo_orders_qs is not None else []

        # 1. NPD records
        if models.npd_record is not None:
            cnt, _ = models.npd_record.objects.filter(
                Q(payment_id=DEMO_PAYMENT_ID)
                | Q(seller_inn=DEMO_SELLER_INN)
                | Q(service_name__startswith=DEMO_MARKER_TAG)
            ).delete()
            deleted['npd_records'] = cnt

        # 2. Shipments / SubOrders / OrderPayments / OrderItems for demo orders ONLY
        if models.shipment_record is not None and demo_order_ids:
            models.shipment_record.objects.filter(order_id__in=demo_order_ids).delete()
        if models.sub_order is not None and demo_order_ids:
            models.sub_order.objects.filter(order_id__in=demo_order_ids).delete()
        if models.order_payment is not None:
            pay_q = Q(payment_id=DEMO_PAYMENT_ID)
            if demo_order_ids:
                pay_q |= Q(order_id__in=demo_order_ids)
            models.order_payment.objects.filter(pay_q).delete()
        if models.order_item is not None and demo_order_ids:
            models.order_item.objects.filter(order_id__in=demo_order_ids).delete()

        # 3. Demo orders
        if demo_orders_qs is not None and demo_order_ids:
            cnt, _ = models.order.objects.filter(pk__in=demo_order_ids).delete()
            deleted['orders'] = cnt

        # 4. Demo products (protect any product referenced by a REAL non-demo OrderItem)
        if models.product is not None:
            for prod in list(models.product.objects.filter(name__startswith=DEMO_MARKER_TAG)):
                in_real_order = (
                    models.order_item.objects.filter(product_id=prod.pk).exists()
                    if models.order_item is not None
                    else False
                )
                if in_real_order:
                    skipped_protected += 1
                    continue
                prod.delete()
                deleted['products'] += 1

        # 5. Demo categories (protect any category containing remaining real products)
        if models.category is not None:
            for cat in list(models.category.objects.filter(name__startswith=DEMO_MARKER_TAG)):
                has_products = (
                    models.product.objects.filter(category_id=cat.pk).exists()
                    if models.product is not None
                    else False
                )
                if has_products:
                    skipped_protected += 1
                    continue
                cat.delete()
                deleted['categories'] += 1

        # 6. Demo warehouses & carrier configs (protect if referenced by real products or sub-orders)
        if models.warehouse is not None:
            for wh in list(models.warehouse.objects.filter(name__startswith=DEMO_MARKER_TAG)):
                used_by_prod = (
                    models.product.objects.filter(warehouse_id=wh.pk).exists()
                    if models.product is not None and 'warehouse' in _model_field_names(models.product)
                    else False
                )
                used_by_sub = (
                    models.sub_order.objects.filter(origin_warehouse_id=wh.pk).exists()
                    if models.sub_order is not None and 'origin_warehouse' in _model_field_names(models.sub_order)
                    else False
                )
                if used_by_prod or used_by_sub:
                    skipped_protected += 1
                    continue
                if models.warehouse_carrier is not None:
                    models.warehouse_carrier.objects.filter(warehouse_id=wh.pk).delete()
                wh.delete()
                deleted['warehouses'] += 1

        # 7. Demo sellers (protect if referenced by remaining products/payments/sub-orders)
        if models.seller is not None:
            for seller in list(
                models.seller.objects.filter(Q(inn=DEMO_SELLER_INN) & Q(name__startswith=DEMO_MARKER_TAG))
            ):
                p_fields = _model_field_names(models.product)
                used_by_prod = False
                if models.product is not None:
                    if 'legal_seller' in p_fields:
                        used_by_prod = models.product.objects.filter(legal_seller_id=seller.pk).exists()
                    elif 'seller' in p_fields:
                        seller_rel_model = models.product._meta.get_field('seller').related_model
                        if seller_rel_model is models.seller:
                            used_by_prod = models.product.objects.filter(seller_id=seller.pk).exists()
                used_by_pay = False
                if models.order_payment is not None:
                    pay_fields = _model_field_names(models.order_payment)
                    if 'legal_seller' in pay_fields:
                        used_by_pay = models.order_payment.objects.filter(legal_seller_id=seller.pk).exists()
                    elif 'seller' in pay_fields:
                        used_by_pay = models.order_payment.objects.filter(seller_id=seller.pk).exists()
                used_by_sub = (
                    models.sub_order.objects.filter(seller_id=seller.pk).exists()
                    if models.sub_order is not None and 'seller' in _model_field_names(models.sub_order)
                    else False
                )
                used_by_wh = (
                    models.warehouse.objects.filter(seller_id=seller.pk).exists()
                    if models.warehouse is not None
                    and 'seller' in _model_field_names(models.warehouse)
                    and models.warehouse._meta.get_field('seller').related_model is models.seller
                    else False
                )
                if used_by_prod or used_by_pay or used_by_sub or used_by_wh:
                    skipped_protected += 1
                    continue
                seller.delete()
                deleted['sellers'] += 1

        # 8. Demo seller profiles & demo auth user
        if models.seller_profile is not None:
            for prof in list(models.seller_profile.objects.filter(shop_name__startswith=DEMO_MARKER_TAG)):
                used_by_prod = (
                    models.product.objects.filter(seller_id=prof.pk).exists()
                    if models.product is not None and 'seller' in _model_field_names(models.product)
                    else False
                )
                used_by_wh = (
                    models.warehouse.objects.filter(seller_id=prof.pk).exists()
                    if models.warehouse is not None and 'seller' in _model_field_names(models.warehouse)
                    else False
                )
                used_by_seller = (
                    models.seller.objects.filter(profile_id=prof.pk).exists()
                    if models.seller is not None and 'profile' in _model_field_names(models.seller)
                    else False
                )
                used_by_sub = (
                    models.sub_order.objects.filter(seller_profile_id=prof.pk).exists()
                    if models.sub_order is not None and 'seller_profile' in _model_field_names(models.sub_order)
                    else False
                )
                if used_by_prod or used_by_wh or used_by_seller or used_by_sub:
                    skipped_protected += 1
                    continue
                prof.delete()
                deleted['seller_profiles'] += 1

        User = get_user_model()
        demo_user = User.objects.filter(username=DEMO_USERNAME).first()
        if demo_user is not None:
            has_profile = (
                models.seller_profile.objects.filter(user_id=demo_user.pk).exists()
                if models.seller_profile is not None
                else False
            )
            if not has_profile:
                demo_user.delete()

    protected_note = (
        f' Защищено записей, связанных с реальными данными: {skipped_protected}.'
        if skipped_protected
        else ''
    )
    return DemoActionResult(
        ok=True,
        action='clear',
        counts=deleted,
        skipped_protected=skipped_protected,
        message=(
            f'Удалены только демо-примеры {DEMO_MARKER_TAG}: '
            f'заказов {deleted["orders"]}, товаров {deleted["products"]}, '
            f'категорий {deleted["categories"]}, складов {deleted["warehouses"]}, '
            f'продавцов {deleted["sellers"]}.{protected_note} '
            'Все ваши реальные записи сохранены.'
        ),
    )
