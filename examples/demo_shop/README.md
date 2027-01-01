# Demo Shop — Reference Implementation using `marketbase`

This is a minimal reference marketplace shop built on top of the `marketbase` library.
It demonstrates:
1. Inheriting models from `market_base.django_app.models`: `AbstractSeller`, `AbstractWarehouse`, `AbstractCategory`, `AbstractProduct`, `AbstractOrder`, `AbstractOrderItem`, `AbstractOrderPayment`, `AbstractNpdIncomeRecord`, `AbstractMessengerCart`.
2. Binding concrete `Seller` to `Product` via `ForeignKey` (with automatic `get_seller()` resolution and 422-FZ NPD validation).
3. Multi-seller seeding (`manage.py seed_demo`): a self-employed seller (NPD) and an IE seller (USN Income) with linked products.
4. Reusing base admin interfaces (`BaseSellerAdmin`, `BaseProductAdmin`, `BaseOrderAdmin`, `BaseOrderPaymentInline`, `BaseNpdIncomeRecordAdmin`).
5. Using `BaseCart` for session + messenger persistence, delivery calculation (CDEK/Boxberry/5Post), and verified YooKassa webhooks.

## Running the Demo

```bash
cd examples/demo_shop
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 8000
```
