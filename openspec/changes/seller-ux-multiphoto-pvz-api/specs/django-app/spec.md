# Delta Specification: django-app

## ADDED Requirements

### Requirement: Plain-Russian Seller Field Hints and Drop-Off PVZ Terminology
`AbstractSeller` MUST expose plain-Russian `help_text` for `default_vat_rate` and `yookassa_shop_id`, and `AbstractWarehouse` MUST use `'Пункт отправки (ПВЗ)'` / `'Пункты отправки (ПВЗ)'` as verbose names.

#### Scenario: Demo shop models carry updated Russian metadata
- **GIVEN** the concrete `Seller` and `Warehouse` models in `examples/demo_shop`
- **WHEN** field `help_text` and `Meta.verbose_name` are read
- **THEN** `default_vat_rate.help_text`, `yookassa_shop_id.help_text`, and `Warehouse._meta.verbose_name` MUST match the seller UX contract.
