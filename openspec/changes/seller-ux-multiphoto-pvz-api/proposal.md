# Proposal: Seller UX, CDEK Nalchik PVZ Fix, and Drop-Off Localization (`seller-ux-multiphoto-pvz-api`)

Stage 1 shared `marketbase` foundation supporting the ArtMarket 10-point upgrade:
1. Fix CDEK city normalization and pickup-point lookup for «Нальчик» (valid `/v2/deliverypoints?city_code=` call order + deterministic non-cached offline/sandbox fallback catalog including `NLCH9`, `NLCH1`, `NLCH4`, `NLCH12`).
2. Add plain-Russian `help_text` on `AbstractSeller.default_vat_rate` and `AbstractSeller.yookassa_shop_id`.
3. Separate drop-off terminology **«Пункты отправки (ПВЗ)»** from future **«Склады отгрузки»** in `AbstractWarehouse` and `seller_wizard`, with forward migration in `examples/demo_shop`.
