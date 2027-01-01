"""Comprehensive tests for multi-seller support, tax regimes, receipts, routing, and YooKassa fixes."""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from market_base.core import (
    DEFAULT_YOOKASSA_VAT_CODES,
    TAX_REGIME_TO_YOOKASSA_CODE,
    BuyerType,
    PaymentSubjectType,
    SellerType,
    TaxRegime,
    VatRate,
    resolve_yookassa_vat_code,
    validate_buyer_for_tax_regime,
    validate_inn,
)
from market_base.delivery.fake import FakeDeliveryProvider
from market_base.notifications.protocol import OrderEmailPayload
from market_base.payments import (
    YOOKASSA_WEBHOOK_IP_NETWORKS,
    FakePaymentProvider,
    Fz54ReceiptStrategy,
    ManualNpdRegistrar,
    MoyNalogStubRegistrar,
    NpdReceiptStrategy,
    PaymentRouting,
    ReceiptAmountMismatchError,
    ReceiptStrategy,
    ReceiptValidationError,
    SeparatePaymentsRouting,
    ShippingAllocationRule,
    SplitPaymentsDisabledError,
    SplitPaymentsRouting,
    WebhookVerificationError,
    YooKassaProvider,
    cancel_order_part,
    clear_payment_provider_cache,
    compute_order_status_from_parts,
    get_payment_provider,
    get_payment_routing,
    refund_order_part,
    set_payment_provider,
    split_order_by_seller,
    update_order_status_from_parts,
)

# ---------------------------------------------------------------------------
# Lightweight test doubles (no Django DB needed for pure unit tests)
# ---------------------------------------------------------------------------

VALID_INN_NPD = '500100732259'       # Valid 12-digit INN (self-employed)
VALID_INN_IE = '772816897110'        # Valid 12-digit INN (IE)
VALID_INN_LLC = '7707083893'         # Valid 10-digit INN (LLC)


class RecordingEmailNotifier:
    def __init__(self) -> None:
        self.confirmations: list[OrderEmailPayload] = []
        self.receipts: list[tuple[OrderEmailPayload, str]] = []

    def send_order_confirmation(self, payload: OrderEmailPayload) -> None:
        self.confirmations.append(payload)

    def send_payment_receipt(self, payload: OrderEmailPayload, *, payment_id: str = '') -> None:
        self.receipts.append((payload, payment_id))


@dataclass
class DummySeller:
    pk: int
    name: str
    seller_type: str
    inn: str
    tax_regime: str
    default_vat_rate: str = VatRate.NONE.value
    email: str = ''
    yookassa_shop_id: str = ''
    yookassa_secret_env_var: str = ''
    yookassa_secret_ref: str = ''
    yookassa_account_id: str = ''

    def get_yookassa_account_id(self) -> str:
        return self.yookassa_account_id or self.yookassa_shop_id

    def get_yookassa_secret_key(self, secret_resolver=None) -> str:
        if self.yookassa_secret_ref and secret_resolver:
            return secret_resolver(self.yookassa_secret_ref)
        return os.getenv(self.yookassa_secret_env_var, '')


@dataclass
class DummyWarehouse:
    pk: int
    name: str
    city: str
    address: str = 'Склад'
    postal_code: str = '101000'
    seller: DummySeller | None = None


@dataclass
class DummyProduct:
    name: str
    price: Decimal
    seller: DummySeller | None = None
    warehouse: DummyWarehouse | None = None
    vat_rate: str = ''
    payment_subject: str = PaymentSubjectType.COMMODITY.value
    weight_grams: int = 500

    def get_seller(self):
        return self.seller

    def get_effective_vat_rate(self) -> str:
        if self.vat_rate:
            return self.vat_rate
        if self.seller is not None:
            return self.seller.default_vat_rate
        return VatRate.NONE.value


@dataclass
class DummyOrderItem:
    product: DummyProduct
    quantity: int
    price: Decimal
    seller_id: str = ''
    seller_name: str = ''
    seller_inn: str = ''
    tax_regime: str = ''
    vat_rate: str = ''
    payment_subject: str = ''


@dataclass
class DummyOrder:
    id: int
    customer_name: str = 'Иван Покупатель'
    customer_email: str = 'buyer@example.com'
    customer_phone: str = '+79991234567'
    buyer_type: str = BuyerType.INDIVIDUAL.value
    shipping_cost: Decimal = Decimal('300.00')
    shipping_city: str = 'Казань'
    shipping_address: str = 'ул. Баумана, 10'
    shipping_postal_code: str = '420111'
    status: str = 'pending'
    payment_status: str = 'pending'
    items: list[DummyOrderItem] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Part 1: TaxRegime, VAT codes (up to date for 2027), INN validation, NPD buyer check
# ---------------------------------------------------------------------------


def test_tax_regime_to_yookassa_codes():
    assert TaxRegime.NPD.tax_system_code is None
    assert TaxRegime.NPD.requires_fz54_receipt is False
    assert TaxRegime.OSN.tax_system_code == 1
    assert TaxRegime.USN_INCOME.tax_system_code == 2
    assert TaxRegime.USN_INCOME_EXPENSE.tax_system_code == 3
    assert TaxRegime.ESHN.tax_system_code == 5
    assert TaxRegime.PATENT.tax_system_code == 6
    assert 4 not in TAX_REGIME_TO_YOOKASSA_CODE.values()


def test_vat_codes_2027_and_custom_override():
    assert DEFAULT_YOOKASSA_VAT_CODES == {
        'none': 1,
        '0': 2,
        '10': 3,
        '20': 4,
        '10/110': 5,
        '20/120': 6,
        '5': 7,
        '7': 8,
        '5/105': 9,
        '7/107': 10,
        '22': 11,
        '22/122': 12,
    }
    assert resolve_yookassa_vat_code(VatRate.VAT_5) == 7
    assert resolve_yookassa_vat_code('7') == 8
    assert resolve_yookassa_vat_code('5/105') == 9
    assert resolve_yookassa_vat_code('7/107') == 10
    assert resolve_yookassa_vat_code('22') == 11
    assert resolve_yookassa_vat_code('22/122') == 12
    assert resolve_yookassa_vat_code('custom_rate', vat_code_map={'custom_rate': 11}) == 11
    with pytest.raises(ValueError):
        resolve_yookassa_vat_code(99)


def test_inn_validation():
    assert validate_inn(VALID_INN_LLC, SellerType.LEGAL_ENTITY) == VALID_INN_LLC
    assert validate_inn(VALID_INN_NPD, SellerType.SELF_EMPLOYED) == VALID_INN_NPD
    assert validate_inn(VALID_INN_IE, SellerType.INDIVIDUAL_ENTREPRENEUR) == VALID_INN_IE

    # Wrong checksum
    with pytest.raises(ValueError):
        validate_inn('7707083894')
    with pytest.raises(ValueError):
        validate_inn('500100732258')
    # Wrong length for seller_type
    with pytest.raises(ValueError):
        validate_inn(VALID_INN_NPD, SellerType.LEGAL_ENTITY)
    with pytest.raises(ValueError):
        validate_inn(VALID_INN_LLC, SellerType.SELF_EMPLOYED)
    # Non-digits
    with pytest.raises(ValueError):
        validate_inn('770708389A')


def test_npd_rejects_legal_entity_buyer():
    validate_buyer_for_tax_regime(BuyerType.INDIVIDUAL, TaxRegime.NPD)
    with pytest.raises(ValueError):
        validate_buyer_for_tax_regime(BuyerType.LEGAL_ENTITY, TaxRegime.NPD)
    # Non-NPD allows legal entity buyers
    validate_buyer_for_tax_regime(BuyerType.LEGAL_ENTITY, TaxRegime.USN_INCOME)


# ---------------------------------------------------------------------------
# Part 2 & 3 & 4: Multi-seller split (3 items, NPD + IE USN), shipping, receipts, lifecycle
# ---------------------------------------------------------------------------


def _build_two_seller_order(*, shipping_cost: Decimal = Decimal('100.00')) -> tuple[DummyOrder, DummySeller, DummySeller]:
    seller_npd = DummySeller(
        pk=1,
        name='Мастерская НПД',
        seller_type=SellerType.SELF_EMPLOYED.value,
        inn=VALID_INN_NPD,
        tax_regime=TaxRegime.NPD.value,
        default_vat_rate=VatRate.NONE.value,
        email='npd@example.com',
        yookassa_shop_id='shop-npd-1',
        yookassa_account_id='acct-npd-1',
    )
    seller_ie = DummySeller(
        pk=2,
        name='ИП УСН Мастер',
        seller_type=SellerType.INDIVIDUAL_ENTREPRENEUR.value,
        inn=VALID_INN_IE,
        tax_regime=TaxRegime.USN_INCOME.value,
        default_vat_rate=VatRate.VAT_5.value,
        email='ie@example.com',
        yookassa_shop_id='shop-ie-2',
        yookassa_account_id='acct-ie-2',
    )
    wh = DummyWarehouse(pk=1, name='Главный склад', city='Москва', seller=seller_npd)

    p1 = DummyProduct(name='Картина', price=Decimal('1000.00'), seller=seller_npd, warehouse=wh)
    p2 = DummyProduct(name='Ваза', price=Decimal('500.00'), seller=seller_npd, warehouse=wh)
    p3 = DummyProduct(
        name='Багетная рама',
        price=Decimal('1500.00'),
        seller=seller_ie,
        warehouse=wh,
        vat_rate=VatRate.VAT_7.value,
        payment_subject=PaymentSubjectType.COMMODITY.value,
    )

    order = DummyOrder(
        id=42,
        shipping_cost=shipping_cost,
        items=[
            DummyOrderItem(product=p1, quantity=1, price=p1.price),
            DummyOrderItem(product=p2, quantity=1, price=p2.price),
            DummyOrderItem(product=p3, quantity=1, price=p3.price),
        ],
    )
    return order, seller_npd, seller_ie


def test_split_3_items_two_sellers_proportional_exact_rounding():
    # 100.00 split across 1500 / 1500 -> 50.00 + 50.00; also test 100.00 across 1000 / 500 -> 66.67 + 33.33
    order, seller_npd, seller_ie = _build_two_seller_order(shipping_cost=Decimal('100.00'))
    # Make uneven totals: NPD = 1000.00, IE = 2000.00 -> 33.33 and 66.67
    order.items[1].price = Decimal('0.00')
    order.items[2].price = Decimal('2000.00')

    parts = split_order_by_seller(order, shipping_rule=ShippingAllocationRule.PROPORTIONAL)
    assert len(parts) == 2

    npd_part, ie_part = parts
    assert npd_part.seller_id == '1'
    assert len(npd_part.items) == 2
    assert npd_part.tax_regime == TaxRegime.NPD
    assert npd_part.items_amount == Decimal('1000.00')

    assert ie_part.seller_id == '2'
    assert len(ie_part.items) == 1
    assert ie_part.tax_regime == TaxRegime.USN_INCOME
    assert ie_part.items_amount == Decimal('2000.00')

    assert npd_part.shipping_amount + ie_part.shipping_amount == Decimal('100.00')
    assert npd_part.shipping_amount == Decimal('33.33')
    assert ie_part.shipping_amount == Decimal('66.67')


def test_split_warehouse_seller_shipping_rule():
    order, seller_npd, _ = _build_two_seller_order(shipping_cost=Decimal('350.00'))
    parts = split_order_by_seller(
        order,
        shipping_rule=ShippingAllocationRule.WAREHOUSE_SELLER,
        shipping_warehouse=order.items[0].product.warehouse,
    )
    assert parts[0].seller_id == str(seller_npd.pk)
    assert parts[0].shipping_amount == Decimal('350.00')
    assert parts[1].shipping_amount == Decimal('0.00')


def test_split_different_warehouses_separate_delivery():
    order, seller_npd, seller_ie = _build_two_seller_order(shipping_cost=Decimal('300.00'))
    wh_msk = DummyWarehouse(pk=10, name='Склад Москва', city='Москва', seller=seller_npd)
    wh_spb = DummyWarehouse(pk=20, name='Склад СПб', city='Санкт-Петербург', seller=seller_ie)
    order.items[0].product.warehouse = wh_msk
    order.items[1].product.warehouse = wh_msk
    order.items[2].product.warehouse = wh_spb

    parts = split_order_by_seller(order, delivery_provider=FakeDeliveryProvider())
    assert len(parts) == 2
    assert parts[0].shipping_amount > Decimal('0.00')
    assert parts[1].shipping_amount > Decimal('0.00')
    assert parts[0].delivery_provider == 'fake'
    assert parts[1].delivery_provider == 'fake'


def test_receipt_strategies_npd_vs_ie_usn_and_separate_routing_end_to_end():
    order, seller_npd, seller_ie = _build_two_seller_order(shipping_cost=Decimal('100.00'))
    parts = split_order_by_seller(order, shipping_rule=ShippingAllocationRule.PROPORTIONAL)

    providers = {
        seller_npd.yookassa_shop_id: FakePaymentProvider(shop_id=seller_npd.yookassa_shop_id),
        seller_ie.yookassa_shop_id: FakePaymentProvider(shop_id=seller_ie.yookassa_shop_id),
    }
    notifier = RecordingEmailNotifier()
    npd_registrar = ManualNpdRegistrar(notifier=notifier)

    routing = SeparatePaymentsRouting(
        provider_resolver=lambda s: providers[s.yookassa_shop_id],
        npd_registrar=npd_registrar,
    )
    assert isinstance(routing, PaymentRouting)

    result = routing.create_payments(order, parts, return_url='https://shop.example.com/paid', attempt=1)
    assert result.mode == 'separate'
    assert result.is_sequential is True
    assert len(result.payment_links) == 2

    # Sequential keyboards for Telegram & MAX
    tg_kb = result.build_messenger_keyboard('telegram')
    max_kb = result.build_messenger_keyboard('max')
    assert len(tg_kb) == 2 and '1/2' in tg_kb[0][0]['text']
    assert len(max_kb) == 2 and max_kb[0][0]['type'] == 'link'

    # Check NPD payment: NO 54-FZ receipt sent!
    npd_link, ie_link = result.payment_links
    assert npd_link.receipt_required is False
    assert npd_link.idempotency_key == '42:1:1'
    npd_payload = providers['shop-npd-1'].payment_payloads[npd_link.payment_id]
    assert npd_payload['receipt'] is None

    # Check IE payment: 54-FZ receipt sent with tax_system_code=2, VAT 7% (code 8) for item and VAT 5% (code 7) for shipping!
    assert ie_link.receipt_required is True
    assert ie_link.idempotency_key == '42:2:1'
    ie_payload = providers['shop-ie-2'].payment_payloads[ie_link.payment_id]
    ie_receipt = ie_payload['receipt']
    assert ie_receipt is not None
    assert ie_receipt['tax_system_code'] == 2
    assert ie_receipt['customer'] == {'email': 'buyer@example.com', 'phone': '+79991234567'}
    assert len(ie_receipt['items']) == 2
    assert ie_receipt['items'][0]['vat_code'] == 8  # 7% USN override on product
    assert ie_receipt['items'][0]['payment_subject'] == 'commodity'
    assert ie_receipt['items'][1]['payment_subject'] == 'service'  # shipping line
    assert ie_receipt['items'][1]['payment_mode'] == 'full_payment'
    assert ie_receipt['items'][1]['vat_code'] == 7  # 5% USN seller default

    # Simulate partial payment: NPD part succeeds -> order is partially_paid & NPD income registered!
    parts[0].payment_status = 'succeeded'
    npd_strategy = NpdReceiptStrategy(registrar=npd_registrar)
    reg_res = npd_strategy.on_payment_succeeded(parts[0], payment_id=npd_link.payment_id)
    assert reg_res.status == 'pending'
    assert npd_link.payment_id in npd_registrar.records
    assert npd_registrar.records[npd_link.payment_id].amount == parts[0].total_amount
    assert npd_registrar.records[npd_link.payment_id].buyer_type == 'individual'
    assert len(notifier.receipts) == 1
    assert notifier.receipts[0][0].to_email == 'npd@example.com'

    status_after_first = update_order_status_from_parts(order, parts, save=False)
    assert status_after_first == 'partially_paid'
    assert order.status == 'partially_paid'

    # Simulate second part succeeds -> order becomes paid
    parts[1].payment_status = 'succeeded'
    status_after_second = update_order_status_from_parts(order, parts, save=False)
    assert status_after_second == 'paid'
    assert order.status == 'paid'

    # Refund NPD part -> NPD income annulled & order becomes partially_refunded
    status_after_refund = refund_order_part(
        order,
        parts[0],
        parts,
        provider=providers['shop-npd-1'],
        reason='Покупатель отказался от картины',
        npd_registrar=npd_registrar,
        save=False,
    )
    assert status_after_refund == 'partially_refunded'
    assert parts[0].payment_status == 'refunded'
    assert parts[0].receipt_status == 'annulled'
    assert npd_registrar.records[npd_link.payment_id].status == 'annulled'
    assert len(notifier.confirmations) == 1  # annulment notification emailed to seller


def test_single_seller_npd_stage1_out_of_box():
    """Stage 1 primary scenario: single self-employed NPD seller works smoothly with zero friction."""
    seller_npd = DummySeller(
        pk=1,
        name='Художник Самозанятый',
        seller_type=SellerType.SELF_EMPLOYED.value,
        inn=VALID_INN_NPD,
        tax_regime=TaxRegime.NPD.value,
        email='artist@example.com',
        yookassa_shop_id='shop-stage1',
    )
    prod = DummyProduct(name='Акварель', price=Decimal('3200.00'), seller=seller_npd)
    order = DummyOrder(
        id=7,
        shipping_cost=Decimal('350.00'),
        customer_email='',
        customer_phone='+79161112233',
        items=[DummyOrderItem(product=prod, quantity=1, price=prod.price)],
    )
    parts = split_order_by_seller(order)
    assert len(parts) == 1
    assert parts[0].total_amount == Decimal('3550.00')

    fake = FakePaymentProvider(shop_id='shop-stage1')
    routing = get_payment_routing('separate', provider_resolver=lambda _: fake)
    res = routing.create_payments(order, parts, return_url='https://artmarket.local/done')
    assert res.is_sequential is False
    assert len(res.payment_links) == 1
    assert res.payment_links[0].receipt_required is False
    assert fake.payment_payloads[res.payment_links[0].payment_id]['receipt'] is None


def test_fz54_amount_mismatch_raises_before_api_call():
    order, _, seller_ie = _build_two_seller_order(shipping_cost=Decimal('0.00'))
    parts = split_order_by_seller(order)
    ie_part = parts[1]
    # Corrupt items_amount so sum of items != part.total_amount
    ie_part.items_amount = Decimal('9999.00')

    strategy = Fz54ReceiptStrategy()
    assert isinstance(strategy, ReceiptStrategy)
    with pytest.raises(ReceiptAmountMismatchError):
        strategy.build(ie_part)

    # Also ensure routing raises BEFORE calling provider.create_payment
    mock_provider = MagicMock()
    routing = SeparatePaymentsRouting(provider_resolver=lambda _: mock_provider)
    with pytest.raises(ReceiptAmountMismatchError):
        routing.create_payments(order, [ie_part], return_url='https://example.com')
    mock_provider.create_payment.assert_not_called()


def test_fz54_requires_real_customer_contact_no_placeholders():
    order, _, _ = _build_two_seller_order(shipping_cost=Decimal('0.00'))
    order.customer_email = ''
    order.customer_phone = ''
    parts = split_order_by_seller(order)
    ie_part = parts[1]

    strategy = Fz54ReceiptStrategy()
    with pytest.raises(ReceiptValidationError):
        strategy.build(ie_part)

    # Fake telegram.local email must be rejected
    ie_part.customer_email = 'user_123@telegram.local'
    with pytest.raises(ReceiptValidationError):
        strategy.build(ie_part)

    # Fake +70000000000 phone must be rejected
    ie_part.customer_email = ''
    ie_part.customer_phone = '+70000000000'
    with pytest.raises(ReceiptValidationError):
        strategy.build(ie_part)

    # Real email alone is accepted (no fake phone injected!)
    ie_part.customer_email = 'real.client@mail.ru'
    ie_part.customer_phone = ''
    receipt = strategy.build(ie_part)
    assert receipt.customer == {'email': 'real.client@mail.ru'}


def test_moy_nalog_stub_registrar_raises_not_implemented():
    stub = MoyNalogStubRegistrar()
    order, _, _ = _build_two_seller_order()
    parts = split_order_by_seller(order)
    strategy = NpdReceiptStrategy(registrar=stub)
    with pytest.raises(NotImplementedError):
        strategy.on_payment_succeeded(parts[0], payment_id='pay-1')
    with pytest.raises(NotImplementedError):
        strategy.on_refund(parts[0], payment_id='pay-1')


def test_cancel_order_parts_updates_status():
    order, _, _ = _build_two_seller_order()
    parts = split_order_by_seller(order)
    cancel_order_part(order, parts[0], parts, reason='expired', save=False)
    assert compute_order_status_from_parts(parts) == ('pending', 'pending')
    cancel_order_part(order, parts[1], parts, reason='expired', save=False)
    assert order.status == 'cancelled'


# ---------------------------------------------------------------------------
# Part 4.2: SplitPaymentsRouting (disabled by default + mocked YooKassa flow)
# ---------------------------------------------------------------------------


def test_split_payments_disabled_by_default(monkeypatch):
    monkeypatch.delenv('YOOKASSA_SPLIT_PAYMENTS_ENABLED', raising=False)
    monkeypatch.delenv('MARKET_BASE_ENABLE_SPLIT_PAYMENTS', raising=False)
    order, _, _ = _build_two_seller_order()
    parts = split_order_by_seller(order)

    routing = SplitPaymentsRouting(platform_provider=FakePaymentProvider())
    assert routing.enabled is False
    with pytest.raises(SplitPaymentsDisabledError):
        routing.create_payments(order, parts, return_url='https://example.com')


def test_split_payments_enabled_with_mocked_yookassa_transfers_and_receipts():
    order, seller_npd, seller_ie = _build_two_seller_order(shipping_cost=Decimal('100.00'))
    # Use 22% and 22/122 VAT rates (effective from Jan 1, 2026; active in 2027) alongside IE USN
    seller_ie.default_vat_rate = VatRate.VAT_22.value
    order.items[2].product.vat_rate = VatRate.VAT_22_122.value
    parts = split_order_by_seller(order, shipping_rule=ShippingAllocationRule.PROPORTIONAL)

    provider = YooKassaProvider(
        shop_id='platform-shop-999',
        secret_key='platform-secret-999',
        default_return_url='https://platform.example.com/return',
    )
    notifier = RecordingEmailNotifier()
    npd_registrar = ManualNpdRegistrar(notifier=notifier)

    fake_payment_resp = SimpleNamespace(
        id='pay-split-1',
        confirmation=SimpleNamespace(confirmation_url='https://yookassa.ru/checkout/pay-split-1'),
    )
    fake_receipt_resp = SimpleNamespace(id='rcpt-ie-1', status='succeeded')

    with (
        patch('market_base.payments.yookassa.Payment.create', return_value=fake_payment_resp) as mock_pay_create,
        patch('market_base.payments.yookassa.YooKassaReceiptAPI.create', return_value=fake_receipt_resp) as mock_rcpt_create,
    ):
        routing = SplitPaymentsRouting(
            platform_provider=provider,
            enabled=True,
            platform_fee_resolver=lambda p: Decimal('10.00'),
            npd_registrar=npd_registrar,
        )
        res = routing.create_payments(order, parts, return_url='https://platform.example.com/return', attempt=1)

        assert res.mode == 'split'
        assert res.split_payment_id == 'pay-split-1'
        assert len(res.transfers) == 2
        assert res.transfers[0]['account_id'] == 'acct-npd-1'
        assert res.transfers[0]['platform_fee_amount'] == {'value': '10.00', 'currency': 'RUB'}
        assert res.transfers[1]['account_id'] == 'acct-ie-2'

        mock_pay_create.assert_called_once()
        pay_req, pay_idem = mock_pay_create.call_args[0]
        assert pay_idem == '42:split:1'
        assert pay_req.receipt is None
        assert len(pay_req.transfers) == 2

        # Step 2: "Payment first, receipt second" via POST /v3/receipts with on_behalf_of
        rcpt_results = routing.create_receipts_for_payment(
            payment_id='pay-split-1',
            parts=parts,
            receipt_type='payment',
        )
        # Only IE seller gets a 54-FZ receipt; NPD seller gets NPD income record!
        assert len(rcpt_results) == 1
        assert rcpt_results[0].receipt_id == 'rcpt-ie-1'
        assert rcpt_results[0].on_behalf_of == 'acct-ie-2'
        assert 'pay-split-1' in npd_registrar.records

        mock_rcpt_create.assert_called_once()
        rcpt_req = mock_rcpt_create.call_args[0][0]
        assert rcpt_req.payment_id == 'pay-split-1'
        assert rcpt_req.on_behalf_of == 'acct-ie-2'
        assert rcpt_req.tax_system_code == 2
        assert rcpt_req.send is True
        assert rcpt_req.items[0].vat_code == 12  # 22/122 (effective from 01.01.2026, active in 2027)
        assert rcpt_req.items[1].vat_code == 11  # 22% shipping (effective from 01.01.2026, active in 2027)


# ---------------------------------------------------------------------------
# Part 4.3 & Part 5: YooKassaProvider fixes (return_url, isolation, webhooks, events)
# ---------------------------------------------------------------------------


def test_yookassa_provider_requires_return_url(monkeypatch):
    monkeypatch.delenv('PAYMENT_RETURN_URL', raising=False)
    with pytest.raises(ValueError, match='PAYMENT_RETURN_URL'):
        YooKassaProvider(shop_id='111', secret_key='sec-111')


def test_yookassa_provider_multi_shop_isolation_and_thread_safety():
    p1 = YooKassaProvider(shop_id='shop-A', secret_key='secret-A', default_return_url='https://a.example.com')
    p2 = YooKassaProvider(shop_id='shop-B', secret_key='secret-B', default_return_url='https://b.example.com')

    from yookassa import Configuration

    observed: list[tuple[str, str, str]] = []

    def fake_create(payment_request, idempotency_key):
        del payment_request
        acct = Configuration.account_id
        sec = Configuration.secret_key
        time.sleep(0.01)
        # Credentials MUST remain consistent for the same call under lock!
        assert Configuration.account_id == acct
        assert Configuration.secret_key == sec
        observed.append((idempotency_key, acct, sec))
        return SimpleNamespace(
            id=f'pay-{acct}',
            confirmation=SimpleNamespace(confirmation_url=f'https://pay/{acct}'),
        )

    with patch('market_base.payments.yookassa.Payment.create', side_effect=fake_create):
        errors: list[Exception] = []

        def run_call(provider: YooKassaProvider, oid: str):
            try:
                provider.create_payment(
                    amount='100.00',
                    description='Test',
                    metadata={'order_id': oid, 'part_id': '1'},
                )
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=run_call, args=(p1, 'order-A1')),
            threading.Thread(target=run_call, args=(p2, 'order-B1')),
            threading.Thread(target=run_call, args=(p1, 'order-A2')),
            threading.Thread(target=run_call, args=(p2, 'order-B2')),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors
    assert len(observed) == 4
    for key, acct, sec in observed:
        if key.startswith('order-A'):
            assert (acct, sec) == ('shop-A', 'secret-A')
        else:
            assert (acct, sec) == ('shop-B', 'secret-B')


def test_factory_caches_per_seller_and_preserves_legacy(monkeypatch):
    clear_payment_provider_cache()
    set_payment_provider(None)
    monkeypatch.setenv('PAYMENT_PROVIDER', 'yookassa')
    monkeypatch.setenv('YOOMONEY_SHOP_ID', 'legacy-shop')
    monkeypatch.setenv('YOOMONEY_SECRET_KEY', 'legacy-secret')
    monkeypatch.setenv('PAYMENT_RETURN_URL', 'https://legacy.example.com/return')
    monkeypatch.setenv('SELLER_1_KEY', 'secret-1')
    monkeypatch.setenv('SELLER_2_KEY', 'secret-2')

    try:
        legacy = get_payment_provider()
        assert isinstance(legacy, YooKassaProvider)
        assert legacy.shop_id == 'legacy-shop'

        s1 = DummySeller(
            pk=1,
            name='S1',
            seller_type='self_employed',
            inn=VALID_INN_NPD,
            tax_regime='npd',
            yookassa_shop_id='shop-1',
            yookassa_secret_env_var='SELLER_1_KEY',
        )
        s2 = DummySeller(
            pk=2,
            name='S2',
            seller_type='individual_entrepreneur',
            inn=VALID_INN_IE,
            tax_regime='usn_income',
            yookassa_shop_id='shop-2',
            yookassa_secret_env_var='SELLER_2_KEY',
        )
        p1_a = get_payment_provider(seller=s1)
        p1_b = get_payment_provider(seller=s1)
        p2 = get_payment_provider(seller=s2)
        assert p1_a is p1_b
        assert p1_a is not p2
        assert p1_a.shop_id == 'shop-1'
        assert p2.shop_id == 'shop-2'
    finally:
        set_payment_provider(None)
        clear_payment_provider_cache()


def test_yookassa_parse_webhook_verifies_via_api_and_rejects_forged():
    provider = YooKassaProvider(
        shop_id='shop-verify',
        secret_key='secret-verify',
        default_return_url='https://example.com/return',
        verify_webhook_ip=True,
    )

    remote_payment = SimpleNamespace(
        id='pay-real-1',
        status='succeeded',
        paid=True,
        amount=SimpleNamespace(value='1500.00', currency='RUB'),
        description='Order #55',
        metadata={'order_id': '55', 'user_id': '99', 'part_id': '1'},
        cancellation_details=None,
    )

    valid_payload = {
        'event': 'payment.succeeded',
        'object': {
            'id': 'pay-real-1',
            'amount': {'value': '1500.00', 'currency': 'RUB'},
            'metadata': {'order_id': '55', 'user_id': '99'},
        },
    }

    with patch('market_base.payments.yookassa.Payment.find_one', return_value=remote_payment):
        # 1. Valid webhook from official YooKassa IPv4 and IPv6
        ev = provider.parse_webhook(valid_payload, headers={'X-Forwarded-For': '185.71.76.10'})
        assert ev.status == 'success'
        assert ev.order_id == '55'
        assert ev.amount == '1500.00'

        ev_v6 = provider.parse_webhook(valid_payload, remote_addr='2a02:5180::42')
        assert ev_v6.status == 'success'

        # 2. Disallowed sender IP rejected
        with pytest.raises(WebhookVerificationError, match='IP-адрес'):
            provider.parse_webhook(valid_payload, remote_addr='1.2.3.4')

        # 3. Forged amount rejected
        forged_amount = {
            'event': 'payment.succeeded',
            'object': {
                'id': 'pay-real-1',
                'amount': {'value': '1.00', 'currency': 'RUB'},
                'metadata': {'order_id': '55'},
            },
        }
        with pytest.raises(WebhookVerificationError, match='Сумма'):
            provider.parse_webhook(forged_amount, remote_addr='185.71.76.10')

        # 4. Forged order_id rejected
        forged_order = {
            'event': 'payment.succeeded',
            'object': {
                'id': 'pay-real-1',
                'amount': {'value': '1500.00', 'currency': 'RUB'},
                'metadata': {'order_id': '9999'},
            },
        }
        with pytest.raises(WebhookVerificationError, match='order_id'):
            provider.parse_webhook(forged_order, remote_addr='185.71.76.10')

    # 5. Forged event claiming succeeded while remote API says pending
    pending_remote = SimpleNamespace(
        id='pay-real-1',
        status='pending',
        paid=False,
        amount=SimpleNamespace(value='1500.00', currency='RUB'),
        description='Order #55',
        metadata={'order_id': '55'},
        cancellation_details=None,
    )
    with patch('market_base.payments.yookassa.Payment.find_one', return_value=pending_remote):
        with pytest.raises(WebhookVerificationError, match='payment.succeeded'):
            provider.parse_webhook(valid_payload, remote_addr='185.71.76.10')

    # Verify official IP list contains all 7 YooKassa CIDR blocks
    assert len(YOOKASSA_WEBHOOK_IP_NETWORKS) == 7


def test_yookassa_webhook_waiting_for_capture_canceled_and_refund():
    provider = YooKassaProvider(
        shop_id='shop-events',
        secret_key='secret-events',
        default_return_url='https://example.com/return',
    )

    # payment.waiting_for_capture
    waiting_remote = SimpleNamespace(
        id='pay-w1',
        status='waiting_for_capture',
        paid=True,
        amount=SimpleNamespace(value='700.00', currency='RUB'),
        description='Auth',
        metadata={'order_id': '70'},
        cancellation_details=None,
    )
    with patch('market_base.payments.yookassa.Payment.find_one', return_value=waiting_remote):
        ev = provider.parse_webhook(
            {
                'event': 'payment.waiting_for_capture',
                'object': {'id': 'pay-w1', 'amount': {'value': '700.00', 'currency': 'RUB'}, 'metadata': {'order_id': '70'}},
            }
        )
        assert ev.status == 'waiting_for_capture'
        assert ev.payment_id == 'pay-w1'

    # payment.canceled with cancellation_details
    canceled_remote = SimpleNamespace(
        id='pay-c1',
        status='canceled',
        paid=False,
        amount=SimpleNamespace(value='700.00', currency='RUB'),
        description='Canceled',
        metadata={'order_id': '71'},
        cancellation_details=SimpleNamespace(party='yoo_money', reason='insufficient_funds'),
    )
    with patch('market_base.payments.yookassa.Payment.find_one', return_value=canceled_remote):
        ev = provider.parse_webhook(
            {
                'event': 'payment.canceled',
                'object': {
                    'id': 'pay-c1',
                    'amount': {'value': '700.00', 'currency': 'RUB'},
                    'metadata': {'order_id': '71'},
                    'cancellation_details': {'party': 'yoo_money', 'reason': 'insufficient_funds'},
                },
            }
        )
        assert ev.status == 'canceled'
        assert ev.cancellation_party == 'yoo_money'
        assert ev.cancellation_reason == 'insufficient_funds'

    # refund.succeeded
    paid_remote = SimpleNamespace(
        id='pay-r1',
        status='succeeded',
        paid=True,
        amount=SimpleNamespace(value='1200.00', currency='RUB'),
        description='Paid',
        metadata={'order_id': '72', 'part_id': '2'},
        cancellation_details=None,
    )
    refund_remote = SimpleNamespace(
        id='ref-1',
        payment_id='pay-r1',
        status='succeeded',
        amount=SimpleNamespace(value='1200.00', currency='RUB'),
        description='Full refund',
    )
    with (
        patch('market_base.payments.yookassa.Refund.find_one', return_value=refund_remote),
        patch('market_base.payments.yookassa.Payment.find_one', return_value=paid_remote),
    ):
        ev = provider.parse_webhook(
            {
                'event': 'refund.succeeded',
                'object': {
                    'id': 'ref-1',
                    'payment_id': 'pay-r1',
                    'amount': {'value': '1200.00', 'currency': 'RUB'},
                },
            }
        )
        assert ev.status == 'refunded'
        assert ev.refund_id == 'ref-1'
        assert ev.payment_id == 'pay-r1'
        assert ev.order_id == '72'
        assert ev.part_id == '2'


# ---------------------------------------------------------------------------
# Backwards compatibility of src/bsl_payments/ and src/bsl_core/
# ---------------------------------------------------------------------------


def test_bsl_payments_and_bsl_core_backwards_compatibility():
    import bsl_core
    import bsl_payments
    import bsl_payments.factory
    import bsl_payments.fake
    import bsl_payments.protocol
    import bsl_payments.yookassa

    assert bsl_payments.YooKassaProvider is YooKassaProvider
    assert bsl_payments.FakePaymentProvider is FakePaymentProvider
    assert bsl_payments.get_payment_provider is get_payment_provider
    assert bsl_payments.set_payment_provider is set_payment_provider
    assert bsl_payments.SeparatePaymentsRouting is SeparatePaymentsRouting
    assert bsl_payments.SplitPaymentsRouting is SplitPaymentsRouting
    assert bsl_payments.yookassa.YooKassaProvider is YooKassaProvider
    assert bsl_payments.factory.get_payment_provider is get_payment_provider
    assert bsl_payments.fake.FakePaymentProvider is FakePaymentProvider
    assert bsl_payments.protocol.WebhookVerificationError is WebhookVerificationError
    assert bsl_core.TaxRegime is TaxRegime


# ---------------------------------------------------------------------------
# Part 5.5: UTF-8 & Cyrillic verbose_name test (no mojibake)
# ---------------------------------------------------------------------------


def test_cyrillic_encoding_no_mojibake_in_models_and_yookassa():
    root = Path(__file__).resolve().parent.parent
    files = [
        root / 'src' / 'market_base' / 'django_app' / 'models.py',
        root / 'src' / 'market_base' / 'payments' / 'yookassa.py',
    ]
    mojibake_re = re.compile(r'(?:Р[А-Яа-яЁё]|С[А-Яа-яЁё]){2,}')
    cyrillic_re = re.compile(r'[А-Яа-яЁё]')

    for path in files:
        text = path.read_text(encoding='utf-8')
        assert cyrillic_re.search(text), f'{path} should contain valid Cyrillic strings'
        assert not mojibake_re.search(text), f'Mojibake detected in {path}'


# ---------------------------------------------------------------------------
# Django ORM tests using examples/demo_shop (in-memory SQLite DB)
# ---------------------------------------------------------------------------


@pytest.fixture(scope='module')
def demo_django_models():
    demo_root = Path(__file__).resolve().parent.parent / 'examples' / 'demo_shop'
    if str(demo_root) not in sys.path:
        sys.path.insert(0, str(demo_root))

    import django
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            SECRET_KEY='test-secret-key',
            DEBUG=True,
            ALLOWED_HOSTS=['*'],
            INSTALLED_APPS=[
                'django.contrib.admin',
                'django.contrib.auth',
                'django.contrib.contenttypes',
                'django.contrib.sessions',
                'django.contrib.messages',
                'market_base.django_app',
                'shop',
            ],
            DATABASES={
                'default': {
                    'ENGINE': 'django.db.backends.sqlite3',
                    'NAME': ':memory:',
                }
            },
            DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
            TEMPLATES=[
                {
                    'BACKEND': 'django.template.backends.django.DjangoTemplates',
                    'APP_DIRS': True,
                    'OPTIONS': {'context_processors': []},
                }
            ],
        )
        django.setup()

    from django.core.management import call_command

    call_command('migrate', verbosity=0)

    from shop import models as shop_models

    return shop_models


def test_django_models_verbose_names_contain_cyrillic(demo_django_models):
    cyrillic_re = re.compile(r'[А-Яа-яЁё]')
    mojibake_re = re.compile(r'(?:Р[А-Яа-яЁё]|С[А-Яа-яЁё]){2,}')

    for model_cls in (
        demo_django_models.Seller,
        demo_django_models.Warehouse,
        demo_django_models.Product,
        demo_django_models.Order,
        demo_django_models.OrderItem,
        demo_django_models.OrderPayment,
        demo_django_models.NpdIncomeRecord,
    ):
        meta_name = str(model_cls._meta.verbose_name)
        assert cyrillic_re.search(meta_name), f'{model_cls.__name__}.verbose_name lacks Cyrillic: {meta_name}'
        assert not mojibake_re.search(meta_name)
        for fld in model_cls._meta.concrete_fields:
            if fld.name == 'id':
                continue
            vname = str(fld.verbose_name)
            assert not mojibake_re.search(vname), f'Mojibake in {model_cls.__name__}.{fld.name}: {vname}'


def test_django_seller_product_npd_validation_and_immutable_order_item_snapshot(demo_django_models):
    from django.core.exceptions import ValidationError

    Seller = demo_django_models.Seller
    Category = demo_django_models.Category
    Product = demo_django_models.Product
    Order = demo_django_models.Order
    OrderItem = demo_django_models.OrderItem
    NpdIncomeRecord = demo_django_models.NpdIncomeRecord

    cat = Category.objects.create(name='Живопись Тест')

    # Invalid INN checksum fails on save
    with pytest.raises(ValidationError):
        Seller.objects.create(
            name='Плохой ИНН',
            seller_type='self_employed',
            inn='500100732250',
            tax_regime='npd',
        )

    # Self-employed cannot use OSN
    with pytest.raises(ValidationError):
        Seller.objects.create(
            name='Самозанятый ОСН',
            seller_type='self_employed',
            inn=VALID_INN_NPD,
            tax_regime='osn',
        )

    npd_seller = Seller.objects.create(
        name='Мастер НПД',
        seller_type='self_employed',
        inn=VALID_INN_NPD,
        tax_regime='npd',
        default_vat_rate='none',
        email='master@example.com',
        yookassa_shop_id='shop-npd-orm',
        yookassa_secret_env_var='DEMO_SECRET_ENV',
    )
    ie_seller = Seller.objects.create(
        name='ИП УСН',
        seller_type='individual_entrepreneur',
        inn=VALID_INN_IE,
        tax_regime='usn_income',
        default_vat_rate='5',
        yookassa_shop_id='shop-ie-orm',
        yookassa_secret_env_var='DEMO_IE_ENV',
    )

    # NPD product restrictions (excisable, marking, resale) rejected in clean()/save()
    for flag in ('is_excisable', 'requires_marking', 'is_resale'):
        kwargs = {
            'name': f'Запрещённый ({flag})',
            'description': 'Тест',
            'price': Decimal('1000.00'),
            'category': cat,
            'seller': npd_seller,
            flag: True,
        }
        with pytest.raises(ValidationError):
            Product.objects.create(**kwargs)

    # Allowed for IE seller
    ie_prod = Product.objects.create(
        name='Перепродажа ИП',
        description='Разрешено для ИП',
        price=Decimal('1200.00'),
        category=cat,
        seller=ie_seller,
        is_resale=True,
    )
    assert ie_prod.get_seller() == ie_seller
    assert ie_prod.get_effective_vat_rate() == '5'

    # Valid NPD product
    npd_prod = Product.objects.create(
        name='Авторский этюд',
        description='Собственное производство',
        price=Decimal('2500.00'),
        category=cat,
        seller=npd_seller,
    )
    assert npd_prod.get_seller() == npd_seller

    # Create Order + OrderItem -> captures immutable seller snapshot
    order = Order.objects.create(
        customer_name='Анна Покупатель',
        customer_phone='+79995554433',
        customer_email='anna@example.com',
        shipping_address='Москва, ул. Арбат, 1',
        total_amount=Decimal('3700.00'),
        shipping_cost=Decimal('0.00'),
    )
    item = OrderItem.objects.create(order=order, product=ie_prod, quantity=1, price=ie_prod.price)
    assert item.seller_id == str(ie_seller.pk)
    assert item.seller_inn == VALID_INN_IE
    assert item.tax_regime == 'usn_income'
    assert item.vat_rate == '5'

    # Changing seller's regime & VAT rate later MUST NOT mutate historical OrderItem snapshot
    ie_seller.tax_regime = 'osn'
    ie_seller.default_vat_rate = '22'
    ie_seller.save()

    item.refresh_from_db()
    assert item.tax_regime == 'usn_income'
    assert item.vat_rate == '5'

    # ManualNpdRegistrar persists NpdIncomeRecord in Django DB and supports annulment
    notifier = RecordingEmailNotifier()
    registrar = ManualNpdRegistrar(notifier=notifier, record_model=NpdIncomeRecord)
    npd_order_item = OrderItem.objects.create(order=order, product=npd_prod, quantity=1, price=npd_prod.price)
    parts = split_order_by_seller(order, items=[npd_order_item])
    strategy = NpdReceiptStrategy(registrar=registrar)
    strategy.on_payment_succeeded(parts[0], payment_id='pay-orm-npd-1')

    db_rec = NpdIncomeRecord.objects.get(payment_id='pay-orm-npd-1')
    assert db_rec.amount == Decimal('2500.00')
    assert db_rec.status == 'pending'
    assert db_rec.buyer_type == 'individual'

    strategy.on_refund(parts[0], payment_id='pay-orm-npd-1', reason='Возврат клиенту')
    db_rec.refresh_from_db()
    assert db_rec.status == 'annulled'
    assert 'Возврат' in db_rec.annulled_reason


def test_yookassa_repeat_create_payment_sends_same_deterministic_idempotency_key():
    provider = YooKassaProvider(
        shop_id='shop-idem',
        secret_key='secret-idem',
        default_return_url='https://shop.example.com/return',
    )
    fake_resp = SimpleNamespace(
        id='pay-idem-1',
        confirmation=SimpleNamespace(confirmation_url='https://yookassa.ru/pay-idem-1'),
    )
    with patch('market_base.payments.yookassa.Payment.create', return_value=fake_resp) as mock_create:
        r1 = provider.create_payment(
            amount='500.00',
            description='Order #88',
            metadata={'order_id': '88', 'part_id': '2'},
            attempt=1,
        )
        r2 = provider.create_payment(
            amount='500.00',
            description='Order #88',
            metadata={'order_id': '88', 'part_id': '2'},
            attempt=1,
        )
    assert r1.idempotency_key == '88:2:1'
    assert r2.idempotency_key == '88:2:1'
    assert mock_create.call_args_list[0][0][1] == '88:2:1'
    assert mock_create.call_args_list[1][0][1] == '88:2:1'


def test_django_yookassa_webhook_handler_rejects_forged_and_accepts_valid(demo_django_models):
    import json
    from django.test import RequestFactory
    from market_base.django_app.views import yookassa_webhook_handler

    Order = demo_django_models.Order
    OrderPayment = demo_django_models.OrderPayment
    NpdIncomeRecord = demo_django_models.NpdIncomeRecord

    fake = FakePaymentProvider(shop_id='shop-wh')
    set_payment_provider(fake)
    try:
        order = Order.objects.create(
            customer_name='Вебхук Тест',
            customer_phone='+79998887766',
            customer_email='wh@example.com',
            shipping_address='Москва',
            total_amount=Decimal('1000.00'),
        )
        created = fake.create_payment(
            amount=Decimal('1000.00'),
            description='Part 1',
            return_url='https://example.com/return',
            metadata={'order_id': str(order.id), 'part_id': '1'},
        )
        part = OrderPayment.objects.create(
            order=order,
            part_index=1,
            seller_id='1',
            seller_name='Мастер НПД',
            seller_inn=VALID_INN_NPD,
            tax_regime='npd',
            items_amount=Decimal('1000.00'),
            amount=Decimal('1000.00'),
            payment_id=created.payment_id,
        )

        rf = RequestFactory()
        registrar = ManualNpdRegistrar(notifier=RecordingEmailNotifier(), record_model=NpdIncomeRecord)

        # Forged webhook (wrong amount) -> HTTP 403
        forged_req = rf.post(
            '/api/webhook/',
            data=json.dumps(
                {
                    'event': 'payment.succeeded',
                    'object': {
                        'id': created.payment_id,
                        'amount': {'value': '1.00', 'currency': 'RUB'},
                        'metadata': {'order_id': str(order.id)},
                    },
                }
            ),
            content_type='application/json',
        )
        forged_resp = yookassa_webhook_handler(
            forged_req,
            order_model=Order,
            order_payment_model=OrderPayment,
            npd_registrar=registrar,
        )
        assert forged_resp.status_code == 403
        order.refresh_from_db()
        assert order.status == 'pending'

        # Valid webhook -> HTTP 200, order paid, NPD income record created
        valid_req = rf.post(
            '/api/webhook/',
            data=json.dumps(
                {
                    'event': 'payment.succeeded',
                    'object': {
                        'id': created.payment_id,
                        'amount': {'value': '1000.00', 'currency': 'RUB'},
                        'metadata': {'order_id': str(order.id)},
                    },
                }
            ),
            content_type='application/json',
        )
        valid_resp = yookassa_webhook_handler(
            valid_req,
            order_model=Order,
            order_payment_model=OrderPayment,
            npd_registrar=registrar,
        )
        assert valid_resp.status_code == 200
        order.refresh_from_db()
        part.refresh_from_db()
        assert part.payment_status == 'succeeded'
        assert order.status == 'paid'
        assert NpdIncomeRecord.objects.filter(payment_id=created.payment_id).exists()
    finally:
        set_payment_provider(None)

