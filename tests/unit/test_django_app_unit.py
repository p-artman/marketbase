"""Unit tests for market_base.django_app (apps, models, admin, cart, middleware, urls, views)."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from market_base.django_app import urls as mb_urls
from market_base.django_app.admin import BaseMessengerCartAdmin, BaseProductAdmin
from market_base.django_app.apps import MarketBaseConfig
from market_base.django_app.cart import BaseCart, session_cart_count
from market_base.django_app.middleware import AdaptiveCookieMiddleware, MiniAppSecurityHeadersMiddleware
from market_base.django_app.views import autocomplete_delivery_city, delivery_pickup_points, sender_address

pytestmark = pytest.mark.spec_django_app


def test_apps_urls_and_admin_helpers(demo_django_env):
    del demo_django_env
    assert MarketBaseConfig.name == 'market_base.django_app'
    assert len(mb_urls.urlpatterns) >= 1

    fake_product = MagicMock(image=MagicMock(url='/media/a.jpg'))
    assert '<img' in str(BaseProductAdmin.image_preview(None, fake_product))
    assert BaseProductAdmin.image_preview(None, MagicMock(image=None)) == 'No image'
    assert BaseMessengerCartAdmin.items_count(None, MagicMock(items={'1': {'quantity': 2}, '2': {'quantity': 3}})) == 2


def test_models_helpers_via_demo_shop(demo_django_env):
    from django.core.exceptions import ValidationError

    from market_base.django_app.models import generate_order_access_token, validate_inn_field

    validate_inn_field('500100732259')
    with pytest.raises(ValidationError):
        validate_inn_field('111111111111')

    tok = generate_order_access_token()
    order = demo_django_env.Order(
        customer_name='Т',
        customer_phone='+79990001122',
        shipping_address='Москва',
        total_amount=Decimal('100.00'),
        access_token=tok,
        payment_status='pending',
    )
    assert order.verify_access_token(tok) is True
    assert order.payment_status_display

    wh = demo_django_env.Warehouse(name='W', city='Москва', supported_providers=['cdek', 'fivepost'])
    assert wh.get_supported_providers() == ['cdek', 'fivepost']


def test_base_cart_crud_and_session_cart_count(demo_django_env):
    del demo_django_env

    class _Sess(dict):
        modified = False

    session = _Sess()
    req = RequestFactory().get('/')
    req.session = session
    cart = BaseCart(req)
    prod = MagicMock(id=7, price=Decimal('450.00'))
    cart.add(prod, quantity=2)
    assert session_cart_count(session) == 2
    assert cart.get_item_quantity(7) == 2
    assert cart.get_total_price() == Decimal('900.00')
    cart.remove(prod)
    assert len(cart) == 0
    cart.add(prod, quantity=1, override_quantity=True)
    cart.clear()
    assert session_cart_count(session) == 0


def test_middleware_and_delivery_views(demo_django_env):
    del demo_django_env
    rf = RequestFactory()
    acm = AdaptiveCookieMiddleware(lambda r: _resp_with_cookie())
    resp = acm(rf.get('/', secure=False))
    assert resp.cookies['sessionid']['secure'] in ('', False)
    assert resp.cookies['sessionid']['samesite'] == 'Lax'

    sec = MiniAppSecurityHeadersMiddleware(lambda r: HttpResponse('ok'))
    admin_resp = sec(rf.get('/admin/'))
    assert admin_resp['X-Frame-Options'] == 'DENY'

    addr = sender_address()
    assert addr.city

    fake_provider = MagicMock()
    fake_provider.autocomplete_cities.return_value = [{'city': 'Москва'}]
    fake_provider.get_pickup_points.return_value = [{'code': 'MSK1'}]
    with patch('market_base.django_app.views.get_delivery_provider', return_value=fake_provider):
        r1 = autocomplete_delivery_city(rf.get('/cities/?q=Моск'))
        r2 = delivery_pickup_points(rf.get('/pvz/?city=Москва'))
    assert json.loads(r1.content)['cities'] == [{'city': 'Москва'}]
    assert json.loads(r2.content)['pickup_points'] == [{'code': 'MSK1'}]


def _resp_with_cookie() -> HttpResponse:
    r = HttpResponse('ok')
    r.set_cookie('sessionid', 'abc', secure=True, samesite='None')
    return r


def test_abstract_seller_help_texts_and_warehouse_dropoff_labels(demo_django_env):
    vat_help = demo_django_env.Seller._meta.get_field('default_vat_rate').help_text
    shop_help = demo_django_env.Seller._meta.get_field('yookassa_shop_id').help_text
    assert 'Без НДС' in vat_help and 'НПД' in vat_help
    assert 'ЮKassa' in shop_help and 'пустым' in shop_help
    assert demo_django_env.Warehouse._meta.verbose_name == 'Пункт отправки (ПВЗ)'
    assert demo_django_env.Warehouse._meta.verbose_name_plural == 'Пункты отправки (ПВЗ)'
