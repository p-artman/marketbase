# Design: CDEK Nalchik Fix & Shared Seller/PVZ Metadata

- `_normalize_city_query()` strips whitespace, leading `г.` / `город `, and trailing `, <region>`; `_city_key()` folds lowercase and `ё -> е`.
- `CdekProvider.get_pickup_points()` queries `/v2/deliverypoints` strictly with `country_code` + `city_code` (never invalid `city`), falls back to legacy `pvzlist/v1/json` only when v2 returns empty for `RU`, and falls back to `_FALLBACK_PVZ_BY_CITY` (uncached) when both return empty or fail.
- `AbstractSeller` keeps backward-compatible field schemas while enriching `help_text` in Russian.
- `AbstractWarehouse` sets `Meta.verbose_name = 'Пункт отправки (ПВЗ)'` and generates forward migration `0006` in `examples/demo_shop`.
