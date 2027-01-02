from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.db import transaction

from market_base.django_app.admin import (
    BaseCategoryAdmin,
    BaseMessengerCartAdmin,
    BaseNpdIncomeRecordAdmin,
    BaseOrderAdmin,
    BaseOrderItemInline,
    BaseOrderPaymentInline,
    BaseProductAdmin,
    BaseSellerAdmin,
    BaseSellerPaymentAccountAdmin,
    BaseShipmentRecordAdmin,
    BaseSubOrderAdmin,
    BaseWarehouseAdmin,
    BaseWebhookEventLogAdmin,
)
from market_base.django_app.db_admin import install_db_admin
from shop.models import (
    Category,
    MessengerCart,
    NpdIncomeRecord,
    Order,
    OrderItem,
    OrderPayment,
    Product,
    Seller,
    SellerPaymentAccount,
    ShipmentRecord,
    SubOrder,
    Warehouse,
    WebhookEventLog,
)


def _seed_demo_callback(*, confirm_overwrite: bool = False) -> None:
    call_command('seed_demo')


def _purge_test_data_callback() -> None:
    with transaction.atomic():
        LogEntry.objects.all().delete()
        NpdIncomeRecord.objects.all().delete()
        OrderPayment.objects.all().delete()
        OrderItem.objects.all().delete()
        Order.objects.all().delete()
        MessengerCart.objects.all().delete()
        Session.objects.all().delete()


install_db_admin(
    admin.site,
    seed_demo_callback=_seed_demo_callback,
    purge_test_data_callback=_purge_test_data_callback,
    check_demo_models=['shop.Product', 'shop.Order', 'shop.Seller'],
    service_name='MarketBase Demo Shop',
    storefront_url='/',
)


@admin.register(Seller)
class SellerAdmin(BaseSellerAdmin):
    pass


@admin.register(Warehouse)
class WarehouseAdmin(BaseWarehouseAdmin):
    list_display = ['name', 'city', 'seller', 'pvz_code', 'is_default', 'is_active']


@admin.register(Category)
class CategoryAdmin(BaseCategoryAdmin):
    pass


@admin.register(Product)
class ProductAdmin(BaseProductAdmin):
    list_display = [
        'name',
        'seller',
        'category',
        'price',
        'vat_rate',
        'payment_subject',
        'stock_quantity',
        'is_active',
        'created_at',
    ]
    list_filter = ['seller', 'category', 'payment_subject', 'is_active']


class OrderItemInline(BaseOrderItemInline):
    model = OrderItem


class OrderPaymentInline(BaseOrderPaymentInline):
    model = OrderPayment


@admin.register(Order)
class OrderAdmin(BaseOrderAdmin):
    inlines = [OrderItemInline, OrderPaymentInline]


@admin.register(NpdIncomeRecord)
class NpdIncomeRecordAdmin(BaseNpdIncomeRecordAdmin):
    pass


@admin.register(MessengerCart)
class MessengerCartAdmin(BaseMessengerCartAdmin):
    pass


@admin.register(WebhookEventLog)
class WebhookEventLogAdmin(BaseWebhookEventLogAdmin):
    pass


@admin.register(SellerPaymentAccount)
class SellerPaymentAccountAdmin(BaseSellerPaymentAccountAdmin):
    pass


@admin.register(SubOrder)
class SubOrderAdmin(BaseSubOrderAdmin):
    pass


@admin.register(ShipmentRecord)
class ShipmentRecordAdmin(BaseShipmentRecordAdmin):
    pass
