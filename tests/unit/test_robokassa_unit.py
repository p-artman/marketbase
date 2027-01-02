"""Unit tests for RobokassaProvider, multi-gateway payment factory, and YooKassa tax_mode."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, quote, urlparse

import pytest

from market_base.payments.factory import (
    clear_payment_provider_cache,
    get_default_payment_provider_name,
    get_enabled_payment_providers,
    get_payment_provider,
    set_payment_provider,
)
from market_base.payments.protocol import (
    PaymentProvider,
    ReceiptAmountMismatchError,
    ReceiptValidationError,
    WebhookVerificationError,
)
from market_base.payments.robokassa import RobokassaProvider
from market_base.payments.yookassa import YooKassaProvider

pytestmark = pytest.mark.spec_payments


def _make_rk(**kwargs) -> RobokassaProvider:
    defaults = {
        'merchant_login': 'artmarket-test',
        'password_1': 'pass1_secret',
        'password_2': 'pass2_secret',
        'hash_algo': 'sha256',
        'is_test': True,
        'smz_receipt_enabled': True,
    }
    defaults.update(kwargs)
    return RobokassaProvider(**defaults)


def test_robokassa_protocol_and_payment_url_signature_with_smz_receipt():
    provider = _make_rk()
    assert isinstance(provider, PaymentProvider)
    assert provider.name == 'robokassa'

    items = [
        {'name': 'Картина «Горы»', 'quantity': 1, 'sum': '2500.00'},
        {'name': 'Доставка', 'quantity': 1, 'sum': '350.00'},
    ]
    res = provider.create_payment(
        amount=Decimal('2850.00'),
        description='Заказ #42',
        return_url='https://shop.example.ru/orders/42/',
        customer_email='buyer@example.ru',
        metadata={'order_id': '42', 'part_id': '1', 'user_id': '777'},
        receipt_items=items,
        payment_method_hint='sbp',
    )
    assert res.provider == 'robokassa'
    assert res.payment_id == 'rk-42'

    parsed = urlparse(res.confirmation_url)
    qs = parse_qs(parsed.query)
    assert qs['MerchantLogin'] == ['artmarket-test']
    assert qs['OutSum'] == ['2850.00']
    assert qs['InvId'] == ['42']
    assert qs['IsTest'] == ['1']
    assert qs['IncCurrLabel'] == ['SBP']
    assert qs['Email'] == ['buyer@example.ru']

    receipt_json = qs['Receipt'][0]
    receipt_obj = json.loads(receipt_json)
    assert len(receipt_obj['items']) == 2
    assert 'sno' not in receipt_obj
    assert receipt_obj['items'][0]['tax'] == 'none'

    raw_sig = (
        f'artmarket-test:2850.00:42:{quote(receipt_json, safe="")}:pass1_secret:'
        'Shp_order_id=42:Shp_part_id=1:Shp_user_id=777'
    )
    expected_sig = hashlib.sha256(raw_sig.encode('utf-8')).hexdigest()
    assert qs['SignatureValue'][0] == expected_sig


def test_robokassa_receipt_amount_mismatch_rejected():
    provider = _make_rk()
    with pytest.raises(ReceiptAmountMismatchError):
        provider.create_payment(
            amount=Decimal('1000.00'),
            description='Заказ #9',
            receipt_items=[{'name': 'Товар', 'quantity': 1, 'sum': '900.00'}],
        )


def test_robokassa_result_url_verification_and_ok_ack_and_ip_filter():
    provider = _make_rk(verify_webhook_ip=True)
    sig = provider.compute_result_signature(
        '2850.00',
        '42',
        shp_params={'Shp_order_id': '42', 'Shp_part_id': '1', 'Shp_user_id': '777'},
    )
    payload = {
        'OutSum': '2850.00',
        'InvId': '42',
        'SignatureValue': sig.upper(),
        'Shp_order_id': '42',
        'Shp_part_id': '1',
        'Shp_user_id': '777',
    }
    assert provider.verify_webhook(payload=payload, remote_ip='185.59.216.65') is True
    assert provider.verify_webhook(payload=payload, remote_ip='203.0.113.1') is False

    evt = provider.parse_webhook(payload, remote_ip='185.59.216.65')
    assert evt.provider == 'robokassa'
    assert evt.status == 'success'
    assert evt.payment_id == 'rk-42'
    assert evt.order_id == '42'
    assert evt.user_id == '777'
    assert evt.signature_verified is True
    assert evt.ack_body == 'OK42'
    assert evt.ack_content_type == 'text/plain'
    assert evt.event_id == 'robokassa:42:2850.00'

    bad_payload = dict(payload, SignatureValue='0' * 64)
    assert provider.verify_webhook(payload=bad_payload, remote_ip='185.59.216.65') is False
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(bad_payload, remote_ip='185.59.216.65')


@pytest.mark.parametrize(
    ('code', 'expected_status', 'expected_paid'),
    [
        ('5', 'pending', False),
        ('10', 'canceled', False),
        ('50', 'waiting_for_capture', True),
        ('60', 'refunded', False),
        ('80', 'canceled', False),
        ('100', 'succeeded', True),
    ],
)
def test_robokassa_opstate_xml_status_mapping(code, expected_status, expected_paid):
    provider = _make_rk()
    xml_body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<OperationStateResponse xmlns="http://merchant.roboxchange.com/WebService/">'
        '<Result><Code>0</Code></Result>'
        f'<State><Code>{code}</Code></State>'
        '<Info><OutSum>2850.00</OutSum></Info>'
        '</OperationStateResponse>'
    )
    resp = MagicMock(ok=True, status_code=200, text=xml_body)
    with patch.object(provider._session, 'get', return_value=resp):
        status = provider.get_status('rk-42')
    assert status.status == expected_status
    assert status.paid is expected_paid
    assert status.amount == Decimal('2850.00')


def test_payment_factory_multi_gateway_and_isolated_configs(monkeypatch):
    clear_payment_provider_cache()
    set_payment_provider(None)
    monkeypatch.setenv('ENABLED_PAYMENT_PROVIDERS', 'robokassa,yookassa')
    monkeypatch.setenv('DEFAULT_PAYMENT_PROVIDER', 'robokassa')
    try:
        assert get_default_payment_provider_name() == 'robokassa'
        assert get_enabled_payment_providers() == ['robokassa', 'yookassa']

        rk = get_payment_provider(
            'robokassa',
            config={
                'merchant_login': 'm1',
                'password_1': 'p1',
                'password_2': 'p2',
            },
        )
        yk1 = get_payment_provider(
            'yookassa',
            config={
                'shop_id': 'shop-1',
                'secret_key': 'sec-1',
                'default_return_url': 'https://shop.example.ru/orders/',
                'tax_mode': 'npd_manual',
            },
        )
        yk2 = get_payment_provider(
            'yookassa',
            config={
                'shop_id': 'shop-2',
                'secret_key': 'sec-2',
                'default_return_url': 'https://shop.example.ru/orders/',
                'tax_mode': 'fz54',
                'tax_system_code': 2,
            },
        )
        assert isinstance(rk, RobokassaProvider)
        assert isinstance(yk1, YooKassaProvider)
        assert isinstance(yk2, YooKassaProvider)
        assert yk1.shop_id == 'shop-1' and yk2.shop_id == 'shop-2'
        assert yk1.tax_mode == 'npd_manual' and yk2.tax_system_code == 2
    finally:
        clear_payment_provider_cache()
        set_payment_provider(None)


def test_yookassa_tax_mode_removes_osno_hardcode():
    # npd_manual ignores receipt_items (no 54-FZ receipt attached)
    yk_npd = YooKassaProvider(
        shop_id='shop-npd',
        secret_key='sec',
        default_return_url='https://shop.example.ru/orders/',
        tax_mode='npd_manual',
    )
    mock_created = MagicMock(id='pay-npd-1')
    mock_created.confirmation.confirmation_url = 'https://yoomoney.ru/pay/1'
    with patch('market_base.payments.yookassa.Payment.create', return_value=mock_created) as mock_create:
        res = yk_npd.create_payment(
            amount=Decimal('500.00'),
            description='Order #1',
            receipt_items=[{'description': 'Item', 'quantity': 1, 'amount': '500.00'}],
        )
    assert res.provider == 'yookassa'
    req_obj = mock_create.call_args.args[0]
    assert req_obj.receipt is None

    # fz54 without tax_system_code MUST fail loudly instead of defaulting to OSNO=1
    yk_fz54 = YooKassaProvider(
        shop_id='shop-fz54',
        secret_key='sec',
        default_return_url='https://shop.example.ru/orders/',
        tax_mode='fz54',
    )
    with pytest.raises(ReceiptValidationError):
        yk_fz54.create_payment(
            amount=Decimal('500.00'),
            description='Order #2',
            customer_email='buyer@real-domain.ru',
        )

    # fz54 with explicit tax_system_code=2 (USN Income) attaches receipt with code 2
    yk_usn = YooKassaProvider(
        shop_id='shop-usn',
        secret_key='sec',
        default_return_url='https://shop.example.ru/orders/',
        tax_mode='fz54',
        tax_system_code=2,
    )
    with patch('market_base.payments.yookassa.Payment.create', return_value=mock_created) as mock_create_usn:
        yk_usn.create_payment(
            amount=Decimal('500.00'),
            description='Order #3',
            customer_email='buyer@real-domain.ru',
            payment_method_hint='sbp',
        )
    req_usn = mock_create_usn.call_args.args[0]
    assert req_usn.receipt.tax_system_code == 2
    assert req_usn.payment_method_data.type == 'sbp'

    with pytest.raises(ValueError):
        YooKassaProvider(
            shop_id='shop-bad',
            secret_key='sec',
            default_return_url='https://shop.example.ru/orders/',
            tax_mode='invalid_mode',
        )


def test_separate_payments_routing_forwards_smz_receipt_for_robokassa_npd():
    from market_base.core.tax import BuyerType, TaxRegime
    from market_base.payments.routing import SeparatePaymentsRouting
    from market_base.payments.splitting import OrderPartItem, OrderSellerPart

    part = OrderSellerPart(
        order_id='105',
        part_id='1',
        part_index=1,
        seller_id='s1',
        seller_name='Мастер',
        seller_inn='500100732259',
        seller_email='master@real-domain.ru',
        tax_regime=TaxRegime.NPD,
        buyer_type=BuyerType.INDIVIDUAL,
        items=[
            OrderPartItem(
                description='Керамическая кружка',
                quantity=2,
                unit_price=Decimal('500.00'),
                vat_rate='none',
            )
        ],
        items_amount=Decimal('1000.00'),
        shipping_amount=Decimal('300.00'),
        customer_email='buyer@real-domain.ru',
    )
    rk = _make_rk(smz_receipt_enabled=True)
    routing_rk = SeparatePaymentsRouting(provider_resolver=lambda _: rk)
    res_rk = routing_rk.create_payments(
        order=MagicMock(pk=105),
        parts=[part],
        return_url='https://shop.example.ru/orders/105/',
    )
    qs = parse_qs(urlparse(res_rk.payment_links[0].confirmation_url).query)
    assert 'Receipt' in qs
    rcpt = json.loads(qs['Receipt'][0])
    assert [it['name'] for it in rcpt['items']] == ['Керамическая кружка', 'Доставка']
    assert all(it['tax'] == 'none' for it in rcpt['items'])

    # YooKassa NPD must still omit 54-FZ receipt
    yk = YooKassaProvider(
        shop_id='shop-npd',
        secret_key='sec',
        default_return_url='https://shop.example.ru/orders/',
        tax_mode='npd_manual',
    )
    mock_created = MagicMock(id='pay-npd-routing')
    mock_created.confirmation.confirmation_url = 'https://yoomoney.ru/pay/npd'
    routing_yk = SeparatePaymentsRouting(provider_resolver=lambda _: yk)
    with patch('market_base.payments.yookassa.Payment.create', return_value=mock_created) as mock_create:
        routing_yk.create_payments(
            order=MagicMock(pk=105),
            parts=[part],
            return_url='https://shop.example.ru/orders/105/',
        )
    assert mock_create.call_args.args[0].receipt is None
