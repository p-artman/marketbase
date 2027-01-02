# Backwards-Compatibility Shims (Base Store Layer / BSL) Specification

## Purpose
Guarantees that legacy Base Store Layer (BSL) compatibility shim import paths (`bsl_core`, `bsl_delivery`, `bsl_messengers`, `bsl_notifications`, and `bsl_payments`) remain thin re-exports pointing to the canonical `market_base.*` modules without behavioral divergence.

## Requirements

### Requirement: Exact Symbol Re-Export Identity
Every module under `src/bsl_core/`, `src/bsl_delivery/`, `src/bsl_messengers/`, `src/bsl_notifications/`, and `src/bsl_payments/` MUST import cleanly and re-export the identical objects from `market_base.*`.

#### Scenario: Shim symbols share object identity with market_base
- **GIVEN** any legacy shim module such as `bsl_payments.yookassa` or `bsl_delivery.cdek`
- **WHEN** imported alongside its canonical `market_base` counterpart
- **THEN** public classes, functions, and exceptions MUST be identical objects (`is`).
