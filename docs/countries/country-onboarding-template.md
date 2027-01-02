# New Country Onboarding Template for `marketbase`

> 🌐 **Languages:** **English** | [Русский](../ru/countries/country-onboarding-template.md)

> **Last updated:** `2027-01-01`  
> **Instructions:** copy this file to `docs/countries/<iso_code_lower>/legal.md`, complete every section based on current official laws, and confirm the flagged items with a qualified local lawyer and tax advisor **before** starting adapter development.

---

## Country Profile *(fill in upon copying)*

> **Last updated:** `YYYY-MM-DD` *(required field!)*  
> **Country / ISO 3166-1 alpha-2:** `<Name> (<XX>)`  
> **Currency (ISO 4217):** `<XXX>`  
> **Interface languages (legally required):** `<xx, yy>`  
> **Status in `marketbase`:** `Research | Planned | In Development | Implemented`  
> **Sales scenarios:** `[ ] Cross-border (RU → XX)   [ ] Local sellers (residents of XX)`  
> **Reviewing local lawyer / date:** `<Name/firm, YYYY-MM-DD>`

---

## 1. Taxes, VAT, and Fiscalization

- [ ] Standard and reduced VAT rates (and date of the latest change).
- [ ] Mandatory VAT registration threshold (in local currency / calculation units).
- [ ] Available tax regimes for sole proprietors / self-employed / legal entities (restrictions on resale, product marking, agency models, revenue limits).
- [ ] Cross-border B2C VAT rules ("e-services/goods tax", conditional platform registration, exemption thresholds, destination principle).
- [ ] Fiscal receipt / OFD / software cash register requirements (local vs. cross-border sellers, mandatory tags, and receipt language).
- [ ] Mapping in `marketbase`:
  - `TaxRegime` and `VatRate` codes (`core/tax.py`)
  - Receipt strategy (`ReceiptStrategy`)
  - Seller tax ID format and checksum (`validate_<xx>_tax_id`)

---

## 2. Personal Data and Infrastructure Localization

- [ ] Name and number of the personal data law, plus date of the current edition.
- [ ] Competent regulator and operator registration/notification obligations.
- [ ] Database localization requirement for citizens' personal data (is a physical data center inside the country required?).
- [ ] Cross-border transfer rules (list of adequate countries, consent/permit requirements, notifications for messengers/SMTP/CRM/maps).
- [ ] Consent form requirements (separate from terms of service, unchecked checkbox by default, bilingualism).
- [ ] Breach notification deadlines, penalties, and data subject rights (deletion, anonymization, withdrawal).
- [ ] Mandatory hosting and domain zone requirements (equivalent of BelGIE / Decree No. 60).

---

## 3. Consumer Protection and E-Commerce

- [ ] Primary consumer protection law and distance selling rules.
- [ ] Return/exchange window for goods of proper quality (and penalty extension if no written notice is provided).
- [ ] Refund deadline and allocation of return shipping costs.
- [ ] Exceptions for author-created / custom-made (handmade) goods.
- [ ] Mandatory disclosures on the product page and in the footer (business details, trade registers, links to certificates/declarations of conformity, age/language labels).
- [ ] Procedure for electronic claims submission and pre-trial dispute resolution.

---

## 4. Advertising, Messengers, and Content

- [ ] Online advertising labeling rules (tokens, registers, reporting, fines).
- [ ] Restrictions/bans on specific messengers (including transmission of personal data, order notifications, and ad placement).
- [ ] Mandatory languages for the storefront, checkout, notifications, and support.
- [ ] List of product categories prohibited or restricted from online sale.

---

## 5. Payment Infrastructure

- [ ] Primary local payment rails (cards, national payment systems, QR / SBP equivalents).
- [ ] Feasibility of cross-border acceptance from Russia and currency controls (revenue, FX conversion, refunds).
- [ ] Permitted multi-seller payment models (`SeparatePayments` vs. split payments vs. escrow).
- [ ] Webhook authenticity verification (CIDR allowlist, HMAC/signature, API re-fetch) and PCI DSS / onboarding review requirements.

---

## 6. Logistics and Customs

- [ ] Available delivery carriers (from Russia and domestic), API status (prod / sandbox / deprecated).
- [ ] Customs regime (duty-free EAEU vs. duty-free threshold, declarations, e-commerce operator, B2B waybills).
- [ ] Specifics of address formats, postal codes, city/pickup-point codes, and phone masks.
- [ ] Return logistics process.

---

## 7. Technical Integration Checklist in `marketbase`

- [ ] `core/tax.py`: tax regimes, VAT rates, country tax ID validator.
- [ ] `core/types.py`: ISO 4217 currency, `country_code`, `Address` / postal code / phone format.
- [ ] `payments/`: `PaymentProvider` + `ReceiptStrategy` implementation + refunds + idempotency.
- [ ] `delivery/`: `country_code` support in existing adapters or a new `DeliveryProvider` with rate/pickup-point caching.
- [ ] `messengers/`: messengers available in the country, CSP `frame-ancestors`, `initData` verification, and webhook secrets.
- [ ] `i18n`: language pack (`LANGUAGES`, `.po/.mo`, JS `I18N` dictionary, localized legal templates).
- [ ] **Tests and TDD contracts:** unit tests for validators/taxes/receipts, provider contract tests (mock + opt-in `integration`), security tests (IDOR/CSRF/webhook).
- [ ] **Sign-off gate:** written confirmation from a local lawyer and accountant, current `Last updated` date, completed security checklist, and verified test payment/refund.
