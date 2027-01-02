"""Unit tests for TBankKassaProvider and YooKassa/T-Bank Phase 3 agency 54-FZ split routing."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.tax import TaxRegime, VatRate
from market_base.payments.factory import get_payment_provider
from market_base.payments.protocol import (
    PaymentCreateResult,
    ReceiptAmountMismatchError,
    ReceiptValidationError,
    SplitTransfer,
    WebhookVerificationError,
)
from market_base.payments.receipts import Fz54ReceiptStrategy, SupplierInfo
from market_base.payments.routing import SeparatePaymentsRouting, SplitPaymentsRouting
from market_base.payments.splitting import OrderPartItem, OrderSellerPart
from market_base.payments.tbank import (
    TBANK_API_BASE_URL,
    TBANK_TEST_API_BASE_URL,
    TBankError,
    TBankKassaProvider,
    compute_tbank_token,
    resolve_tbank_tax,
)
from market_base.payments.yookassa import YooKassaProvider

pytestmark = pytest.mark.spec_payments


def _make_part(
    *,
    seller_id: str = 's1',
    seller_name: str = 'Мастерская Альфа',
    seller_inn: str = '500100732259',
    seller_phone: str = '+79261112233',
    tax_regime: TaxRegime = TaxRegime.USN_INCOME,
    default_vat_rate: str = VatRate.VAT_5.value,
    item_price: str = '1000.00',
    shipping: str = '200.00',
    tbank_shop_code: str = 'shop-1',
    yookassa_account_id: str = 'yk-acc-1',
    agent_type: str = '',
) -> OrderSellerPart:
    seller = SimpleNamespace(
        pk=seller_id,
        id=seller_id,
        name=seller_name,
        inn=seller_inn,
        contact_phone=seller_phone,
        tbank_shop_code=tbank_shop_code,
        yookassa_account_id=yookassa_account_id,
        yookassa_shop_id='',
    )
    items = [
        OrderPartItem(
            description='Картина',
            quantity=1,
            unit_price=Decimal(item_price),
            vat_rate=default_vat_rate,
            payment_subject='commodity',
        )
    ]
    return OrderSellerPart(
        order_id='42',
        part_index=1 if seller_id == 's1' else 2,
        part_id=seller_id,
        seller_id=seller_id,
        seller_name=seller_name,
        seller_inn=seller_inn,
        tax_regime=tax_regime,
        default_vat_rate=default_vat_rate,
        currency='RUB',
        buyer_type='individual',
        customer_email='buyer@real-domain.ru',
        customer_phone='+79260001122',
        items=items,
        items_amount=Decimal(item_price),
        shipping_amount=Decimal(shipping),
        seller=seller,
        seller_phone=seller_phone,
        agent_type=agent_type,
        tbank_shop_code=tbank_shop_code,
    )


def test_tbank_token_excludes_nested_objects_and_lowercases_booleans():
    payload = {
        'TerminalKey': 'DemoTerm',
        'Amount': 120000,
        'OrderId': '42',
        'Success': True,
        'IsTest': False,
        'Token': 'ignored-token',
        'Empty': None,
        'DATA': {'Email': 'buyer@real-domain.ru'},
        'Receipt': {'Taxation': 'usn_income', 'Items': []},
        'Shops': [{'ShopCode': '100', 'Amount': 120000}],
    }
    expected_raw = '120000false42secretPwtrueDemoTerm'
    expected_hex = hashlib.sha256(expected_raw.encode('utf-8')).hexdigest()
    assert compute_tbank_token(payload, 'secretPw') == expected_hex


def test_tbank_resolve_tax_supports_2026_rates_usn_and_yookassa_codes():
    assert resolve_tbank_tax(VatRate.NONE) == 'none'
    assert resolve_tbank_tax(VatRate.VAT_5) == 'vat5'
    assert resolve_tbank_tax(VatRate.VAT_7) == 'vat7'
    assert resolve_tbank_tax(VatRate.VAT_5_105) == 'vat105'
    assert resolve_tbank_tax(VatRate.VAT_7_107) == 'vat107'
    assert resolve_tbank_tax(VatRate.VAT_22) == 'vat22'
    assert resolve_tbank_tax(VatRate.VAT_22_122) == 'vat122'
    assert resolve_tbank_tax(7) == 'vat5'
    assert resolve_tbank_tax(8) == 'vat7'
    assert resolve_tbank_tax(11) == 'vat22'
    assert resolve_tbank_tax(12) == 'vat122'
    with pytest.raises(ValueError):
        resolve_tbank_tax(99)


def test_tbank_factory_and_env_urls():
    prov = get_payment_provider(
        'tinkoff',
        config={'terminal_key': 'tk', 'password': 'pw', 'is_test': False},
    )
    assert isinstance(prov, TBankKassaProvider)
    assert prov.base_url == TBANK_API_BASE_URL

    test_prov = TBankKassaProvider(terminal_key='tk', password='pw', is_test=True)
    assert test_prov.base_url == TBANK_TEST_API_BASE_URL


def test_tbank_init_direct_sbp_split_shops_agency_receipt_state_cancel():
    provider = TBankKassaProvider(
        terminal_key='TermKey1',
        password='PassWord1',
        is_test=True,
        multicalc_enabled=True,
        taxation='usn_income',
    )
    captured_calls: list[tuple[str, dict]] = []

    def fake_post(url, json, timeout):
        del timeout
        method = url.rsplit('/', 1)[-1]
        captured_calls.append((method, dict(json)))
        resp = MagicMock(ok=True, status_code=200, content=b'{}')
        if method == 'Init':
            resp.json.return_value = {
                'Success': True,
                'PaymentId': '70001',
                'PaymentURL': 'https://pay.tbank.ru/70001',
            }
        elif method == 'GetQr':
            resp.json.return_value = {
                'Success': True,
                'Data': 'https://qr.nspk.ru/test-qr',
            }
        elif method == 'GetState':
            resp.json.return_value = {
                'Success': True,
                'PaymentId': '70001',
                'OrderId': '42-split',
                'Amount': 250000,
                'Status': 'CONFIRMED',
            }
        elif method == 'Cancel':
            resp.json.return_value = {
                'Success': True,
                'PaymentId': '70001',
                'OrderId': '42-split',
                'Status': 'PARTIAL_REFUNDED',
                'NewAmount': 150000,
            }
        else:
            resp.json.return_value = {'Success': False, 'ErrorCode': '999', 'Message': 'Unexpected'}
        return resp

    part1 = _make_part(
        seller_id='s1',
        seller_name='ИП Иванов',
        seller_inn='500100732259',
        tax_regime=TaxRegime.USN_INCOME,
        default_vat_rate=VatRate.VAT_5.value,
        item_price='1000.00',
        shipping='200.00',
        tbank_shop_code='700100',
    )
    part1.items[0] = OrderPartItem(
        description='Картина Альфа',
        quantity=1,
        unit_price=Decimal('1000.00'),
        vat_rate=VatRate.VAT_5.value,
        payment_subject='commodity',
    )
    part2 = _make_part(
        seller_id='s2',
        seller_name='ООО Бета',
        seller_inn='7707083893',
        tax_regime=TaxRegime.OSN,
        default_vat_rate=VatRate.VAT_22.value,
        item_price='1300.00',
        shipping='0.00',
        tbank_shop_code='700200',
    )
    part2.items[0] = OrderPartItem(
        description='Картина Бета',
        quantity=1,
        unit_price=Decimal('1300.00'),
        vat_rate=VatRate.VAT_22.value,
        payment_subject='commodity',
    )

    routing = SplitPaymentsRouting(
        platform_provider=provider,
        enabled=True,
        agency_mode=True,
        agent_type='commissioner',
        platform_tax_regime=TaxRegime.USN_INCOME,
        platform_fee_resolver=lambda p: Decimal('100.00') if p.seller_id == 's1' else None,
        payment_method_hint='sbp',
    )

    with patch.object(provider._session, 'post', side_effect=fake_post):
        # Multi-seller split + agency 54-FZ + SBP GetQr
        res = routing.create_payments(
            SimpleNamespace(pk=42),
            [part1, part2],
            return_url='https://shop.example/orders/42/',
        )
        assert res.mode == 'split'
        assert res.split_payment_id == '70001'
        assert len(res.payment_links) == 1
        assert res.payment_links[0].provider == 'tbank'

        # Verify Init payload
        init_method, init_body = captured_calls[0]
        assert init_method == 'Init'
        assert init_body['Amount'] == 250000
        assert init_body['OrderId'] == '42-split'
        assert init_body['Token'] == compute_tbank_token(init_body, 'PassWord1')
        assert init_body['Shops'] == [
            {'ShopCode': '700100', 'Amount': 120000, 'Name': 'Заказ #42 — ИП Иванов', 'Fee': '10000'},
            {'ShopCode': '700200', 'Amount': 130000, 'Name': 'Заказ #42 — ООО Бета'},
        ]
        receipt = init_body['Receipt']
        assert receipt['Taxation'] == 'usn_income'
        assert receipt['FfdVersion'] == '1.2'
        taxes = {item['Name']: item['Tax'] for item in receipt['Items']}
        assert taxes['Картина Альфа'] == 'vat5'
        assert taxes['Картина Бета'] == 'vat22'
        assert all(item['AgentData'] == {'AgentSign': 'commission_agent'} for item in receipt['Items'])
        assert any(item['SupplierInfo']['Inn'] == '7707083893' for item in receipt['Items'])

        # Verify SBP GetQr call
        assert captured_calls[1][0] == 'GetQr'
        assert captured_calls[1][1]['DataType'] == 'PAYLOAD'

        # Verify direct non-agency payment
        direct = provider.create_payment(
            amount=Decimal('500.00'),
            description='Прямая покупка',
            return_url='https://shop.example/ok/',
            order_id='55',
            customer_email='buyer@real-domain.ru',
            receipt_items=[{'name': 'Открытка', 'quantity': 1, 'price': '500.00', 'vat_rate': 'vat22'}],
        )
        assert direct.payment_id == '70001'
        direct_body = captured_calls[2][1]
        assert 'Shops' not in direct_body
        assert 'AgentData' not in direct_body['Receipt']['Items'][0]
        assert direct_body['Receipt']['Items'][0]['Tax'] == 'vat22'

        # GetState & Cancel / refund
        st = provider.get_status('70001')
        assert st.status == 'succeeded' and st.paid is True and st.amount == Decimal('2500.00')

        ref = provider.create_refund(payment_id='70001', amount=Decimal('1000.00'))
        assert ref.status == 'succeeded' and ref.amount == Decimal('1000.00')
        assert captured_calls[-1][0] == 'Cancel'
        assert captured_calls[-1][1]['Amount'] == 100000


def test_tbank_api_error_and_webhook_verification():
    provider = TBankKassaProvider(terminal_key='TermKey1', password='PassWord1', is_test=True)

    # Error response raises TBankError
    bad_resp = MagicMock(ok=True, status_code=200, content=b'{}')
    bad_resp.json.return_value = {'Success': False, 'ErrorCode': '105', 'Message': 'Wrong token'}
    with (
        patch.object(provider._session, 'post', return_value=bad_resp),
        pytest.raises(TBankError),
    ):
        provider.get_status('999')

    # Valid webhooks: CONFIRMED / AUTHORIZED / REFUNDED / REJECTED
    for raw_st, expected_st in [
        ('CONFIRMED', 'success'),
        ('AUTHORIZED', 'waiting_for_capture'),
        ('REFUNDED', 'refunded'),
        ('REJECTED', 'canceled'),
    ]:
        wh = {
            'TerminalKey': 'TermKey1',
            'OrderId': '42-split',
            'Success': raw_st != 'REJECTED',
            'Status': raw_st,
            'PaymentId': '70001',
            'Amount': 120000,
            'DATA': {'nested': 'excluded'},
        }
        wh['Token'] = compute_tbank_token(wh, 'PassWord1')
        event = provider.parse_webhook(wh)
        assert event.status == expected_st
        assert event.order_id == '42'
        assert event.part_id == 'split'
        assert event.ack_body == 'OK'
        assert event.ack_content_type == 'text/plain'

    # Forged token rejected
    forged = {
        'TerminalKey': 'TermKey1',
        'OrderId': '42',
        'Status': 'CONFIRMED',
        'PaymentId': '70001',
        'Amount': 120000,
        'Token': '0' * 64,
    }
    assert provider.verify_webhook(payload=forged) is False
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(forged)


def test_tbank_receipt_validation_and_supplier_info_rules():
    # Invalid INN rejected
    with pytest.raises(ReceiptValidationError):
        SupplierInfo(name='Bad', phone='+79001112233', inn='12345')

    # supplier_info without agent_type rejected in Fz54ReceiptStrategy
    part = _make_part()
    part.supplier_info = SupplierInfo(name='Поставщик', phone='+79261112233', inn='7707083893')
    with pytest.raises(ReceiptValidationError):
        Fz54ReceiptStrategy().build(part)

    # Receipt total mismatch rejected before API call
    provider = TBankKassaProvider(terminal_key='tk', password='pw')
    with pytest.raises(ReceiptAmountMismatchError):
        provider.build_receipt(
            amount=Decimal('500.00'),
            customer_email='buyer@real-domain.ru',
            receipt_items=[{'name': 'Item', 'quantity': 1, 'price': '400.00'}],
        )


def test_yookassa_split_agency_54fz_and_separate_default_preserved():
    yk = YooKassaProvider(
        shop_id='123456',
        secret_key='test_secret',
        default_return_url='https://shop.example/orders/',
        tax_mode='fz54',
        tax_system_code=2,
    )
    part1 = _make_part(
        seller_id='s1',
        seller_name='ИП Альфа',
        seller_inn='500100732259',
        tax_regime=TaxRegime.USN_INCOME,
        default_vat_rate=VatRate.VAT_7.value,
        yookassa_account_id='acc-1',
    )
    part2 = _make_part(
        seller_id='s2',
        seller_name='ООО Бета',
        seller_inn='7707083893',
        tax_regime=TaxRegime.OSN,
        default_vat_rate=VatRate.VAT_22.value,
        shipping='0.00',
        yookassa_account_id='acc-2',
    )

    # Validate SplitTransfer with platform_fee_amount & agency receipt forwarded to YooKassa PaymentRequest
    fake_sdk_resp = SimpleNamespace(
        id='yk-split-1',
        confirmation=SimpleNamespace(confirmation_url='https://yookassa.ru/pay/yk-split-1'),
    )
    with patch('market_base.payments.yookassa.Payment.create', return_value=fake_sdk_resp) as create_mock:
        receipt = Fz54ReceiptStrategy().build(part1, agent_type='agent')
        assert receipt.items[0].to_yookassa_dict()['agent_type'] == 'agent'
        assert receipt.items[0].to_yookassa_dict()['supplier']['inn'] == '500100732259'

        res = yk.create_split_payment(
            amount=Decimal('1200.00'),
            description='Сплит-заказ',
            transfers=[
                SplitTransfer(
                    recipient_account_id='acc-1',
                    amount=Decimal('1200.00'),
                    platform_fee=Decimal('60.00'),
                    supplier_name='ИП Альфа',
                )
            ],
            receipt=receipt,
            order_id='99',
        )
        assert res.payment_id == 'yk-split-1'
        sent_req = create_mock.call_args.args[0]
        assert sent_req.transfers[0].account_id == 'acc-1'
        assert sent_req.transfers[0].platform_fee_amount.value == Decimal('60.00')
        assert sent_req.receipt.items[0].agent_type == 'agent'
        assert sent_req.receipt.items[0].supplier.inn == '500100732259'

    # Ensure SplitPaymentsRouting handles agency_mode=True for YooKassa
    routing = SplitPaymentsRouting(
        platform_provider=yk,
        enabled=True,
        agency_mode=True,
        agent_type='commissioner',
        platform_fee_resolver=lambda p: Decimal('50.00'),
    )
    with patch('market_base.payments.yookassa.Payment.create', return_value=fake_sdk_resp) as create_mock:
        sr = routing.create_payments(
            SimpleNamespace(pk=100),
            [part1, part2],
            return_url='https://shop.example/orders/100/',
        )
        assert sr.mode == 'split'
        req = create_mock.call_args.args[0]
        assert len(req.transfers) == 2
        assert req.receipt.items[0].agent_type == 'commissioner'

    # Ensure NPD default SeparatePaymentsRouting still sends NO 54-FZ receipt
    npd_part = _make_part(tax_regime=TaxRegime.NPD, default_vat_rate=VatRate.NONE.value)
    fake_npd_provider = MagicMock()
    fake_npd_provider.name = 'yookassa'
    fake_npd_provider.create_payment.return_value = PaymentCreateResult(
        payment_id='npd-1',
        confirmation_url='https://yookassa.ru/pay/npd-1',
        idempotency_key='k1',
        provider='yookassa',
    )
    sep = SeparatePaymentsRouting(provider_resolver=lambda _: fake_npd_provider)
    sep_res = sep.create_payments(SimpleNamespace(pk=101), [npd_part], return_url='https://shop.example/ok/')
    assert sep_res.mode == 'separate'
    assert fake_npd_provider.create_payment.call_args.kwargs['receipt'] is None
    assert fake_npd_provider.create_payment.call_args.kwargs['include_receipt'] is False


def test_seller_payment_account_tbank_config(demo_django_env):
    del demo_django_env
    from shop.models import SellerPaymentAccount

    acct = SellerPaymentAccount(
        provider='tbank',
        merchant_id='TermFromAccount',
        secret_ref='env://TBANK_TEST_ACCT_PW',
        extra_config={'is_test': True, 'multicalc_enabled': True, 'taxation': 'osn'},
    )
    with patch.dict('os.environ', {'TBANK_TEST_ACCT_PW': 'acct-secret'}):
        cfg = acct.build_provider_config()
    assert cfg['terminal_key'] == 'TermFromAccount'
    assert cfg['password'] == 'acct-secret'
    assert cfg['multicalc_enabled'] is True
