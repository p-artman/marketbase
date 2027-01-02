# Delta Specification: delivery

## ADDED Requirements

### Requirement: CDEK City Normalization and Nalchik Pickup Point Fallback
`CdekProvider` MUST normalize Russian/Belarusian city queries, pass only valid `city_code` parameters to `/v2/deliverypoints`, resolve `'Нальчик'` to `1081`, and return non-cached offline/sandbox fallback pickup points (`NLCH9`, `NLCH1`, `NLCH4`, `NLCH12`) when upstream endpoints fail or return empty.

#### Scenario: Nalchik resolves consistently offline and in sandbox
- **GIVEN** a `CdekProvider` with unreachable network or empty `/v2/deliverypoints` response
- **WHEN** `get_pickup_points('г. Нальчик')` runs
- **THEN** non-empty Nalchik pickup points including `NLCH9` with `city_code=1081` MUST be returned.
