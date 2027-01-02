# Delivery Providers & Dispatch Schedule Specification

## Purpose
Defines the `DeliveryProvider` protocol, provider registry/factory, offline `FakeDeliveryProvider`, `CdekProvider` (API v2 with pooled HTTP session and TTL cache), deprecated `BoxberryProvider`, `FivePostProvider`, and `DispatchSchedule` timeline calculations.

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

### Requirement: Boxberry Deprecation and FivePost Fallback Adapters
`BoxberryProvider` MUST remain callable with deprecation warning logging while `FivePostProvider` supports `FIVEPOST_BASE_URL` and deterministic fallback rates, pickup points, city autocomplete, shipment creation, and tracking.

#### Scenario: Offline fallback responses satisfy DeliveryProvider
- **GIVEN** `BoxberryProvider` (without live token) and `FivePostProvider`
- **WHEN** `autocomplete_cities`, `get_pickup_points`, `calculate_rates`, `create_shipment`, and `track` are invoked
- **THEN** each method MUST return structured data matching `DeliveryProvider` types.

### Requirement: Seller Dispatch Schedule Timeline Computation
`DispatchSchedule` MUST shift weekend orders to the next working day and apply dispatch offset days to every `DeliveryRate` via `apply_to_rate()` producing a `DeliveryTimeline`.

#### Scenario: Weekend order shifts dispatch to Monday
- **GIVEN** a Mon-Fri `DispatchSchedule` with 1-day preparation buffer
- **WHEN** `calculate_timeline()` is called for a Saturday order
- **THEN** the dispatch date MUST fall on the next working day and `apply_to_rate()` MUST attach the computed timeline.
