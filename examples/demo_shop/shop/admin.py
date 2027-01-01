from django.contrib import admin

from market_base.django_app.admin import (
    BaseCategoryAdmin,
    BaseMessengerCartAdmin,
    BaseNpdIncomeRecordAdmin,
    BaseOrderAdmin,
    BaseOrderItemInline,
    BaseOrderPaymentInline,
    BaseProductAdmin,
    BaseSellerAdmin,
    BaseWarehouseAdmin,
)
from shop.models import (
    Category,
    MessengerCart,
    NpdIncomeRecord,
    Order,
    OrderItem,
    OrderPayment,
    Product,
    Seller,
    Warehouse,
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
