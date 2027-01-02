"""Base abstract models for marketplace sellers, products, categories, orders, payments and carts."""

from __future__ import annotations

import hmac
import os
import secrets
from decimal import Decimal
from typing import Any, Callable, Optional

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from market_base.core.tax import (
    BuyerType,
    PaymentSubjectType,
    SellerType,
    TaxRegime,
    VatRate,
    validate_inn,
)


def generate_order_access_token() -> str:
    """Generate a cryptographically random URL-safe order access token (~192 bits entropy)."""
    return secrets.token_urlsafe(24)


def validate_inn_field(value: str) -> None:
    """Django field validator for Russian 10- or 12-digit INN checksum."""
    try:
        validate_inn(value)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def validate_secret_ref_field(value: str) -> None:
    """Django field validator ensuring secret references never hold plaintext secrets."""
    from market_base.core.secrets import validate_secret_ref

    try:
        validate_secret_ref(value, allow_empty=True)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


class AbstractCategory(models.Model):
    """Abstract category model for organizing items."""

    name = models.CharField(max_length=100, unique=True, verbose_name='Название категории')
    description = models.TextField(blank=True, verbose_name='Описание')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')

    class Meta:
        abstract = True
        verbose_name = 'Категория'
        verbose_name_plural = 'Категории'
        ordering = ['name']

    def __str__(self):
        return self.name


class AbstractSeller(models.Model):
    """Abstract seller model with legal status, INN validation, tax regime, and secret references.

    Payment secret keys MUST NEVER be stored in plaintext in the database.
    Store only ``yookassa_shop_id`` and either an environment variable name
    (``yookassa_secret_env_var``) or an external secret store reference
    (``yookassa_secret_ref``).
    """

    SELLER_TYPE_CHOICES = SellerType.choices()
    TAX_REGIME_CHOICES = TaxRegime.choices()
    VAT_RATE_CHOICES = VatRate.choices()

    name = models.CharField(max_length=200, verbose_name='Название продавца')
    seller_type = models.CharField(
        max_length=32,
        choices=SELLER_TYPE_CHOICES,
        default=SellerType.SELF_EMPLOYED.value,
        verbose_name='Тип продавца',
    )
    inn = models.CharField(
        max_length=12,
        validators=[validate_inn_field],
        verbose_name='ИНН',
        help_text='10 цифр для юридических лиц, 12 цифр для физлиц, ИП и самозанятых',
    )
    tax_regime = models.CharField(
        max_length=32,
        choices=TAX_REGIME_CHOICES,
        default=TaxRegime.NPD.value,
        verbose_name='Налоговый режим',
    )
    default_vat_rate = models.CharField(
        max_length=16,
        choices=VAT_RATE_CHOICES,
        default=VatRate.NONE.value,
        verbose_name='Ставка НДС по умолчанию',
        help_text=(
            'Для самозанятых на НПД и большинства ИП на УСН/ПСН выберите «Без НДС». '
            'Ставки 5% и 7% применяются ИП/ООО на УСН при превышении лимита дохода, '
            '10% и 22% — на ОСН (общей системе налогообложения).'
        ),
    )
    email = models.EmailField(
        blank=True,
        verbose_name='Email продавца',
        help_text='Используется для уведомлений (в том числе задач регистрации дохода НПД)',
    )
    is_active = models.BooleanField(default=True, verbose_name='Активен')

    # Payment credentials references (never store secret keys in plaintext in DB)
    yookassa_shop_id = models.CharField(
        max_length=64,
        blank=True,
        verbose_name='ID магазина ЮKassa (shop_id)',
        help_text=(
            'Числовой идентификатор магазина из личного кабинета ЮKassa '
            '(раздел «Настройки» → «Магазин», например: 1133563). '
            'Оставьте пустым, если принимаете оплату через другого провайдера (Robokassa, Т-Касса, Prodamus).'
        ),
    )
    yookassa_secret_env_var = models.CharField(
        max_length=128,
        blank=True,
        verbose_name='Переменная окружения секрета ЮKassa',
        help_text='Имя переменной окружения с секретным ключом магазина (сам ключ в БД не хранится)',
    )
    yookassa_secret_ref = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Ссылка на секрет в хранилище',
        help_text='Опциональная ссылка во внешнем хранилище секретов (например, env://VAR или vault://...)',
    )
    yookassa_account_id = models.CharField(
        max_length=64,
        blank=True,
        verbose_name='ID получателя для сплитования ЮKassa (account_id)',
        help_text='Идентификатор получателя для SplitPaymentsRouting (transfers.account_id / on_behalf_of)',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        abstract = True
        verbose_name = 'Продавец'
        verbose_name_plural = 'Продавцы'
        ordering = ['name']

    def __str__(self) -> str:
        return f'{self.name} ({self.get_seller_type_display()})'

    def get_tax_regime(self) -> TaxRegime:
        return TaxRegime.from_value(self.tax_regime)

    def get_yookassa_account_id(self) -> str:
        return (self.yookassa_account_id or self.yookassa_shop_id or '').strip()

    def get_yookassa_secret_key(
        self,
        secret_resolver: Optional[Callable[[str], str]] = None,
    ) -> str:
        """Resolve YooKassa secret key from env var, Fernet ref, or external secret store."""
        ref = (self.yookassa_secret_ref or '').strip()
        if ref:
            if ref.startswith(('env://', 'fernet://')):
                from market_base.core.secrets import resolve_secret_ref

                return resolve_secret_ref(ref, secret_resolver=secret_resolver)
            elif secret_resolver is not None:
                secret = (secret_resolver(ref) or '').strip()
                if secret:
                    return secret
            else:
                raise ValueError(
                    f'Для разрешения ссылки секрета {ref!r} требуется secret_resolver '
                    '(или используйте префикс env:// / fernet://).'
                )

        env_var = (self.yookassa_secret_env_var or '').strip()
        if env_var:
            secret = os.getenv(env_var, '').strip()
            if secret:
                return secret
            raise ValueError(
                f'Переменная окружения {env_var!r} для продавца {self.name!r} не задана или пуста.'
            )

        raise ValueError(
            f'У продавца {self.name!r} не задана ссылка на секретный ключ ЮKassa '
            '(yookassa_secret_env_var или yookassa_secret_ref).'
        )

    def clean(self) -> None:
        super().clean()
        errors: dict[str, list[str]] = {}
        try:
            self.inn = validate_inn(self.inn, seller_type=self.seller_type)
        except ValueError as exc:
            errors.setdefault('inn', []).append(str(exc))

        try:
            regime = TaxRegime.from_value(self.tax_regime)
        except ValueError as exc:
            errors.setdefault('tax_regime', []).append(str(exc))
            regime = None

        if regime is not None:
            if self.seller_type == SellerType.SELF_EMPLOYED.value and regime != TaxRegime.NPD:
                errors.setdefault('tax_regime', []).append(
                    'Самозанятый может применять только налоговый режим НПД.'
                )
            if self.seller_type == SellerType.LEGAL_ENTITY.value and regime in (
                TaxRegime.NPD,
                TaxRegime.PATENT,
            ):
                errors.setdefault('tax_regime', []).append(
                    'Юридическое лицо не может применять режимы НПД или ПСН (Патент).'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        super().save(*args, **kwargs)


class AbstractWarehouse(models.Model):
    """Abstract warehouse / shipping origin location."""

    name = models.CharField(max_length=150, verbose_name='Название пункта отправки (ПВЗ)')
    city = models.CharField(max_length=100, default='Москва', verbose_name='Город отправки')
    city_code = models.PositiveIntegerField(null=True, blank=True, verbose_name='Код города (СДЭК)')
    address = models.CharField(max_length=255, blank=True, verbose_name='Адрес пункта отправки (ПВЗ)')
    pvz_code = models.CharField(
        max_length=64,
        blank=True,
        verbose_name='Код ПВЗ (СДЭК) для отправки',
        help_text='Код ПВЗ отправления (например, NLCH9). Не путать со складом хранения остатков.',
    )
    postal_code = models.CharField(max_length=20, blank=True, verbose_name='Индекс')
    supported_providers = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Службы доставки пункта отправки (ПВЗ)',
        help_text='Список подключенных служб доставки: cdek, russian_post, ozon_delivery, yandex_delivery, fivepost',
    )
    is_default = models.BooleanField(default=False, verbose_name='Основной пункт отправки (ПВЗ) по умолчанию')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')

    class Meta:
        abstract = True
        verbose_name = 'Пункт отправки (ПВЗ)'
        verbose_name_plural = 'Пункты отправки (ПВЗ)'

    def __str__(self):
        return f'{self.name} ({self.city})'

    def get_supported_providers(self) -> list[str]:
        if self.supported_providers:
            return list(self.supported_providers)
        from market_base.delivery.factory import get_enabled_delivery_providers

        return get_enabled_delivery_providers()


class AbstractProduct(models.Model):
    """Abstract product model with pricing, stock, weight, tax/VAT settings, and NPD compliance flags.

    To bind products to a concrete ``Seller`` model in your store project, add a ForeignKey
    in your subclass just like ``category``::

        class Product(AbstractProduct):
            category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='products')
            seller = models.ForeignKey(Seller, on_delete=models.PROTECT, related_name='products')

    ``get_seller()`` automatically returns ``self.seller`` when present (or ``None`` in
    legacy single-seller projects without a seller FK).
    """

    VAT_RATE_CHOICES = VatRate.choices()
    PAYMENT_SUBJECT_CHOICES = PaymentSubjectType.choices()

    name = models.CharField(max_length=200, verbose_name='Название товара')
    description = models.TextField(verbose_name='Описание')
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
        verbose_name='Цена',
    )
    image = models.ImageField(upload_to='products/', blank=True, null=True, verbose_name='Изображение')
    stock_quantity = models.PositiveIntegerField(default=1, verbose_name='Количество на складе')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    weight_grams = models.PositiveIntegerField(
        default=500,
        verbose_name='Вес (г)',
        help_text='Вес посылки для расчёта доставки',
    )
    length_mm = models.PositiveIntegerField(
        default=200,
        verbose_name='Длина упаковки (мм)',
        help_text='Габарит длины для Ozon Доставки / Почты России / СДЭК',
    )
    width_mm = models.PositiveIntegerField(
        default=150,
        verbose_name='Ширина упаковки (мм)',
        help_text='Габарит ширины для Ozon Доставки / Почты России / СДЭК',
    )
    height_mm = models.PositiveIntegerField(
        default=100,
        verbose_name='Высота упаковки (мм)',
        help_text='Габарит высоты для Ozon Доставки / Почты России / СДЭК',
    )
    is_fragile = models.BooleanField(
        default=False,
        verbose_name='Хрупкий товар',
        help_text='Передаёт отметку «Осторожно / Хрупкое» службам доставки',
    )
    disabled_delivery_providers = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Отключенные службы доставки',
        help_text='Службы доставки, принудительно отключенные для данного товара',
    )
    vat_rate = models.CharField(
        max_length=16,
        choices=VAT_RATE_CHOICES,
        blank=True,
        default='',
        verbose_name='Ставка НДС товара',
        help_text='Опционально переопределяет ставку НДС продавца по умолчанию',
    )
    payment_subject = models.CharField(
        max_length=32,
        choices=PAYMENT_SUBJECT_CHOICES,
        default=PaymentSubjectType.COMMODITY.value,
        verbose_name='Признак предмета расчёта',
    )
    # 422-FZ NPD compliance flags
    is_excisable = models.BooleanField(
        default=False,
        verbose_name='Подакцизный товар',
        help_text='Запрещён к продаже самозанятыми на НПД (422-ФЗ)',
    )
    requires_marking = models.BooleanField(
        default=False,
        verbose_name='Подлежит обязательной маркировке',
        help_text='Товары с обязательной маркировкой запрещены для НПД (422-ФЗ)',
    )
    is_resale = models.BooleanField(
        default=False,
        verbose_name='Перепродажа чужого товара',
        help_text='Самозанятый на НПД может продавать только товары собственного производства (422-ФЗ)',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    PLACEHOLDER_IMAGE = '/static/marketplace/images/placeholder.jpg'

    class Meta:
        abstract = True
        verbose_name = 'Товар'
        verbose_name_plural = 'Товары'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} - {self.price} RUB'

    def get_seller(self) -> Optional[Any]:
        """Return the concrete Seller linked to this product, or None if not attached.

        Projects attach a seller by declaring ``seller = models.ForeignKey(Seller, ...)``
        on their concrete ``Product`` subclass, mirroring how ``category`` is attached.
        """
        return getattr(self, 'seller', None)

    def get_effective_vat_rate(self) -> str:
        """Return product-level VAT rate if set, else seller default VAT rate, else 'none'."""
        if (self.vat_rate or '').strip():
            return self.vat_rate
        seller = self.get_seller()
        if seller is not None:
            seller_vat = (getattr(seller, 'default_vat_rate', '') or '').strip()
            if seller_vat:
                return seller_vat
        return VatRate.NONE.value

    def clean(self) -> None:
        super().clean()
        seller = self.get_seller()
        if seller is None:
            return
        raw_regime = getattr(seller, 'tax_regime', '')
        if not raw_regime:
            return
        regime = TaxRegime.from_value(raw_regime)
        if regime == TaxRegime.NPD:
            errors: dict[str, list[str]] = {}
            if self.is_excisable:
                errors.setdefault('is_excisable', []).append(
                    'Товар продавца на НПД (самозанятого) не может быть подакцизным (422-ФЗ).'
                )
            if self.requires_marking:
                errors.setdefault('requires_marking', []).append(
                    'Товар продавца на НПД (самозанятого) не может подлежать обязательной маркировке (422-ФЗ).'
                )
            if self.is_resale:
                errors.setdefault('is_resale', []).append(
                    'Товар продавца на НПД (самозанятого) не может быть перепродажей чужого товара (422-ФЗ).'
                )
            if errors:
                raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        super().save(*args, **kwargs)

    @property
    def image_url(self) -> str:
        """Return uploaded image URL or static placeholder."""
        if self.image and getattr(self.image, 'name', None):
            try:
                return self.image.url
            except ValueError:
                pass
        return self.PLACEHOLDER_IMAGE

    @property
    def is_in_stock(self) -> bool:
        return self.stock_quantity > 0

    def get_effective_delivery_providers(self) -> list[str]:
        """Return active delivery providers based on warehouse minus disabled."""
        warehouse = getattr(self, 'warehouse', None)
        if warehouse and hasattr(warehouse, 'get_supported_providers'):
            base = warehouse.get_supported_providers()
        else:
            from market_base.delivery.factory import get_enabled_delivery_providers

            base = get_enabled_delivery_providers()
        disabled = set(self.disabled_delivery_providers or [])
        return [p for p in base if p not in disabled]


class AbstractMessengerCart(models.Model):
    """Abstract cart persistent storage across WebView resets keyed by messenger identity."""

    platform = models.CharField(max_length=32, verbose_name='Платформа')
    user_id = models.BigIntegerField(verbose_name='ID пользователя')
    items = models.JSONField(default=dict, blank=True, verbose_name='Позиции корзины')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлена')

    class Meta:
        abstract = True
        verbose_name = 'Корзина мессенджера'
        verbose_name_plural = 'Корзины мессенджеров'

    def __str__(self):
        return f'{self.platform}:{self.user_id} ({len(self.items or {})} skus)'


class AbstractOrder(models.Model):
    """Abstract order model for customer purchases, payment and delivery states."""

    STATUS_CHOICES = [
        ('pending', 'Ожидает оплаты'),
        ('confirmed', 'Подтверждён'),
        ('partially_paid', 'Частично оплачен'),
        ('paid', 'Оплачен'),
        ('processing', 'В обработке'),
        ('shipped', 'Отправлен'),
        ('delivered', 'Доставлен'),
        ('partially_refunded', 'Частично возвращён'),
        ('refunded', 'Возвращён'),
        ('cancelled', 'Отменён'),
    ]

    PAYMENT_STATUS_NAMES = {
        'pending': 'Ожидает оплаты',
        'partially_paid': 'Частично оплачено',
        'succeeded': 'Оплачено',
        'canceled': 'Отменено',
        'cancelled': 'Отменено',
        'waiting_for_capture': 'Авторизовано',
        'partially_refunded': 'Частичный возврат',
        'refunded': 'Возвращено',
    }

    BUYER_TYPE_CHOICES = BuyerType.choices()

    @property
    def payment_status_display(self) -> str:
        return self.PAYMENT_STATUS_NAMES.get(self.payment_status, self.payment_status)

    telegram_user_id = models.BigIntegerField(null=True, blank=True, verbose_name='ID пользователя в мессенджере')
    telegram_username = models.CharField(max_length=100, blank=True, verbose_name='Имя пользователя')
    telegram_first_name = models.CharField(max_length=100, blank=True, verbose_name='Имя')
    telegram_last_name = models.CharField(max_length=100, blank=True, verbose_name='Фамилия')
    messenger_platform = models.CharField(max_length=32, default='telegram', verbose_name='Платформа мессенджера')

    # Customer contact info
    buyer_type = models.CharField(
        max_length=20,
        choices=BUYER_TYPE_CHOICES,
        default=BuyerType.INDIVIDUAL.value,
        verbose_name='Тип покупателя',
    )
    customer_name = models.CharField(max_length=200, verbose_name='Имя покупателя')
    customer_phone = models.CharField(max_length=20, verbose_name='Телефон покупателя')
    customer_email = models.EmailField(blank=True, verbose_name='Email покупателя')
    shipping_address = models.TextField(verbose_name='Адрес доставки')
    shipping_city = models.CharField(max_length=100, blank=True, verbose_name='Город доставки')
    shipping_postal_code = models.CharField(max_length=20, blank=True, verbose_name='Почтовый индекс')

    # Financial and status
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Общая сумма')
    shipping_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Стоимость доставки',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='Статус заказа')

    # Payment tracking (single-seller legacy & aggregated summary)
    access_token = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        default=generate_order_access_token,
        editable=False,
        verbose_name='Токен доступа к заказу',
    )
    payment_provider = models.CharField(
        max_length=32,
        blank=True,
        default='yookassa',
        verbose_name='Платёжный провайдер',
    )
    payment_id = models.CharField(max_length=100, blank=True, db_index=True, verbose_name='ID платежа')
    payment_status = models.CharField(max_length=20, default='pending', verbose_name='Статус оплаты')
    payment_url = models.URLField(blank=True, verbose_name='Ссылка на оплату')

    # Delivery tracking
    delivery_provider = models.CharField(max_length=32, blank=True, verbose_name='Служба доставки')
    delivery_rate_id = models.CharField(max_length=64, blank=True, verbose_name='Код тарифа доставки')
    delivery_service_name = models.CharField(max_length=200, blank=True, verbose_name='Название тарифа доставки')
    tracking_number = models.CharField(max_length=100, blank=True, verbose_name='Трек-номер')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        abstract = True
        verbose_name = 'Заказ'
        verbose_name_plural = 'Заказы'
        ordering = ['-created_at']

    def __str__(self):
        return f'Order #{self.id} - {self.customer_name}'

    def verify_access_token(self, candidate: Optional[str]) -> bool:
        """Constant-time check for order access token."""
        if not candidate or not self.access_token:
            return False
        return hmac.compare_digest(
            str(candidate).encode('utf-8'),
            str(self.access_token).encode('utf-8'),
        )

    def recalculate_status_from_parts(
        self,
        parts: Optional[list[Any]] = None,
        *,
        save: bool = True,
    ) -> str:
        """Recalculate aggregate order status and payment_status from seller sub-order parts."""
        from market_base.payments.splitting import compute_order_status_from_parts

        if parts is None:
            manager = getattr(self, 'payments', None) or getattr(self, 'order_payments', None)
            parts = list(manager.all()) if manager is not None else []
        order_status, payment_status = compute_order_status_from_parts(parts)
        self.status = order_status
        self.payment_status = payment_status
        if save and self.pk is not None:
            self.save(update_fields=['status', 'payment_status', 'updated_at'])
        return order_status


class AbstractOrderItem(models.Model):
    """Abstract individual items in an order, storing immutable seller/tax snapshot at purchase time."""

    quantity = models.PositiveIntegerField(verbose_name='Количество')
    price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена за единицу')

    # Immutable seller & tax snapshot at purchase time
    seller_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name='ID продавца (снимок)',
    )
    seller_name = models.CharField(
        max_length=200,
        blank=True,
        default='',
        verbose_name='Название продавца (снимок)',
    )
    seller_inn = models.CharField(
        max_length=12,
        blank=True,
        default='',
        verbose_name='ИНН продавца (снимок)',
    )
    tax_regime = models.CharField(
        max_length=32,
        blank=True,
        default='',
        verbose_name='Налоговый режим (снимок)',
    )
    vat_rate = models.CharField(
        max_length=16,
        blank=True,
        default='',
        verbose_name='Ставка НДС (снимок)',
    )
    payment_subject = models.CharField(
        max_length=32,
        blank=True,
        default=PaymentSubjectType.COMMODITY.value,
        verbose_name='Признак предмета расчёта (снимок)',
    )

    class Meta:
        abstract = True
        verbose_name = 'Позиция заказа'
        verbose_name_plural = 'Позиции заказа'

    @property
    def total_price(self):
        return self.quantity * self.price

    def snapshot_from_product(self, product: Optional[Any] = None, *, overwrite: bool = False) -> None:
        """Capture seller_id, INN, tax_regime, VAT rate, and payment_subject from product/seller."""
        prod = product if product is not None else getattr(self, 'product', None)
        if prod is None:
            return
        seller = prod.get_seller() if hasattr(prod, 'get_seller') else getattr(prod, 'seller', None)

        if seller is not None:
            if overwrite or not self.seller_id:
                pk = getattr(seller, 'pk', None)
                self.seller_id = str(pk) if pk is not None else str(getattr(seller, 'id', ''))
            if overwrite or not self.seller_name:
                self.seller_name = str(getattr(seller, 'name', '') or '')
            if overwrite or not self.seller_inn:
                self.seller_inn = str(getattr(seller, 'inn', '') or '')
            if overwrite or not self.tax_regime:
                self.tax_regime = str(getattr(seller, 'tax_regime', '') or '')

        if overwrite or not self.vat_rate:
            if hasattr(prod, 'get_effective_vat_rate'):
                self.vat_rate = prod.get_effective_vat_rate()
            else:
                self.vat_rate = str(getattr(prod, 'vat_rate', '') or VatRate.NONE.value)

        if overwrite or not self.payment_subject:
            self.payment_subject = str(
                getattr(prod, 'payment_subject', PaymentSubjectType.COMMODITY.value)
                or PaymentSubjectType.COMMODITY.value
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk is None and getattr(self, 'product', None) is not None:
            self.snapshot_from_product(overwrite=False)
        super().save(*args, **kwargs)


class AbstractOrderPayment(models.Model):
    """Per-seller payment part (SellerSubOrder) for multi-seller order splitting."""

    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Ожидает оплаты'),
        ('waiting_for_capture', 'Авторизовано'),
        ('succeeded', 'Оплачено'),
        ('canceled', 'Отменено'),
        ('refunded', 'Возвращено'),
    ]

    RECEIPT_STATUS_CHOICES = [
        ('not_required', 'Не требуется'),
        ('pending', 'Ожидает регистрации'),
        ('registered', 'Зарегистрирован'),
        ('failed', 'Ошибка регистрации'),
        ('annulled', 'Аннулирован'),
    ]

    part_index = models.PositiveIntegerField(default=1, verbose_name='Номер части заказа')
    seller_id = models.CharField(max_length=64, blank=True, default='', verbose_name='ID продавца')
    seller_name = models.CharField(max_length=200, blank=True, default='', verbose_name='Продавец')
    seller_inn = models.CharField(max_length=12, blank=True, default='', verbose_name='ИНН продавца')
    tax_regime = models.CharField(
        max_length=32,
        choices=TaxRegime.choices(),
        default=TaxRegime.NPD.value,
        verbose_name='Налоговый режим',
    )

    items_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Сумма товаров',
    )
    shipping_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Стоимость доставки',
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Сумма части заказа',
    )
    currency = models.CharField(max_length=8, default='RUB', verbose_name='Валюта')

    payment_provider = models.CharField(
        max_length=32,
        blank=True,
        default='yookassa',
        verbose_name='Платёжный провайдер',
    )
    payment_id = models.CharField(max_length=100, blank=True, default='', db_index=True, verbose_name='ID платежа')
    payment_status = models.CharField(
        max_length=32,
        choices=PAYMENT_STATUS_CHOICES,
        default='pending',
        verbose_name='Статус платежа',
    )
    payment_url = models.URLField(blank=True, default='', verbose_name='Ссылка на оплату')
    idempotency_key = models.CharField(
        max_length=128,
        blank=True,
        default='',
        verbose_name='Ключ идемпотентности',
    )
    attempt = models.PositiveIntegerField(default=1, verbose_name='Попытка оплаты')

    receipt_status = models.CharField(
        max_length=20,
        choices=RECEIPT_STATUS_CHOICES,
        default='not_required',
        verbose_name='Статус чека',
    )
    receipt_id = models.CharField(max_length=128, blank=True, default='', verbose_name='ID чека')

    cancellation_reason = models.CharField(
        max_length=128,
        blank=True,
        default='',
        verbose_name='Причина отмены',
    )
    refund_id = models.CharField(max_length=100, blank=True, default='', verbose_name='ID возврата')
    refunded_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Сумма возврата',
    )

    warehouse_id = models.CharField(max_length=64, blank=True, default='', verbose_name='ID склада')
    delivery_provider = models.CharField(max_length=32, blank=True, default='', verbose_name='Служба доставки')
    delivery_service_name = models.CharField(max_length=200, blank=True, default='', verbose_name='Тариф доставки')
    tracking_number = models.CharField(max_length=100, blank=True, default='', verbose_name='Трек-номер')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлена')

    class Meta:
        abstract = True
        verbose_name = 'Часть оплаты заказа (по продавцу)'
        verbose_name_plural = 'Части оплат заказов (по продавцам)'
        ordering = ['part_index', 'id']

    def __str__(self) -> str:
        return f'Part #{self.part_index} ({self.seller_name or self.seller_id}): {self.amount} {self.currency}'

    @property
    def total_amount(self) -> Decimal:
        """Alias matching OrderSellerPart.total_amount without adding a DB column."""
        return self.amount

    def build_idempotency_key(self, order_id: Any, attempt: Optional[int] = None) -> str:
        part_key = self.pk if self.pk is not None else self.part_index
        att = attempt if attempt is not None else self.attempt
        return f'{order_id}:{part_key}:{att}'


AbstractSellerSubOrder = AbstractOrderPayment


class AbstractNpdIncomeRecord(models.Model):
    """Admin task record for registering self-employed (NPD / Мой налог) income and annulments."""

    STATUS_CHOICES = [
        ('pending', 'Ожидает регистрации в «Мой налог»'),
        ('registered', 'Зарегистрирован в «Мой налог»'),
        ('annulled', 'Аннулирован (возврат)'),
        ('failed', 'Ошибка регистрации'),
    ]

    order_id = models.CharField(max_length=64, verbose_name='ID заказа')
    part_id = models.CharField(max_length=64, blank=True, default='', verbose_name='ID части заказа')
    payment_id = models.CharField(max_length=100, unique=True, verbose_name='ID платежа')
    seller_id = models.CharField(max_length=64, blank=True, default='', verbose_name='ID продавца')
    seller_name = models.CharField(max_length=200, blank=True, default='', verbose_name='Продавец')
    seller_inn = models.CharField(max_length=12, blank=True, default='', verbose_name='ИНН продавца')
    seller_email = models.EmailField(blank=True, default='', verbose_name='Email продавца')
    service_name = models.CharField(max_length=255, verbose_name='Наименование дохода / товара')
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Полная сумма дохода (до комиссии)',
    )
    currency = models.CharField(max_length=8, default='RUB', verbose_name='Валюта')
    buyer_type = models.CharField(
        max_length=20,
        choices=BuyerType.choices(),
        default=BuyerType.INDIVIDUAL.value,
        verbose_name='Тип покупателя',
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        verbose_name='Статус чека НПД',
    )
    receipt_id = models.CharField(max_length=128, blank=True, default='', verbose_name='ID чека «Мой налог»')
    annulled_reason = models.CharField(max_length=255, blank=True, default='', verbose_name='Причина аннулирования')
    annulled_at = models.DateTimeField(null=True, blank=True, verbose_name='Дата аннулирования')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлена')

    class Meta:
        abstract = True
        verbose_name = 'Запись дохода НПД'
        verbose_name_plural = 'Записи доходов НПД'
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'НПД {self.payment_id}: {self.amount} {self.currency} ({self.get_status_display()})'


class AbstractWebhookEventLog(models.Model):
    """Idempotency and audit log for incoming payment and delivery webhooks."""

    DIRECTION_CHOICES = [
        ('payment', 'Платёж'),
        ('delivery', 'Доставка'),
    ]

    PROCESSING_STATUS_CHOICES = [
        ('received', 'Получено'),
        ('processing', 'В обработке'),
        ('processed', 'Обработано'),
        ('rejected', 'Отклонено'),
        ('failed', 'Ошибка'),
    ]

    direction = models.CharField(
        max_length=16,
        choices=DIRECTION_CHOICES,
        default='payment',
        verbose_name='Направление',
    )
    provider = models.CharField(max_length=32, verbose_name='Провайдер')
    external_event_id = models.CharField(max_length=191, verbose_name='Внешний ID события')
    payload_hash = models.CharField(max_length=64, blank=True, default='', verbose_name='SHA-256 тела запроса')
    signature_valid = models.BooleanField(default=False, verbose_name='Подпись/источник проверены')
    processing_status = models.CharField(
        max_length=20,
        choices=PROCESSING_STATUS_CHOICES,
        default='received',
        verbose_name='Статус обработки',
    )
    processed_at = models.DateTimeField(null=True, blank=True, verbose_name='Время обработки')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        abstract = True
        verbose_name = 'Событие вебхука'
        verbose_name_plural = 'События вебхуков'
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.direction}:{self.provider}:{self.external_event_id} ({self.processing_status})'


_FORBIDDEN_EXTRA_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        'password',
        'password_1',
        'password_2',
        'secret',
        'secret_key',
        'token',
        'api_key',
    }
)


class AbstractSellerPaymentAccount(models.Model):
    """Per-seller payment gateway credentials reference (never stores plaintext secrets)."""

    PROVIDER_CHOICES = [
        ('yookassa', 'ЮKassa'),
        ('robokassa', 'Robokassa'),
        ('prodamus', 'Prodamus'),
        ('tbank', 'Т-Касса'),
        ('fake', 'Тестовый шлюз'),
    ]

    provider = models.CharField(
        max_length=32,
        choices=PROVIDER_CHOICES,
        verbose_name='Платёжный провайдер',
    )
    merchant_id = models.CharField(
        max_length=128,
        verbose_name='ID магазина / MerchantLogin',
    )
    secret_ref = models.CharField(
        max_length=512,
        validators=[validate_secret_ref_field],
        verbose_name='Ссылка на основной секрет',
        help_text='Только ссылка: env://VAR, vault://path или fernet://<token>',
    )
    secondary_secret_ref = models.CharField(
        max_length=512,
        blank=True,
        default='',
        validators=[validate_secret_ref_field],
        verbose_name='Ссылка на дополнительный секрет',
        help_text='Например, Password#2 для Robokassa (env://, vault:// или fernet://)',
    )
    tax_regime = models.CharField(
        max_length=32,
        choices=TaxRegime.choices(),
        default=TaxRegime.NPD.value,
        verbose_name='Налоговый режим',
    )
    inn = models.CharField(
        max_length=12,
        blank=True,
        default='',
        verbose_name='ИНН продавца',
    )
    extra_config = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='Доп. параметры (без секретов)',
    )
    is_default = models.BooleanField(default=False, verbose_name='Основной аккаунт')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        abstract = True
        verbose_name = 'Платёжный аккаунт продавца'
        verbose_name_plural = 'Платёжные аккаунты продавцов'
        ordering = ['-is_default', 'provider', 'id']

    def __str__(self) -> str:
        return f'{self.provider}:{self.merchant_id}'

    def clean(self) -> None:
        super().clean()
        from market_base.core.secrets import validate_secret_ref

        errors: dict[str, list[str]] = {}
        try:
            self.secret_ref = validate_secret_ref(self.secret_ref, allow_empty=False)
        except ValueError as exc:
            errors.setdefault('secret_ref', []).append(str(exc))

        if (self.secondary_secret_ref or '').strip():
            try:
                self.secondary_secret_ref = validate_secret_ref(
                    self.secondary_secret_ref,
                    allow_empty=True,
                )
            except ValueError as exc:
                errors.setdefault('secondary_secret_ref', []).append(str(exc))

        if (self.inn or '').strip():
            try:
                self.inn = validate_inn(self.inn)
            except ValueError as exc:
                errors.setdefault('inn', []).append(str(exc))

        if isinstance(self.extra_config, dict):
            bad_keys = sorted(
                k
                for k in self.extra_config
                if str(k).strip().lower() in _FORBIDDEN_EXTRA_CONFIG_KEYS
            )
            if bad_keys:
                errors.setdefault('extra_config', []).append(
                    f'Хранение секретов в extra_config запрещено: {", ".join(bad_keys)}.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        super().save(*args, **kwargs)

    def build_provider_config(
        self,
        *,
        secret_resolver: Optional[Callable[[str], str]] = None,
        encryption_key: Optional[str] = None,
        fernet_cls: Optional[Any] = None,
        default_return_url: Optional[str] = None,
    ) -> dict[str, Any]:
        """Build an isolated ``config`` dict for ``get_payment_provider(provider, config=...)``."""
        from market_base.core.secrets import resolve_secret_payload, resolve_secret_ref

        extra = dict(self.extra_config or {})
        prov = (self.provider or '').strip().lower()
        if prov == 'fake':
            return {'shop_id': self.merchant_id or 'fake-shop'}

        primary = resolve_secret_payload(
            self.secret_ref,
            secret_resolver=secret_resolver,
            encryption_key=encryption_key,
            fernet_cls=fernet_cls,
        )

        if prov == 'yookassa':
            secret_key = (
                str(primary.get('secret_key') or primary.get('password') or '')
                if isinstance(primary, dict)
                else str(primary)
            )
            cfg: dict[str, Any] = {
                'shop_id': self.merchant_id,
                'secret_key': secret_key,
                **extra,
            }
            if default_return_url and not cfg.get('default_return_url'):
                cfg['default_return_url'] = default_return_url
            return cfg

        if prov == 'robokassa':
            if isinstance(primary, dict):
                pw1 = str(primary.get('password_1') or '')
                pw2 = str(primary.get('password_2') or '')
            else:
                pw1 = str(primary)
                pw2 = ''
            if (self.secondary_secret_ref or '').strip():
                pw2 = resolve_secret_ref(
                    self.secondary_secret_ref,
                    secret_resolver=secret_resolver,
                    encryption_key=encryption_key,
                    fernet_cls=fernet_cls,
                )
            if not pw1 or not pw2:
                raise ValueError(
                    'Для Robokassa требуются password_1 и password_2 (через secondary_secret_ref или JSON).'
                )
            return {
                'merchant_login': self.merchant_id,
                'password_1': pw1,
                'password_2': pw2,
                **extra,
            }

        if prov == 'prodamus':
            secret_key = (
                str(primary.get('secret_key') or '')
                if isinstance(primary, dict)
                else str(primary)
            )
            shop_url = str(extra.pop('shop_url', '') or self.merchant_id)
            return {
                'shop_url': shop_url,
                'secret_key': secret_key,
                **extra,
            }

        if prov == 'tbank':
            password = (
                str(primary.get('password') or primary.get('secret_key') or '')
                if isinstance(primary, dict)
                else str(primary)
            )
            return {
                'terminal_key': self.merchant_id,
                'password': password,
                **extra,
            }

        return {'merchant_id': self.merchant_id, **extra}


class AbstractSubOrder(models.Model):
    """Explicit per-seller sub-order bound to a master Order and seller origin warehouse."""

    STATUS_CHOICES = [
        ('pending', 'Ожидает оплаты'),
        ('paid', 'Оплачен, ожидает сборки'),
        ('packing', 'В сборке'),
        ('shipped', 'Передан в доставку'),
        ('ready_for_pickup', 'Готов к выдаче в ПВЗ'),
        ('delivered', 'Доставлен'),
        ('cancelled', 'Отменён'),
    ]

    part_index = models.PositiveIntegerField(default=1, verbose_name='Номер подзаказа')
    seller_name = models.CharField(max_length=200, blank=True, default='', verbose_name='Продавец')
    seller_inn = models.CharField(max_length=12, blank=True, default='', verbose_name='ИНН продавца')
    tax_regime = models.CharField(
        max_length=32,
        choices=TaxRegime.choices(),
        default=TaxRegime.NPD.value,
        verbose_name='Налоговый режим',
    )
    items_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Сумма товаров',
    )
    shipping_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Стоимость доставки',
    )
    total_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name='Итого по подзаказу',
    )
    currency = models.CharField(max_length=8, default='RUB', verbose_name='Валюта')
    delivery_provider = models.CharField(max_length=32, blank=True, default='', verbose_name='Служба доставки')
    delivery_mode = models.CharField(max_length=32, blank=True, default='', verbose_name='Режим доставки')
    delivery_pvz_code = models.CharField(max_length=64, blank=True, default='', verbose_name='Код ПВЗ / ОПС')
    delivery_pvz_address = models.TextField(blank=True, default='', verbose_name='Адрес ПВЗ / ОПС')
    delivery_rate_id = models.CharField(max_length=64, blank=True, default='', verbose_name='Код тарифа')
    delivery_service_name = models.CharField(max_length=200, blank=True, default='', verbose_name='Тариф доставки')
    tracking_number = models.CharField(
        max_length=100,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Трек-номер',
    )
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        verbose_name='Статус подзаказа',
    )
    dispatch_notified_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Уведомление мастеру отправлено',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        abstract = True
        verbose_name = 'Подзаказ (по продавцу)'
        verbose_name_plural = 'Подзаказы (по продавцам)'
        ordering = ['part_index', 'id']

    def __str__(self) -> str:
        return f'SubOrder #{self.part_index} ({self.seller_name or "seller"}): {self.total_amount} {self.currency}'


class AbstractShipmentRecord(models.Model):
    """Persistent delivery shipment tracking record synchronized via webhooks or polling."""

    NORMALIZED_STATUS_CHOICES = [
        ('created', 'Создано'),
        ('accepted', 'Принято перевозчиком'),
        ('in_transit', 'В пути'),
        ('ready_for_pickup', 'Готово к выдаче в ПВЗ'),
        ('delivered', 'Доставлено'),
        ('returning', 'Возвращается'),
        ('cancelled', 'Отменено'),
    ]

    provider = models.CharField(max_length=32, db_index=True, verbose_name='Служба доставки')
    external_shipment_id = models.CharField(
        max_length=128,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Внешний ID отправления',
    )
    tracking_number = models.CharField(
        max_length=100,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Трек-номер',
    )
    status = models.CharField(
        max_length=32,
        choices=NORMALIZED_STATUS_CHOICES,
        default='created',
        db_index=True,
        verbose_name='Нормализованный статус',
    )
    raw_status = models.CharField(max_length=128, blank=True, default='', verbose_name='Статус провайдера')
    label_file_path = models.CharField(max_length=500, blank=True, default='', verbose_name='Путь к ярлыку PDF')
    label_url = models.URLField(blank=True, default='', verbose_name='Ссылка на ярлык')
    declared_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='Объявленная ценность',
    )
    is_fragile = models.BooleanField(default=False, verbose_name='Хрупкое')
    events_json = models.JSONField(default=list, blank=True, verbose_name='История событий')
    last_synced_at = models.DateTimeField(null=True, blank=True, verbose_name='Последняя синхронизация')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлено')

    class Meta:
        abstract = True
        verbose_name = 'Отправление'
        verbose_name_plural = 'Отправления'
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.provider}:{self.tracking_number or self.external_shipment_id or self.pk} ({self.status})'

    @property
    def is_terminal(self) -> bool:
        return self.status in ('delivered', 'cancelled')
