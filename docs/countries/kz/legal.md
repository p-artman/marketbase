# Legal Requirements: Kazakhstan (`KZ`)

> 🌐 **Languages:** **English** | [Русский](../../ru/countries/kz/legal.md)

> **Last updated:** `2027-01-01`  
> **Support status in `marketbase`:** **Planned (EAEU)** — architectural design stage.  
> **Legal disclaimer:** this document is for reference and technical purposes only and does not constitute legal or tax advice. Before launching sales in the Republic of Kazakhstan (either `RU→KZ` or with a local LLP/IE seller in Kazakhstan), mandatory review by a Kazakhstani lawyer and accountant is required.

---

## 1. Two Operating Scenarios (`RU→KZ` vs. Local Seller in Kazakhstan)

| Parameter | Scenario A: Cross-Border (`RU → KZ`) | Scenario B: Local Store / Seller in Kazakhstan |
| :--- | :--- | :--- |
| **Entity** | Seller in Russia (LLC / IE / NPD) selling to individuals in Kazakhstan | LLP (TOO) or sole proprietor (IE) registered in Kazakhstan (12-digit BIN/IIN) |
| **VAT and registration** | **Conditional registration with the SRC (KGD) of the Ministry of Finance of Kazakhstan** for foreign online platforms and **16%** VAT (effective 2026-01-01) — risk of site blocking for non-compliance! | Mandatory VAT registration at **16%** when turnover exceeds **10,000 MCI** (~46.93M KZT in 2027) |
| **Fiscalization** | RF 54-FZ KKT / Moy Nalog (My Tax) + Kazakhstan VAT reporting where applicable | Online cash register (KKM) + **OFD** (e.g., **WebKassa**) |
| **Personal data** | **Kazakhstan Law No. 94-V** (incl. localization when collecting PD of Kazakh citizens and Art. 16 cross-border transfer) | Mandatory storage of the PD database of Kazakh citizens on servers inside Kazakhstan (Law No. 94-V) |
| **Payment rails** | Cross-border cards / FreedomPay (subject to currency controls) | **Kaspi Pay / QR**, **FreedomPay**, local Halyk/BCC acquiring |

---

## 2. New Tax Code of Kazakhstan (`2026–2027`) and 2027 Indicators

Effective **2026-01-01**, Kazakhstan's **New Tax Code** is in force:
- **Standard VAT rate:** raised from 12% to **16%** (applies to taxable supplies and imports). Reduced rates (5% in 2026, 10% starting in 2027) apply only to socially significant categories (e.g., medicine/pharmaceuticals).
- **Mandatory VAT registration threshold:** lowered to **10,000 MCI**.
- **Kazakhstan budget indicators for `2027`** *(a split MCI was introduced for the first time — verify final figures from the 2027–2029 budget law with a local accountant)*:
  - **Base MCI (MRP):** **4,693 KZT** (for taxes, fines, state fees, and the VAT threshold ≈ **46.93M KZT**).
  - **Social MCI (MRP):** **4,325 KZT** (for select social benefits).
  - **Minimum wage (MZP):** **110,000 KZT** (up from 85,000 KZT in 2026).
- **Special tax regimes (SNR):** streamlined in 2026 (retaining core regimes for the self-employed, simplified declarations, and peasant/farm households).

---

## 3. EAEU E-Commerce and Conditional Registration with SRC (KGD)

- **Foreign online platforms and marketplaces (since `2026-01-01`):**
  - Foreign online platforms selling goods or services to individuals in Kazakhstan must complete **conditional registration** with the State Revenue Committee (**SRC / KGD**) of the Ministry of Finance of Kazakhstan and remit **16%** VAT by the 20th day of the month following the reporting period.
  - Non-compliance carries sanctions up to **restricting (blocking) access to the website** in Kazakhstan. The SRC and the National Bank of Kazakhstan monitor cross-border payments.
- **Intra-EAEU trade (`RU → KZ`) vs. third countries (effective `2027-01-01`):**
  - For **third countries** (outside the EAEU: AliExpress, Temu, etc.), a separate "e-commerce goods" category took effect on `2027-01-01` (**200 EUR** duty-free threshold, the 31 kg weight cap abolished; above the threshold, a **5%** duty applies to the full value, minimum 1 EUR/kg, plus **16% VAT**).
  - For goods produced or released within the **EAEU (`RU → KZ`)**, there is no customs duty; however, B2B shipments require **SNT** (accompanying waybills for goods), **ESF** (electronic invoices), and virtual-warehouse traceability, while B2C sales follow electronic VAT rules.

---

## 4. Personal Data (`Kazakhstan Law No. 94-V`)

- Primary law: **Law of the Republic of Kazakhstan No. 94-V of 2013-05-21 "On Personal Data and Their Protection"**.
- **Database localization (Art. 12):** databases containing personal data of Kazakhstani citizens (full name, IIN, phone, address, orders) **must be stored on servers located within the Republic of Kazakhstan**.
- **Cross-border transfer (Art. 16):** permitted with the data subject's consent (or to countries ensuring PD protection, subject to statutory conditions). For the `RU → KZ` model, logistics carriers (CDEK, etc.) and the storefront must explicitly request consent to cross-border transfer.
- **Data subject rights:** strict obligations to block, mask/anonymize, and completely delete PD upon the data subject's request once legal grounds expire; solely automated decision-making with critical legal effects without consent is prohibited.
- **Liability:** tightened administrative fines for breaches and unlawful PD processing (for large businesses, reaching **2,000 MCI** or higher — from ~9.4M KZT at an MCI of 4,693 KZT).

---

## 5. Consumer Rights (`Kazakhstan Law No. 274-IV`) and Language Requirements

- **Law of the Republic of Kazakhstan "On Consumer Rights Protection" (No. 274-IV)** and updated marketplace rules:
  - **Return/exchange window for goods of proper quality:** **14 calendar days** from receipt (if salable condition and seals are preserved, excluding the list of non-returnable goods and custom-made items).
  - Marketplaces must bind sellers contractually to consumer protection compliance, disclose seller identity, product specs, and shelf lives, and remove non-compliant sellers.
- **Kazakhstan Law on Languages:** the storefront, product cards, legal documents, receipts, and UI for buyers in Kazakhstan must support both **Kazakh (`kk`)** and **Russian (`ru`)** *(currently `artmarket` implements only `ru` and `en`)*.

---

## 6. Payments and Fiscalization

- **Payments:**
  - **Kaspi Pay / Kaspi QR** — dominant local payment channel in Kazakhstan (requires local residency: LLP/IE).
  - **FreedomPay** — widely used payment aggregator supporting cards, Apple/Google Pay, and cross-border scenarios *(verify KZT/RUB acceptance terms and compliance for a Russian seller)*.
- **Fiscalization (local seller in Kazakhstan):**
  - Online cash register (KKM) transmitting data through an **OFD** (Kazakhtelecom, Transtelecom, Beeline OFD, etc.). The most common software gateway with a REST API is **WebKassa** (supports fiscal receipts in `kk`/`ru`, refunds, and Z-reports).

---

## 7. Delivery `RU → KZ`

- **CDEK:** mature pickup-point and courier network across Kazakhstan (Almaty, Astana, Shymkent, and regions); `country_code='KZ'` is supported in `CdekProvider` (verify rates, city codes, and item description requirements in API v2).
- **Alternatives for Stage 3+:** **DPD** (EAEU), **Russian Post / Kazpost**, and **Yandex Delivery KZ** (unified under `YandexDeliveryProvider`).

---

## 8. Technical Checklist for Enabling `KZ` in `marketbase`

- [ ] Extend `Money.currency` and pricing models to support `KZT` (`₸`) and rounding without tiyn / per acquirer rules.
- [ ] Extend `AbstractSeller`: `country_code='KZ'`, **IIN / BIN** validator (12 digits with Kazakhstan-specific checksum, distinct from the Russian TIN!), Kazakhstani tax regimes, and a **16%** VAT payer flag.
- [ ] Implement payment providers: `FreedomPayProvider` and/or `KaspiPayProvider` (under the `PaymentProvider` contract).
- [ ] Implement `ReceiptStrategy` for **WebKassa / OFD** (`KzOfdReceiptStrategy`).
- [ ] Add **Kazakh (`kk`)** localization in Django (`LANGUAGES`), templates, and the `I18N` dictionary (currently only `ru`/`en`).
- [ ] Update `CdekProvider` and checkout frontend for `country_code='KZ'`, phone format (`+7 7xx ...`), and Kazakhstani postal codes.
- [ ] Design storage for Kazakh citizens' PD on a server in a Kazakhstan data center (for local or large-scale presence under Law No. 94-V).
- [ ] Prepare legal pages in `kk`/`ru` (Privacy Policy under Law No. 94-V, public offer, and 14-day return notice under Law No. 274-IV).
- [ ] Add contract tests for IIN/BIN validation, 16% VAT, `country_code='KZ'`, and mocked WebKassa/FreedomPay APIs.

---

## 9. Items Requiring Mandatory Review by a Kazakhstani Lawyer

1. Does a small Russian niche store/storefront (NPD or IE) fall under **conditional registration with SRC (KGD)** from the very first B2C sale to Kazakhstan, or do exemptions / agency thresholds apply?
2. Confirm current rates and provisions of the New Tax Code of Kazakhstan and the finally enacted **2027 MCI / MZP values** (base MCI `4,693 KZT`, social MCI `4,325 KZT`, MZP `110,000 KZT`).
3. Confirm an acceptable database localization architecture for Kazakh citizens' PD (Law No. 94-V, Art. 12) for a cross-border platform whose primary server sits in Russia (dedicated shard/DB in a Kazakhstan data center vs. cross-border consent).
4. Clarify bilingualism (`kk`/`ru`) requirements for a foreign online store selling into Kazakhstan, and the list of non-returnable categories for handmade author-created items.
