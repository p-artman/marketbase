"""Concrete demo shop models inheriting from market_base abstract classes."""

from django.db import models

from market_base.django_app.models import (
    AbstractCategory,
    AbstractMessengerCart,
    AbstractNpdIncomeRecord,
    AbstractOrder,
    AbstractOrderItem,
    AbstractOrderPayment,
    AbstractProduct,
    AbstractSeller,
    AbstractSellerPaymentAccount,
    AbstractShipmentRecord,
    AbstractSubOrder,
    AbstractWarehouse,
    AbstractWebhookEventLog,
)


class Seller(AbstractSeller):
    """Concrete marketplace seller (self-employed NPD, IE, or LLC)."""


class Warehouse(AbstractWarehouse):
    """Concrete shipping origin warehouse optionally owned by a seller."""

    seller = models.ForeignKey(
        Seller,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='warehouses',
        verbose_name='Продавец-владелец склада',
    )


class Category(AbstractCategory):
    pass


class Product(AbstractProduct):
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name='products',
        verbose_name='Категория',
    )
    seller = models.ForeignKey(
        Seller,
        on_delete=models.PROTECT,
        related_name='products',
        verbose_name='Продавец',
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='products',
        verbose_name='Склад отгрузки',
    )


class MessengerCart(AbstractMessengerCart):
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['platform', 'user_id'],
                name='demo_uniq_messenger_cart',
            )
        ]


class Order(AbstractOrder):
    pass


class OrderItem(AbstractOrderItem):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)


class OrderPayment(AbstractOrderPayment):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='payments')
    seller = models.ForeignKey(
        Seller,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='order_payments',
        verbose_name='Продавец',
    )


class NpdIncomeRecord(AbstractNpdIncomeRecord):
    """Admin task queue for self-employed (NPD) income registration and annulment."""


class WebhookEventLog(AbstractWebhookEventLog):
    """Concrete webhook idempotency log for the demo shop."""

    class Meta(AbstractWebhookEventLog.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=['direction', 'provider', 'external_event_id'],
                name='demo_uniq_webhook_event',
            )
        ]


class SellerPaymentAccount(AbstractSellerPaymentAccount):
    """Concrete per-seller payment credential reference for the demo shop."""

    seller = models.ForeignKey(
        Seller,
        on_delete=models.CASCADE,
        related_name='payment_accounts',
        verbose_name='Продавец',
    )

    class Meta(AbstractSellerPaymentAccount.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=['seller', 'provider', 'merchant_id'],
                name='demo_uniq_seller_payment_account',
            )
        ]


class SubOrder(AbstractSubOrder):
    """Concrete per-seller sub-order for the demo shop."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='sub_orders')
    seller = models.ForeignKey(
        Seller,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='sub_orders',
    )
    origin_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sub_orders',
    )


class ShipmentRecord(AbstractShipmentRecord):
    """Concrete delivery shipment tracking record for the demo shop."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='shipments')
    sub_order = models.OneToOneField(
        SubOrder,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='shipment',
    )
