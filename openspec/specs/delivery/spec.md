# Delivery Providers & Dispatch Schedule Specification

## Purpose
Defines the `DeliveryProvider` protocol, provider registry/factory, offline `FakeDeliveryProvider`, `CdekProvider` (API v2 with pooled HTTP session and TTL cache), `RussianPostProvider`, `OzonDeliveryProvider`, `YandexDeliveryProvider` (NDD B2B API for IE/LLC replacing retired `BoxberryProvider`), `FivePostProvider`, and `DispatchSchedule` timeline calculations.

## Requirements

### Requirement: Delivery Provider Protocol and Registry Factory
The package MUST define `DeliveryRate`, `Shipment`, `TrackingInfo`, and runtime-checkable `DeliveryProvider`, and resolve providers via `get_delivery_provider`, `set_delivery_provider`, and `get_available_providers`.

#### Scenario: Override and resolve fake provider
- **GIVEN** a `FakeDeliveryProvider` registered with `set_delivery_provider()`
- **WHEN** `get_delivery_provider()` is called
- **THEN** the registered instance MUST be returned and satisfy `isinstance(provider, DeliveryProvider)`.

### Requirement: CDEK API v2 Auth Locking, Pooled Session and TTL Cache
`CdekProvider` MUST guard OAuth token refresh with a re-entrant lock, retry once on HTTP `401`, reuse a pooled `requests.Session` with `HTTPAdapter`, and cache non-empty city and pickup-point responses with TTL expiry and `clear_cache()`.

#### Scenario: Repeat city and PVZ queries hit TTL cache
- **GIVEN** a `CdekProvider` backed by mocked `cities` and `deliverypoints` responses
- **WHEN** `autocomplete_cities('Москва')` and `get_pickup_points('Москва')` are called twice each
- **THEN** each upstream endpoint MUST be requested only once until `clear_cache()` is called.

#### Scenario: Upstream HTTP error raises CdekError
- **GIVEN** an HTTP `500` response from CDEK OAuth or API endpoints
- **WHEN** `CdekProvider` performs a request
- **THEN** it MUST raise `CdekError`.

### Requirement: Boxberry Removal and FivePost Fallback Adapter
Retired `BoxberryProvider` (network closed `2025-10-01`) MUST be cleanly removed from `market_base.delivery` and the delivery registry (`get_available_providers(include_deprecated=True)` MUST NOT include `'boxberry'` and `get_delivery_provider('boxberry')` MUST raise `ValueError`). `FivePostProvider` MUST support `FIVEPOST_BASE_URL` and deterministic fallback rates, pickup points, city autocomplete, shipment creation, and tracking.

#### Scenario: Boxberry is unavailable while FivePost satisfies DeliveryProvider
- **GIVEN** the delivery registry and `FivePostProvider`
- **WHEN** `get_delivery_provider('boxberry')` is called and `FivePostProvider` fallback methods are invoked
- **THEN** `get_delivery_provider('boxberry')` MUST raise `ValueError` and `FivePostProvider` MUST return structured `DeliveryProvider` responses.

### Requirement: Yandex Delivery B2B Platform Adapter (IE/LLC)
`YandexDeliveryProvider` (`yandex_delivery`, aliases `yandex`, `yandex-delivery`, `ya_delivery`) MUST target `https://b2b-authproxy.taxi.yandex.net/api/b2b/platform/` in production and `https://b2b.taxi.tst.yandex.net/api/b2b/platform/` in sandbox with Bearer OAuth auth. It MUST restrict destinations to `RU`, implement `pickup-points/list` (with offline `YD_*` float `lat`/`lon` fallback), `offers/create`, `offers/confirm`, `request/info`, `request/cancel`, `request/generate-labels`, and `ORDER_STATUS_UPDATED` webhook verification (shared secret, Bearer, HS256 JWT, or HMAC-SHA256) raising `DeliveryWebhookVerificationError` on invalid credentials.

#### Scenario: Yandex Delivery full lifecycle and webhook verification
- **GIVEN** `YandexDeliveryProvider` with Bearer token and `webhook_secret`
- **WHEN** pickup points, offers, confirmation, tracking, label download, cancellation, and `ORDER_STATUS_UPDATED` webhook parsing execute
- **THEN** requests MUST use Bearer auth against the configured prod/sandbox host, valid HS256 JWT/HMAC/secret webhooks MUST normalize statuses, and expired JWT or wrong HMAC MUST raise `DeliveryWebhookVerificationError`.

### Requirement: Seller Dispatch Schedule Timeline Computation
`DispatchSchedule` MUST shift weekend orders to the next working day and apply dispatch offset days to every `DeliveryRate` via `apply_to_rate()` producing a `DeliveryTimeline`.

#### Scenario: Weekend order shifts dispatch to Monday
- **GIVEN** a Mon-Fri `DispatchSchedule` with 1-day preparation buffer
- **WHEN** `calculate_timeline()` is called for a Saturday order
- **THEN** the dispatch date MUST fall on the next working day and `apply_to_rate()` MUST attach the computed timeline.

### Requirement: Dynamic Delivery Registry and Retired Boxberry Exclusion
`market_base.delivery.factory` MUST expose `get_enabled_delivery_providers()`, `register_delivery_provider()`, and `get_available_providers()` excluding retired `boxberry` everywhere (`DEFAULT_ENABLED_DELIVERY_PROVIDERS = ('cdek', 'russian_post', 'ozon_delivery')`) and filtering by `country_code`.

#### Scenario: Country filter excludes RF-only carriers for Belarus
- **GIVEN** `ENABLED_DELIVERY_PROVIDERS='cdek,russian_post,ozon_delivery'`
- **WHEN** `get_enabled_delivery_providers(country_code='BY')` is called
- **THEN** it MUST return `['cdek', 'russian_post']` and exclude `ozon_delivery` and `boxberry`.

### Requirement: Belarus CDEK Routing and Extended Carrier Lifecycle
`CdekProvider` MUST forward `country_code` (`RU`/`BY`) across `autocomplete_cities`, `get_pickup_points`, `calculate_rates`, and `create_shipment` (with `delivery_point`, `INSURANCE`, and `FRAGILE_CARGO` services), and implement `get_label`, `cancel_shipment`, and `parse_webhook`.

#### Scenario: Belarus pickup point lookup skips RU-only pvzlist
- **GIVEN** a `CdekProvider` called with `country_code='BY'`
- **WHEN** `get_pickup_points('9220', country_code='BY')` is invoked
- **THEN** it MUST query `/v2/deliverypoints` with `country_code='BY'` and return points tagged with `country_code='BY'`.

### Requirement: Russian Post Otpravka and Public Tariff Fallback
`RussianPostProvider` MUST support `RU` and `BY` (ISO numeric `112`), prefer `otpravka-api.pochta.ru` (`POST /1.0/tariff`) when credentials are set, fall back to `tariff.pochta.ru/v2/calculate/tariff/delivery`, pass declared value and fragile flags, create backlog shipments with SHPI barcode, download `f7pdf`/`f103pdf` forms, and normalize tracking/webhooks.

#### Scenario: Public tariff fallback calculates Belarus small packet
- **GIVEN** a `RussianPostProvider` without Otpravka credentials
- **WHEN** `calculate_rates()` is called for `country_code='BY'` with `is_fragile=True`
- **THEN** it MUST call `tariff.pochta.ru` with `country=112` and `service=4` and convert kopecks to `Decimal` rubles.

### Requirement: Ozon Delivery for Business PVZ-Only Enforcement
`OzonDeliveryProvider` MUST support `RU` only, cache OAuth 2.0 `client_credentials` tokens with single 401 retry, verify pickup point availability via `/v1/delivery-point/check-availability`, and reject door delivery or shipment creation without `pvz_code` when `has_ozon_account=False`.

#### Scenario: Door quote without Ozon account is excluded
- **GIVEN** an `OzonDeliveryProvider` with OAuth credentials
- **WHEN** `calculate_rates()` is called with `delivery_type='door'` and `has_ozon_account=False`
- **THEN** it MUST return an empty list and `create_shipment()` without `pvz_code` MUST raise `OzonDeliveryError`.

### Requirement: Pickup Point Geolocation Coordinates
Delivery providers (`CdekProvider`, `RussianPostProvider`, `OzonDeliveryProvider`, and `FakeDeliveryProvider`) SHALL populate numeric `lat` and `lon` coordinates on pickup point dictionaries when available from the API or fallback catalog so Web clients can plot markers on Leaflet/OpenStreetMap.

#### Scenario: Fallback pickup points carry coordinates
- **GIVEN** `RussianPostProvider`, `OzonDeliveryProvider`, and `FakeDeliveryProvider` queried offline for `'Нальчик'` or `'Москва'`
- **WHEN** `get_pickup_points()` returns pickup points
- **THEN** each point MUST include float `lat` and `lon` coordinates.

### Requirement: CDEK City Normalization and Nalchik Pickup Point Fallback
`CdekProvider` MUST normalize Russian/Belarusian city queries (trimming whitespace, removing leading `'г.'`/`'город '` and region suffixes, folding `'ё'` to `'е'`), pass only valid `city_code` parameters to `/v2/deliverypoints` (never invalid `city`), resolve `'Нальчик'` to city code `1081`, and provide deterministic non-cached offline/sandbox fallback pickup points (including `NLCH9`, `NLCH1`, `NLCH4`, `NLCH12` with `city_code`, `postal_code`, `lat`, and `lon`). `FakeDeliveryProvider` MUST likewise include `'Нальчик'` (`1081`) and Nalchik PVZ entries.

#### Scenario: Searching Nalchik returns valid CDEK pickup points offline and in empty sandbox
- **GIVEN** a `CdekProvider` with unreachable network or empty `/v2/deliverypoints` response
- **WHEN** `autocomplete_cities('г. Нальчик')`, `find_city_code('Нальчик')`, and `get_pickup_points('  г. НАЛЬЧИК  ')` run
- **THEN** city code `1081` MUST be returned, live `/v2/deliverypoints` MUST receive `city_code=1081` without a `city` query parameter, and non-empty Nalchik pickup points containing `NLCH9` with `postal_code`, `lat`, and `lon` MUST be returned without poisoning the TTL cache.
