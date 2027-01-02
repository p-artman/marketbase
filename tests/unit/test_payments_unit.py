"""Unit tests for market_base.payments (protocol, factory, fake, yookassa, receipts, splitting, routing)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from market_base.core.tax import BuyerType, TaxRegime
from market_base.payments.factory import (
    clear_payment_provider_cache,
    get_payment_provider,
    set_payment_provider,
)
from market_base.payments.fake import FakePaymentProvider
from market_base.payments.protocol import (
    PaymentProvider,
    ReceiptAmountMismatchError,
    ReceiptValidationError,
    SplitPaymentsDisabledError,
    WebhookVerificationError,
    build_idempotency_key,
)
from market_base.payments.receipts import (
    Fz54ReceiptStrategy,
    ManualNpdRegistrar,
    MoyNalogStubRegistrar,
    NpdIncomeRecordData,
    NpdReceiptStrategy,
    ReceiptData,
    ReceiptItemData,
    get_receipt_strategy,
    validate_real_customer_contact,
)
from market_base.payments.routing import (
    PaymentLinkStep,
    PaymentRoutingResult,
    SeparatePaymentsRouting,
    SplitPaymentsRouting,
    get_payment_routing,
)
from market_base.payments.splitting import (
    OrderPartItem,
    OrderSellerPart,
    ShippingAllocationRule,
    cancel_order_part,
    compute_order_status_from_parts,
    refund_order_part,
    split_order_by_seller,
    update_order_status_from_parts,
)
from market_base.payments.yookassa import YooKassaProvider

pytestmark = pytest.mark.spec_payments


def test_fake_provider_full_lifecycle_and_factory():
    fake = FakePaymentProvider(shop_id='shop-u')
    assert isinstance(fake, PaymentProvider)
    set_payment_provider(fake)
    try:
        assert get_payment_provider() is fake
    finally:
        set_payment_provider(None)
        clear_payment_provider_cache()

    idem = build_idempotency_key('10', '1', 1)
    assert idem == '10:1:1'
    p1 = fake.create_payment(
        amount=Decimal('1000.00'),
        description='Item',
        return_url='https://shop.example.ru/ok/',
        idempotency_key=idem,
    )
    p2 = fake.create_payment(
        amount=Decimal('1000.00'),
        description='Item',
        return_url='https://shop.example.ru/ok/',
        idempotency_key=idem,
    )
    assert p1.payment_id == p2.payment_id

    sp = fake.create_split_payment(
        amount=Decimal('2000.00'),
        description='Split',
        return_url='https://shop.example.ru/ok/',
        transfers=[{'account_id': 'a1', 'amount': {'value': '2000.00', 'currency': 'RUB'}}],
    )
    assert sp.payment_id
    rc = fake.create_receipt(
        ReceiptData(
            customer={'email': 'ok@real.ru'},
            items=[ReceiptItemData(description='Split', quantity=Decimal('1'), unit_price=Decimal('2000.00'), currency='RUB', vat_code=1)],
            tax_system_code=2,
        ),
        payment_id=sp.payment_id,
    )
    assert rc.receipt_id

    fake.mark_waiting_for_capture(p1.payment_id)
    assert fake.get_status(p1.payment_id).status == 'waiting_for_capture'
    fake.mark_succeeded(p1.payment_id)
    assert fake.get_status(p1.payment_id).paid is True
    ref = fake.create_refund(payment_id=p1.payment_id, amount=Decimal('500.00'))
    assert fake.get_refund_status(ref.refund_id).status == 'succeeded'

    c_pay = fake.create_payment(amount=Decimal('300.00'), description='Cancel', return_url='https://shop.example.ru/ok/')
    fake.cancel_payment(c_pay.payment_id)
    assert fake.get_status(c_pay.payment_id).status == 'canceled'
    fake.mark_canceled(sp.payment_id)
    ev = fake.parse_webhook({'event': 'payment.canceled', 'object': {'id': sp.payment_id}})
    assert ev.status == 'canceled'


def test_receipts_and_contact_validation():
    assert validate_real_customer_contact('buyer@real-domain.ru', '+79261234567') == {
        'email': 'buyer@real-domain.ru',
        'phone': '+79261234567',
    }
    with pytest.raises(ReceiptValidationError):
        validate_real_customer_contact('user_1@telegram.local', None)
    with pytest.raises(ReceiptValidationError):
        validate_real_customer_contact(None, '+70000000000')

    item = ReceiptItemData(description='Ваза', quantity=Decimal('2'), unit_price=Decimal('500.00'), currency='RUB', vat_code=1)
    assert item.line_total == Decimal('1000.00')
    assert item.to_yookassa_dict()['quantity'] == '2'

    rdata = ReceiptData(customer={'email': 'buyer@real-domain.ru'}, items=[item], tax_system_code=2)
    assert rdata.total_amount == Decimal('1000.00')
    assert rdata.to_payment_receipt_dict()['tax_system_code'] == 2
    assert rdata.to_standalone_receipt_dict(payment_id='p-1')['payment_id'] == 'p-1'

    npd_strat = get_receipt_strategy(TaxRegime.NPD)
    fz_strat = get_receipt_strategy(TaxRegime.USN_INCOME)
    assert isinstance(npd_strat, NpdReceiptStrategy)
    assert isinstance(fz_strat, Fz54ReceiptStrategy)

    part_npd = SimpleNamespace(
        order_id='1',
        part_index=1,
        seller_id='s1',
        seller_name='Мастер',
        seller_inn='500100732259',
        seller_email='s@real-domain.ru',
        tax_regime='npd',
        buyer_type='individual',
        currency='RUB',
        items=[OrderPartItem(description='Брошь', quantity=1, unit_price=Decimal('500.00'), vat_rate='none')],
        items_amount=Decimal('500.00'),
        shipping_amount=Decimal('100.00'),
        total_amount=Decimal('600.00'),
    )
    assert npd_strat.build(part_npd) is None

    notifier = MagicMock()
    registrar = ManualNpdRegistrar(notifier=notifier)
    rec = NpdIncomeRecordData(
        order_id='1', part_id='1', payment_id='p-npd-u1', seller_id='s1',
        seller_name='Мастер', seller_inn='500100732259', seller_email='s@real-domain.ru',
        service_name='Брошь', amount=Decimal('600.00'), currency='RUB', buyer_type='individual',
    )
    assert registrar.register_income(rec).status == 'pending'
    assert registrar.annul_income(payment_id='p-npd-u1').status == 'annulled'

    stub = MoyNalogStubRegistrar()
    with pytest.raises(NotImplementedError):
        stub.register_income(rec)
    with pytest.raises(NotImplementedError):
        stub.annul_income(payment_id='x')

    part_fz = SimpleNamespace(
        tax_regime='usn_income',
        buyer_type=BuyerType.INDIVIDUAL.value,
        currency='RUB',
        customer_email='buyer@real-domain.ru',
        customer_phone='+79261234567',
        items=[OrderPartItem(description='Ваза', quantity=1, unit_price=Decimal('500.00'), vat_rate='22')],
        shipping_amount=Decimal('0.00'),
        total_amount=Decimal('500.00'),
    )
    built = fz_strat.build(part_fz)
    assert built.items[0].vat_code == 11
    part_fz.total_amount = Decimal('999.00')
    with pytest.raises(ReceiptAmountMismatchError):
        fz_strat.build(part_fz)


def test_splitting_and_routing_helpers():
    s1 = SimpleNamespace(id=1, name='S1', inn='500100732259', tax_regime='npd', email='s1@real.ru', default_vat_rate='none', yookassa_shop_id='sh1', yookassa_account_id='acc1')
    s2 = SimpleNamespace(id=2, name='S2', inn='7707083893', tax_regime='usn_income', email='s2@real.ru', default_vat_rate='5', yookassa_shop_id='sh2', yookassa_account_id='acc2')
    p1 = SimpleNamespace(id=1, name='Товар 1', price=Decimal('1000.00'), seller=s1, warehouse=SimpleNamespace(id=1), weight_grams=200, payment_subject='commodity', vat_rate='none')
    p2 = SimpleNamespace(id=2, name='Товар 2', price=Decimal('2000.00'), seller=s2, warehouse=SimpleNamespace(id=1), weight_grams=300, payment_subject='commodity', vat_rate='5')

    fake_order = SimpleNamespace(
        id=99,
        pk=99,
        buyer_type='individual',
        customer_email='b@real.ru',
        customer_phone='+79261234567',
        customer_name='Иван',
        shipping_cost=Decimal('300.00'),
        delivery_service_name='СДЭК',
    )
    parts = split_order_by_seller(
        fake_order,
        items=[
            SimpleNamespace(product=p1, quantity=1, price=Decimal('1000.00'), unit_price=Decimal('1000.00')),
            SimpleNamespace(product=p2, quantity=1, price=Decimal('2000.00'), unit_price=Decimal('2000.00')),
        ],
        shipping_rule=ShippingAllocationRule.PROPORTIONAL,
    )
    assert len(parts) == 2
    assert isinstance(parts[0], OrderSellerPart)
    assert sum(p.shipping_amount for p in parts) == Decimal('300.00')
    assert parts[0].total_weight_grams == 200

    assert compute_order_status_from_parts([SimpleNamespace(payment_status='succeeded'), SimpleNamespace(payment_status='pending')])[0] == 'partially_paid'
    order_obj = SimpleNamespace(pk=99, status='pending', payment_status='pending', save=MagicMock())
    assert update_order_status_from_parts(order_obj, [SimpleNamespace(payment_status='succeeded')], save=True) == 'paid'
    order_obj.save.assert_called_once()

    fake = FakePaymentProvider(shop_id='sh-route')
    sep = SeparatePaymentsRouting(provider_resolver=lambda _s: fake)
    res = sep.create_payments(fake_order, parts, return_url='https://shop.example.ru/o/99/')
    assert isinstance(res, PaymentRoutingResult)
    assert isinstance(res.payment_links[0], PaymentLinkStep)
    assert res.build_messenger_keyboard('telegram')
    assert res.build_messenger_keyboard('max')

    p_obj = SimpleNamespace(pk=1, payment_id=res.payment_links[0].payment_id, payment_status='pending', amount=parts[0].total_amount, save=MagicMock())
    cancel_order_part(order_obj, p_obj, [p_obj], provider=fake, reason='timeout')
    assert p_obj.payment_status == 'canceled'

    paid_id = fake.create_payment(amount=Decimal('500.00'), description='Paid', return_url='https://shop.example.ru/ok/').payment_id
    fake.mark_succeeded(paid_id)
    paid_part = SimpleNamespace(pk=2, payment_id=paid_id, payment_status='succeeded', amount=Decimal('500.00'), tax_regime='usn_income', receipt_id='', save=MagicMock())
    refund_order_part(order_obj, paid_part, [paid_part], provider=fake, amount=Decimal('500.00'))
    assert paid_part.payment_status == 'refunded'

    split_disabled = SplitPaymentsRouting(enabled=False, platform_provider=fake)
    with pytest.raises(SplitPaymentsDisabledError):
        split_disabled.create_payments(fake_order, parts, return_url='https://shop.example.ru/ok/')
    assert isinstance(get_payment_routing('separate'), SeparatePaymentsRouting)


def test_yookassa_provider_ip_check_and_mocked_webhook():
    provider = YooKassaProvider(
        shop_id='12345',
        secret_key='sec',
        default_return_url='https://shop.example.ru/orders/',
        verify_webhook_ip=True,
    )
    provider.verify_sender_ip(remote_addr='185.71.76.1')
    with pytest.raises(WebhookVerificationError):
        provider.verify_sender_ip(remote_addr='8.8.8.8')
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook({'event': 'payment.succeeded', 'object': {'id': 'p1'}}, remote_addr='8.8.8.8')

    fake_payment = SimpleNamespace(
        id='p-yk-1',
        status='succeeded',
        paid=True,
        amount=SimpleNamespace(value='100.00', currency='RUB'),
        description='Test',
        metadata={'order_id': '5'},
        cancellation_details=None,
    )
    with patch('market_base.payments.yookassa.Payment.find_one', return_value=fake_payment):
        ev = provider.parse_webhook({'event': 'payment.succeeded', 'object': {'id': 'p-yk-1'}}, remote_addr='185.71.76.1')
    assert ev.status == 'success'
    assert ev.payment_id == 'p-yk-1'
