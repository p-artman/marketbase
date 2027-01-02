# Design: Tools Hub UI, Seller Onboarding Wizard & First-Run Auto-Init

## Architecture
- **Zero schema churn:** Demo records use explicit `[ДЕМО-МАСТЕР]` names, dedicated valid-checksum INN `500100732322`, `DEMO_PAYMENT_ID='demo-wizard-pay-2027-0001'`, and `is_default=False`. No database migrations are required.
- **Dynamic model discovery:** `discover_store_models()` resolves concrete models inheriting from `market_base.django_app.models.Abstract*` (plus name fallbacks for `SellerProfile` and `WarehouseCarrierConfig`), allowing both `marketbase/examples/demo_shop` and `artmarket` to share one engine.
- **Non-destructive cleanup:** `remove_safe_demo_records()` deletes in reverse FK dependency order inside `transaction.atomic()`, protecting any demo product referenced by a non-demo `OrderItem` and any demo category/warehouse/seller/profile still referenced by real data.
- **Unified shell:** `build_tools_shell_context()` feeds `_tools_shell.html` across `/admin/seller-wizard/`, `/admin/service-setup/`, and `/admin/database-tools/` with live readiness percent and active demo count badges.
- **Launcher safety:** `resolve_runtime_environment()` snapshots caller `DJANGO_SETTINGS_MODULE` before defaults, checks `is_port_open()` before running migrations or binding, skips all side effects under `--check-only`, and never embeds default passwords.
