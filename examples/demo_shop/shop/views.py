from django.http import JsonResponse

from market_base.django_app.cart import BaseCart
from market_base.django_app.views import (
    autocomplete_delivery_city,
    delivery_pickup_points,
    quote_delivery,
    yookassa_webhook_handler,
)
from market_base.payments import ManualNpdRegistrar
from shop.models import MessengerCart, NpdIncomeRecord, Order, OrderPayment, Product


class ShopCart(BaseCart):
    product_model = Product
    messenger_cart_model = MessengerCart


def webhook_view(request):
    return yookassa_webhook_handler(
        request,
        order_model=Order,
        order_payment_model=OrderPayment,
        npd_registrar=ManualNpdRegistrar(record_model=NpdIncomeRecord),
    )


def cart_summary(request):
    cart = ShopCart(request)
    return JsonResponse({
        'total_items': len(cart),
        'total_price': str(cart.get_total_price()),
    })
