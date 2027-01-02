"""Django email backend adapter (SMTP / console / any MAILERS backend)."""

from __future__ import annotations

from decimal import Decimal
import logging

from market_base.notifications.protocol import OrderEmailPayload

logger = logging.getLogger(__name__)


def mask_email(email: str) -> str:
    """Mask email address for 152-FZ compliant logs (e.g. ``a***@example.com``)."""
    raw = (email or '').strip()
    if not raw or '@' not in raw:
        return '***'
    local, domain = raw.split('@', 1)
    prefix = local[:1] if local else '*'
    return f'{prefix}***@{domain}'


class DjangoEmailNotifier:
    """Uses django.core.mail — configure MAILERS (Django 6.1+) or legacy EMAIL_* in settings."""

    def __init__(self, using: str = 'default') -> None:
        self.using = using

    def send_order_confirmation(self, payload: OrderEmailPayload) -> None:
        subject = f'Заказ #{payload.order_id} принят'
        body = (
            f'Здравствуйте, {payload.customer_name}!\n\n'
            f'Ваш заказ #{payload.order_id} оформлен.\n'
            f'Сумма: {payload.total_amount} {payload.currency}\n'
            f'Статус оплаты: {payload.payment_status}\n'
            f'Адрес: {payload.shipping_address}\n'
            f'{payload.items_summary}\n'
        )
        if payload.order_url:
            body += f'\nДетали и статус заказа: {payload.order_url}\n'
        body += '\nСпасибо за покупку!'
        self._send(payload.to_email, subject, body, using=self.using)

    def send_payment_receipt(
        self,
        payload: OrderEmailPayload,
        *,
        payment_id: str = '',
    ) -> None:
        subject = f'Оплата заказа #{payload.order_id} получена'
        body = (
            f'Здравствуйте, {payload.customer_name}!\n\n'
            f'Оплата по заказу #{payload.order_id} прошла успешно.\n'
            f'Сумма: {payload.total_amount} {payload.currency}\n'
            f'ID платежа: {payment_id}\n'
            f'Адрес доставки: {payload.shipping_address}\n'
        )
        if payload.tracking_number:
            body += f'Трек-номер: {payload.tracking_number}\n'
        if payload.order_url:
            body += f'Детали и статус заказа: {payload.order_url}\n'
        body += '\nФискальный чек (если требуется) также формирует платёжный провайдер на указанный email.\n'
        self._send(payload.to_email, subject, body, using=self.using)

    def send_delivery_status(
        self,
        payload: OrderEmailPayload,
        *,
        status_display: str = '',
        provider: str = '',
    ) -> None:
        subject = f'Обновление доставки по заказу #{payload.order_id}'
        body = (
            f'Здравствуйте, {payload.customer_name}!\n\n'
            f'Обновился статус доставки вашего заказа #{payload.order_id}.\n'
        )
        if provider:
            body += f'Служба доставки: {provider}\n'
        if status_display:
            body += f'Текущий статус: {status_display}\n'
        if payload.tracking_number:
            body += f'Трек-номер: {payload.tracking_number}\n'
        if payload.order_url:
            body += f'Отследить заказ: {payload.order_url}\n'
        self._send(payload.to_email, subject, body, using=self.using)

    def send_seller_dispatch_reminder(
        self,
        *,
        to_email: str,
        seller_name: str,
        order_id: str,
        sub_order_ref: str,
        items_summary: str,
        total_amount: Decimal,
        currency: str = 'RUB',
        warehouse_info: str = '',
        dispatch_days: int = 1,
    ) -> None:
        subject = f'Новый оплаченный заказ #{order_id} ({sub_order_ref}) — требуется отгрузка'
        body = (
            f'Здравствуйте, {seller_name}!\n\n'
            f'Подзаказ {sub_order_ref} (заказ #{order_id}) оплачен на сумму {total_amount} {currency}.\n'
        )
        if items_summary:
            body += f'\nСостав подзаказа:\n{items_summary}\n'
        if warehouse_info:
            body += f'\nСклад / пункт сдачи: {warehouse_info}\n'
        body += f'Плановый срок на сборку и отгрузку: {dispatch_days} раб. дн.\n'
        self._send(to_email, subject, body, using=self.using)

    @staticmethod
    def _send(to_email: str, subject: str, body: str, *, using: str = 'default') -> None:
        recipient = (to_email or '').strip()
        if not recipient:
            logger.warning('Skipping email %r: empty recipient address', subject)
            return

        from django.conf import settings
        from django.core.mail import send_mail

        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@market.local')
        masked = mask_email(recipient)
        send_kwargs: dict[str, object] = (
            {'using': using} if hasattr(settings, 'MAILERS') else {'fail_silently': False}
        )
        try:
            send_mail(subject, body, from_email, [recipient], **send_kwargs)
            logger.info('Email sent to %s: %s', masked, subject)
        except Exception:
            logger.exception('Failed to send email to %s: %s', masked, subject)
            raise
