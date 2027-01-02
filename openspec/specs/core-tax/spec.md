# Core DTOs & 2027 Tax Rules Specification

## Purpose
Defines universal value objects (`Money`, `Address`, `Parcel`), Russian tax regime and fiscal metadata enumerations, 2027 YooKassa VAT code mapping, 10/12-digit INN checksum validation, and 422-FZ buyer eligibility checks.

## Requirements

### Requirement: Universal Core Value Objects
The library SHALL provide immutable dataclasses `Money`, `Address` (with `country_code`, `pvz_code`, `is_pvz`), and `Parcel` (with `declared_value`, `is_fragile`) with deterministic single-line address formatting.

#### Scenario: Formatting shipping address cleanly
- **GIVEN** an `Address` with city, street line, postal code, `country_code='BY'`, `pvz_code='MINSK1'`, and `is_pvz=True`
- **WHEN** `Address.as_single_line()` is called
- **THEN** it MUST join only non-empty components with `, ` in canonical order and normalize `Parcel.declared_value` to `Decimal`.

### Requirement: Russian Tax Regimes and 2027 YooKassa VAT Codes
The library MUST enumerate `TaxRegime`, `SellerType`, `BuyerType`, `PaymentSubjectType`, and `VatRate`, mapping regimes to YooKassa `tax_system_code` (with `None` for NPD) and VAT rates to codes `1..12` including `22` (`11`) and `22/122` (`12`) effective for 2027.

#### Scenario: Resolving 2027 VAT code with optional override
- **GIVEN** `VatRate.VAT_22` and `DEFAULT_YOOKASSA_VAT_CODES`
- **WHEN** `resolve_yookassa_vat_code('22')` is called without override
- **THEN** it MUST return `11`
- **AND** when a custom mapping overrides `'22': 99`, it MUST return `99`.

#### Scenario: Parsing unknown TaxRegime fails loudly
- **GIVEN** an invalid regime string `'unknown_regime'`
- **WHEN** `TaxRegime.from_value('unknown_regime')` is called
- **THEN** it MUST raise `ValueError`.

### Requirement: INN Checksum and 422-FZ Buyer Eligibility Validation
The library MUST validate Russian 10-digit (legal entity) and 12-digit (individual/IE/NPD) INN control digits via `validate_inn` and enforce 422-FZ buyer restrictions via `validate_buyer_for_tax_regime`.

#### Scenario: Valid and invalid INN checksums
- **GIVEN** a valid 12-digit INN `500100732259` and a mutated string `500100732250`
- **WHEN** `validate_inn()` is evaluated on each
- **THEN** the valid INN MUST return `True`
- **AND** the invalid INN, wrong-length string, or non-digit string MUST return `False`.

#### Scenario: NPD seller rejects legal entity buyer
- **GIVEN** a seller on `TaxRegime.NPD`
- **WHEN** `validate_buyer_for_tax_regime(TaxRegime.NPD, BuyerType.LEGAL_ENTITY)` is called
- **THEN** it MUST raise `ValueError` per 422-FZ rules.

### Requirement: Secret Reference Validation and Optional Fernet Helpers
`market_base.core.secrets` MUST restrict persisted secret references to `env://`, `vault://`, and `fernet://` schemes via `validate_secret_ref()`, reject plaintext secrets, and resolve references cleanly via `resolve_secret_ref()` / `resolve_secret_payload()` with optional injectable `fernet_cls` when `cryptography` is not installed.

#### Scenario: Plaintext secret is rejected while env and fernet refs resolve
- **GIVEN** a plaintext string `'live_secret_123'`, an `env://TEST_SECRET_REF` variable, and a fake `fernet_cls`
- **WHEN** `validate_secret_ref()`, `encrypt_secret_fernet()`, and `resolve_secret_ref()` are called
- **THEN** plaintext MUST raise `SecretResolutionError`
- **AND** `env://` and `fernet://` references MUST round-trip cleanly to the secret value.
