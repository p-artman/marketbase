"""Console EmailNotifier — logs messages (local/dev default)."""

from __future__ import annotations

from decimal import Decimal
import logging

from market_base.notifications.protocol import OrderEmailPayload

logger = logging.getLogger(__name__)


class ConsoleEmailNotifier:
    def send_order_confirmation(self, payload: OrderEmailPayload) -> None:
        logger.info(
            'ORDER CONFIRMATION -> %s | order #%s | %s %s | %s',
            payload.to_email,
            payload.order_id,
            payload.total_amount,
            payload.currency,
            payload.items_summary,
        )

    def send_payment_receipt(
        self,
        payload: OrderEmailPayload,
        *,
        payment_id: str = '',
    ) -> None:
        logger.info(
            'PAYMENT RECEIPT -> %s | order #%s | payment %s | %s %s',
            payload.to_email,
            payload.order_id,
            payment_id,
            payload.total_amount,
            payload.currency,
        )

    def send_delivery_status(
        self,
        payload: OrderEmailPayload,
        *,
        status_display: str = '',
        provider: str = '',
    ) -> None:
        logger.info(
            'DELIVERY STATUS -> %s | order #%s | %s | %s | track=%s',
            payload.to_email,
            payload.order_id,
            provider,
            status_display,
            payload.tracking_number,
        )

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
        logger.info(
            'SELLER DISPATCH REMINDER -> %s | seller=%s | order #%s (%s) | %s %s | wh=%s | days=%s | %s',
            to_email,
            seller_name,
            order_id,
            sub_order_ref,
            total_amount,
            currency,
            warehouse_info,
            dispatch_days,
            items_summary,
        )
