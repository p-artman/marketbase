"""Add Order.access_token (with backfill), payment_id indexes, and unique NpdIncomeRecord.payment_id."""

from __future__ import annotations

import secrets

from django.db import migrations, models
from market_base.django_app.models import generate_order_access_token


def _backfill_tokens_and_dedupe_npd(apps, schema_editor) -> None:
    db_alias = schema_editor.connection.alias
    Order = apps.get_model('shop', 'Order')
    seen_tokens: set[str] = set(
        Order.objects.using(db_alias)
        .exclude(access_token__isnull=True)
        .exclude(access_token='')
        .values_list('access_token', flat=True)
    )
    for order in Order.objects.using(db_alias).filter(models.Q(access_token__isnull=True) | models.Q(access_token='')):
        tok = secrets.token_urlsafe(24)
        while tok in seen_tokens:
            tok = secrets.token_urlsafe(24)
        seen_tokens.add(tok)
        order.access_token = tok
        order.save(using=db_alias, update_fields=['access_token'])

    NpdIncomeRecord = apps.get_model('shop', 'NpdIncomeRecord')
    seen_pids: set[str] = set()
    for rec in NpdIncomeRecord.objects.using(db_alias).order_by('id'):
        pid = (rec.payment_id or '').strip()
        if not pid:
            rec.payment_id = f'legacy-empty-{rec.id}'
            rec.save(using=db_alias, update_fields=['payment_id'])
            seen_pids.add(rec.payment_id)
        elif pid in seen_pids:
            rec.delete(using=db_alias)
        else:
            seen_pids.add(pid)


class Migration(migrations.Migration):
    dependencies = [
        ('shop', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='order',
            name='access_token',
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=64,
                null=True,
                verbose_name='Токен доступа к заказу',
            ),
        ),
        migrations.AlterField(
            model_name='order',
            name='payment_id',
            field=models.CharField(blank=True, db_index=True, max_length=100, verbose_name='ID платежа'),
        ),
        migrations.AlterField(
            model_name='orderpayment',
            name='payment_id',
            field=models.CharField(blank=True, db_index=True, default='', max_length=100, verbose_name='ID платежа'),
        ),
        migrations.RunPython(_backfill_tokens_and_dedupe_npd, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='order',
            name='access_token',
            field=models.CharField(
                db_index=True,
                default=generate_order_access_token,
                editable=False,
                max_length=64,
                unique=True,
                verbose_name='Токен доступа к заказу',
            ),
        ),
        migrations.AlterField(
            model_name='npdincomerecord',
            name='payment_id',
            field=models.CharField(max_length=100, unique=True, verbose_name='ID платежа'),
        ),
    ]
