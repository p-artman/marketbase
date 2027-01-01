"""Seed demo_shop with two sellers (NPD self-employed + IE on USN_INCOME) and sample products."""

from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand

from market_base.core.tax import PaymentSubjectType, SellerType, TaxRegime, VatRate
from shop.models import Category, Product, Seller, Warehouse


class Command(BaseCommand):
    help = 'Create two demo sellers (NPD self-employed and IE on USN_INCOME) and sample products.'

    def handle(self, *args, **options):
        cat_art, _ = Category.objects.get_or_create(
            name='Авторские работы',
            defaults={'description': 'Уникальные изделия ручной работы и авторский декор'},
        )
        cat_frames, _ = Category.objects.get_or_create(
            name='Рамы и оформление',
            defaults={'description': 'Багетные рамы и услуги оформления'},
        )

        # Seller 1: Self-employed (NPD) — Stage 1 primary seller
        seller_npd, _ = Seller.objects.update_or_create(
            inn='500100732259',
            defaults={
                'name': 'Мастерская Алины (Самозанятый)',
                'seller_type': SellerType.SELF_EMPLOYED.value,
                'tax_regime': TaxRegime.NPD.value,
                'default_vat_rate': VatRate.NONE.value,
                'email': 'npd-seller@example.com',
                'yookassa_shop_id': 'demo_npd_shop_1',
                'yookassa_secret_env_var': 'YOOKASSA_DEMO_NPD_SECRET',
                'is_active': True,
            },
        )

        # Seller 2: Individual Entrepreneur (USN Income, 5% USN VAT rate example)
        seller_ie, _ = Seller.objects.update_or_create(
            inn='772816897110',
            defaults={
                'name': 'ИП Соколов Багет (УСН)',
                'seller_type': SellerType.INDIVIDUAL_ENTREPRENEUR.value,
                'tax_regime': TaxRegime.USN_INCOME.value,
                'default_vat_rate': VatRate.NONE.value,
                'email': 'ie-seller@example.com',
                'yookassa_shop_id': 'demo_ie_shop_2',
                'yookassa_secret_env_var': 'YOOKASSA_DEMO_IE_SECRET',
                'is_active': True,
            },
        )

        wh_main, _ = Warehouse.objects.get_or_create(
            name='Основной склад',
            city='Москва',
            defaults={
                'address': 'ул. Тверская, д. 1',
                'postal_code': '125009',
                'seller': seller_npd,
                'is_default': True,
                'is_active': True,
            },
        )

        Product.objects.update_or_create(
            name='Картина маслом «Горный рассвет»',
            seller=seller_npd,
            defaults={
                'category': cat_art,
                'warehouse': wh_main,
                'description': 'Авторская живопись на холсте, ручная работа.',
                'price': Decimal('4500.00'),
                'stock_quantity': 1,
                'weight_grams': 900,
                'payment_subject': PaymentSubjectType.COMMODITY.value,
            },
        )
        Product.objects.update_or_create(
            name='Керамическая ваза ручной лепки',
            seller=seller_npd,
            defaults={
                'category': cat_art,
                'warehouse': wh_main,
                'description': 'Изделие собственного производства из шамотной глины.',
                'price': Decimal('2200.00'),
                'stock_quantity': 3,
                'weight_grams': 750,
                'payment_subject': PaymentSubjectType.COMMODITY.value,
            },
        )
        Product.objects.update_or_create(
            name='Дубовая багетная рама 40×50',
            seller=seller_ie,
            defaults={
                'category': cat_frames,
                'warehouse': wh_main,
                'description': 'Рама из массива дуба от ИП на УСН.',
                'price': Decimal('1800.00'),
                'stock_quantity': 5,
                'weight_grams': 600,
                'vat_rate': VatRate.NONE.value,
                'payment_subject': PaymentSubjectType.COMMODITY.value,
            },
        )

        self.stdout.write(
            self.style.SUCCESS(
                f'Demo catalog seeded: sellers={Seller.objects.count()}, products={Product.objects.count()}'
            )
        )
