# Delivery Integrations Delta Specification

> **Change ID:** `delivery-payments-integrations-phases`

## ADDED Requirements

### Requirement: Dynamic RU and BY Carrier Registry
The delivery registry MUST default to `('cdek', 'russian_post', 'ozon_delivery')`, exclude deprecated `boxberry` by default, and filter active providers by `country_code` (`RU` / `BY`).

#### Scenario: Belarus query filters out RU-only providers
- **GIVEN** `ENABLED_DELIVERY_PROVIDERS='cdek,russian_post,ozon_delivery'`
- **WHEN** `get_enabled_delivery_providers(country_code='BY')` runs
- **THEN** only `['cdek', 'russian_post']` MUST be returned.

### Requirement: Pickup Point Geolocation Coordinates
Carrier adapters (`cdek`, `russian_post`, `ozon_delivery`, `fake`) SHALL return float `lat` and `lon` coordinates on pickup point dicts when available so Web clients can plot interactive Leaflet/OSM markers.

#### Scenario: Offline fallback pickup points include coordinates
- **GIVEN** `RussianPostProvider`, `OzonDeliveryProvider`, and `FakeDeliveryProvider`
- **WHEN** `get_pickup_points()` is invoked for Moscow or Nalchik offline
- **THEN** each returned pickup point MUST carry numeric `lat` and `lon` fields.
