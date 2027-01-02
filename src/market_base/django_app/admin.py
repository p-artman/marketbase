"""Base ModelAdmin classes for marketplace models."""

from __future__ import annotations

from django.contrib import admin
from django.utils.html import format_html


class BaseCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'description', 'created_at']
    search_fields = ['name']
    ordering = ['name']


class BaseSellerAdmin(admin.ModelAdmin):
    list_display = [
        'name',
        'seller_type',
        'inn',
        'tax_regime',
        'default_vat_rate',
        'yookassa_shop_id',
        'is_active',
        'created_at',
    ]
    list_filter = ['seller_type', 'tax_regime', 'default_vat_rate', 'is_active', 'created_at']
    search_fields = ['name', 'inn', 'yookassa_shop_id', 'email']
    readonly_fields = ['created_at', 'updated_at']


class BaseWarehouseAdmin(admin.ModelAdmin):
    list_display = ['name', 'city', 'city_code', 'pvz_code', 'is_default', 'is_active', 'created_at']
    list_filter = ['city', 'is_default', 'is_active']
    search_fields = ['name', 'city', 'address', 'pvz_code']
    readonly_fields = ['created_at']


class BaseProductAdmin(admin.ModelAdmin):
    list_display = [
        'name',
        'category',
        'price',
        'vat_rate',
        'payment_subject',
        'stock_quantity',
        'weight_grams',
        'is_active',
        'image_preview',
        'created_at',
    ]
    list_filter = ['category', 'payment_subject', 'is_excisable', 'requires_marking', 'is_resale', 'is_active', 'created_at']
    search_fields = ['name', 'description']
    list_editable = ['price', 'stock_quantity', 'is_active']
    ordering = ['-created_at']

    def image_preview(self, obj):
        if obj.image:
            return format_html(
                '<img src="{}" width="50" height="50" '
                'style="object-fit: cover; border-radius: 5px;" />',
                obj.image.url,
            )
        return 'No image'

    image_preview.short_description = 'Image'


class BaseOrderItemInline(admin.TabularInline):
    extra = 0
    readonly_fields = [
        'total_price',
        'seller_id',
        'seller_name',
        'seller_inn',
        'tax_regime',
        'vat_rate',
        'payment_subject',
    ]


class BaseOrderPaymentInline(admin.TabularInline):
    extra = 0
    readonly_fields = [
        'part_index',
        'seller_id',
        'seller_name',
        'seller_inn',
        'tax_regime',
        'items_amount',
        'shipping_amount',
        'amount',
        'payment_provider',
        'payment_id',
        'payment_status',
        'payment_url',
        'idempotency_key',
        'receipt_status',
        'receipt_id',
        'refund_id',
        'refunded_amount',
    ]


class BaseWebhookEventLogAdmin(admin.ModelAdmin):
    list_display = [
        'direction',
        'provider',
        'external_event_id',
        'signature_valid',
        'processing_status',
        'processed_at',
        'created_at',
    ]
    list_filter = ['direction', 'provider', 'signature_valid', 'processing_status']
    search_fields = ['external_event_id', 'payload_hash']
    readonly_fields = [
        'direction',
        'provider',
        'external_event_id',
        'payload_hash',
        'signature_valid',
        'processing_status',
        'processed_at',
        'created_at',
    ]


class BaseOrderAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'customer_name',
        'buyer_type',
        'total_amount',
        'shipping_cost',
        'status',
        'payment_status',
        'delivery_provider',
        'tracking_number',
        'created_at',
    ]
    list_filter = ['status', 'payment_status', 'buyer_type', 'delivery_provider', 'created_at']
    search_fields = ['customer_name', 'telegram_username', 'payment_id', 'tracking_number']
    readonly_fields = ['created_at', 'updated_at', 'payment_url']

    fieldsets = (
        (
            'Customer Information',
            {
                'fields': (
                    'messenger_platform',
                    'telegram_user_id',
                    'telegram_username',
                    'telegram_first_name',
                    'telegram_last_name',
                    'buyer_type',
                    'customer_name',
                    'customer_phone',
                    'customer_email',
                    'shipping_address',
                    'shipping_city',
                    'shipping_postal_code',
                )
            },
        ),
        ('Order Details', {'fields': ('total_amount', 'shipping_cost', 'status')}),
        (
            'Payment Information',
            {'fields': ('payment_id', 'payment_status', 'payment_url')},
        ),
        (
            'Delivery',
            {
                'fields': (
                    'delivery_provider',
                    'delivery_rate_id',
                    'delivery_service_name',
                    'tracking_number',
                )
            },
        ),
        ('Timestamps', {'fields': ('created_at', 'updated_at')}),
    )


class BaseNpdIncomeRecordAdmin(admin.ModelAdmin):
    list_display = [
        'order_id',
        'payment_id',
        'seller_name',
        'seller_inn',
        'service_name',
        'amount',
        'buyer_type',
        'status',
        'receipt_id',
        'created_at',
    ]
    list_filter = ['status', 'buyer_type', 'created_at']
    search_fields = ['order_id', 'payment_id', 'seller_name', 'seller_inn', 'receipt_id']
    readonly_fields = ['created_at', 'updated_at', 'annulled_at']


class BaseMessengerCartAdmin(admin.ModelAdmin):
    list_display = ['platform', 'user_id', 'items_count', 'updated_at']
    list_filter = ['platform', 'updated_at']
    search_fields = ['platform', 'user_id']
    readonly_fields = ['updated_at']

    def items_count(self, obj):
        return len(obj.items or {})

    items_count.short_description = 'Items in cart'


class BaseSellerPaymentAccountAdmin(admin.ModelAdmin):
    list_display = [
        'provider',
        'merchant_id',
        'tax_regime',
        'inn',
        'is_default',
        'is_active',
        'updated_at',
    ]
    list_filter = ['provider', 'tax_regime', 'is_default', 'is_active']
    search_fields = ['merchant_id', 'inn', 'secret_ref']
    readonly_fields = ['created_at', 'updated_at']


class BaseSubOrderAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'part_index',
        'seller_name',
        'tax_regime',
        'total_amount',
        'delivery_provider',
        'tracking_number',
        'status',
        'created_at',
    ]
    list_filter = ['status', 'tax_regime', 'delivery_provider', 'created_at']
    search_fields = ['seller_name', 'seller_inn', 'tracking_number', 'delivery_pvz_code']
    readonly_fields = ['created_at', 'updated_at', 'dispatch_notified_at']


class BaseShipmentRecordAdmin(admin.ModelAdmin):
    list_display = [
        'provider',
        'tracking_number',
        'external_shipment_id',
        'status',
        'raw_status',
        'is_fragile',
        'last_synced_at',
        'updated_at',
    ]
    list_filter = ['provider', 'status', 'is_fragile', 'last_synced_at']
    search_fields = ['tracking_number', 'external_shipment_id', 'raw_status']
    readonly_fields = ['created_at', 'updated_at', 'last_synced_at']
