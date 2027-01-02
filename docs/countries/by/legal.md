# Legal Requirements: Belarus (`BY`)

> 🌐 **Languages:** **English** | [Русский](../../ru/countries/by/legal.md)

> **Last updated:** `2027-01-01`  
> **Support status in `marketbase`:** **Planned (EAEU)** — `country_code='BY'` is partially supported in `CdekProvider`.  
> **Legal disclaimer:** this document is for reference and technical purposes only and does not constitute legal advice. Before launching sales in the Republic of Belarus (either cross-border `RU→BY` or via a local Belarusian legal entity / sole proprietor), mandatory review by a Belarusian lawyer and tax advisor is required.

---

## 1. Two Operating Scenarios (`RU→BY` vs. Local Seller in Belarus)

| Parameter | Scenario A: Cross-Border (`RU → BY`) | Scenario B: Local Store / Seller in Belarus |
| :--- | :--- | :--- |
| **Entity** | Seller in Russia (LLC / IE / NPD) selling to individuals in Belarus | Legal entity (OOO / UP) or sole proprietor (IE) registered in Belarus |
| **Domain / hosting / BelGIE** | Website hosted in Russia (verify with a Belarus lawyer whether permanent presence / targeting Belarus triggers registration requirements) | **Mandatory:** `.by` / `.bel` domain, physical hosting in a Belarusian data center, and resource registration with **BelGIE** (Decree No. 60) |
| **Trade Register of Belarus** | Not required for a foreign seller *(confirm if opening a branch or warehouse in Belarus)* | **Mandatory** inclusion of the online store in the Trade Register of Belarus **before** accepting payments |
| **VAT** | Verify registration obligation with the Ministry of Taxes and Duties (MNS) of Belarus and Belarusian VAT payment under **Art. 141-1 of the Belarus Tax Code** (see Section 4) | Standard Belarus Tax Code regime (standard VAT rate **20%**) |
| **Cash register equipment** | RF 54-FZ KKT / Moy Nalog (My Tax) *(confirm with a Belarus lawyer whether sufficient for a Belarusian buyer)* | Software cash register / KSA with **SKNO / SKKO** |

---

## 2. Personal Data (`Belarus Law No. 99-Z`, `NCPDP`)

- Primary law: **Law of the Republic of Belarus No. 99-Z of 2021-05-07 "On Personal Data Protection"**.
- Competent authority (regulator): **National Center for Personal Data Protection (NCPDP)** — conducts audits and issues guidance on PD processing.
- **Key operator obligations:**
  1. Designate a person (or unit) responsible for internal oversight of PD processing.
  2. Draft and publish a Personal Data Processing Policy (publicly accessible on the website / mini app, listing purposes, legal bases, retention periods, and data subject rights).
  3. Obtain **free, unambiguous, informed consent** (separate from the public offer; the checkbox must not be pre-checked) when no other legal basis (e.g., contract) applies.
  4. Implement technical and organizational safeguards (access control, encryption, backups, incident log).
- **Cross-border transfer (Art. 9 of Law No. 99-Z):**
  - Russia is included on the list of jurisdictions providing an **adequate level of PD protection** (party to Council of Europe Convention No. 108 / EAEU agreements — *verify the current NCPDP order for 2027*). Transfers to countries without adequate protection (e.g., servers outside RU/BY/EAEU) require separate grounds (consent with risk disclosure or an NCPDP permit).

---

## 3. E-Commerce, Decree No. 60, BelGIE, and the Trade Register

- **Presidential Decree No. 60 of 2010-02-01** ("On Measures to Improve the Use of the National Segment of the Internet"):
  - All commercial websites and online stores of Belarusian businesses must be physically hosted on servers within Belarus and registered in the State Register (via the hosting provider with **BelGIE**).
- **Trade Register of Belarus (MART / local executive committees):**
  - For a local online store, selling and accepting payments are **prohibited prior to entry** into the Trade Register.
- **Ban on informal sales via social networks and messengers:**
  - Instagram, Telegram, TikTok, and Viber are **not recognized** in Belarus as standalone online stores: they may only serve as a "showcase" with mandatory disclosure of UNP / status / registration details, while actual checkout must take place through an official online store on `.by` / `.bel`.
- **Restrictions for Belarusian sole proprietors (IEs) on marketplaces:**
  - Belarusian IEs face restrictions on wholesale resale of third-party goods via marketplaces: sales of **self-produced goods** or traditional retail to end consumers are allowed, whereas large-scale resale requires forming a legal entity (LLC/OOO).

---

## 4. Taxes, VAT (`Art. 141-1 of the Belarus Tax Code`), and the 2027 EAEU Reform

- **Article 141-1 of the Belarus Tax Code (electronic distance selling of goods):**
  - If a foreign seller or marketplace (including one in Russia) sells goods remotely to individuals with delivery to the Republic of Belarus, **Belarus is recognized as the place of supply** — triggering an obligation to calculate and remit Belarusian VAT (standard rate **20%**) and register for tax in Belarus (via the "foreign organization portal").
  - **Important:** there is **no** EU OSS-style "10,000 EUR exemption threshold" in Art. 141-1 of the Belarus Tax Code — *verify with a Belarusian tax lawyer whether any current small-turnover threshold/exemption exists and whether Russian self-employed sellers (NPD) are exempt in 2027*.
- **EAEU external e-commerce reform (effective `2027-01-01`):**
  - Parcels from platforms in **third countries** (outside the EAEU) are classified as a separate "e-commerce goods" category with an *e-commerce operator* institution, electronic customs declarations, and a 200 EUR duty-free threshold (for intra-EAEU goods `RU→BY` there are no customs duties, though VAT control and traceability apply).

---

## 5. Consumer Rights (`Belarus Law No. 90-Z`) and Pricing

- **Law of the Republic of Belarus No. 90-Z of 2002-01-09 "On Consumer Rights Protection"** and the Distance Selling Rules (Council of Ministers Resolution):
  - **Return/exchange window for goods of proper quality:** **14 days** from handover (provided salable condition and consumer properties are preserved, excluding the statutory list of non-returnable goods and custom-made items).
  - The seller must inform the buyer in advance about return procedures, deadlines, return location, and reimbursement of return shipping costs.
  - **Pricing currency for local Belarusian stores:** storefront prices must be displayed **in Belarusian rubles (`BYN`)** *(displaying a reference price in RUB may only be supplementary — confirm with a Belarus lawyer)*.

---

## 6. Payments and Fiscalization

- **ERIP** (Single Settlement and Information Space) is the baseline standard for cashless online order payments in Belarus.
- **Belkart / Mir:** inter-system integration enables acceptance of **Belkart** cards on Russian acquirers (via the **Mir** network) and Mir cards in Belarus *(verify specific acquiring bank and limits with YooKassa)*.
- **Local acquirers (for a Belarusian legal entity):** bePaid, WEBPAY, Express Pay (ERIP), and others.
- **Fiscalization in Belarus:** accepting cash or cards via courier/pickup point or local online acquiring requires **software cash registers** or KSA devices connected to **SKKO** via **SKNO** (for cross-border card payments through Russian YooKassa, confirm with a Belarusian accountant whether an SKKO receipt is required in addition to the Russian receipt).

---

## 7. Delivery `RU → BY`

- **CDEK:** supports direct `RU → BY` shipping (no customs clearance within the EAEU). `marketbase` (`src/market_base/delivery/cdek.py`) already supports `country_code='BY'` in `autocomplete_cities()`, `find_city_code()`, and `get_pickup_points()`.
- **Russian Post / Belpochta:** alternative for small towns and rural areas in Belarus (scheduled for `RussianPostProvider` in Stage 3).
- **Evropochta:** popular domestic carrier within Belarus (for local sellers).

---

## 8. Technical Checklist for Enabling `BY` in `marketbase`

- [ ] Extend `Money.currency` and pricing/payment models to support `BYN` (with FX conversion for cross-border sales or separate price lists for Belarusian sellers).
- [ ] Extend `AbstractSeller`: add `country_code` (`RU`/`BY`/`KZ`), alternative tax identifier **UNP** (9 digits for Belarus instead of the 10/12-digit Russian TIN), and **Trade Register of Belarus** registration number field.
- [ ] Extend `CdekProvider.calculate_rates()` and `artmarket/views.py` to pass `country_code='BY'` in `to_location` and add country selection in the checkout UI.
- [ ] Implement `PaymentProvider` for **ERIP / Belkart** (e.g., `BePaidProvider` or verify Belkart-Mir acceptance in `YooKassaProvider`).
- [ ] Implement `ReceiptStrategy` for **SKKO** (local Belarusian seller) and the **20%** VAT rate under Art. 141-1 of the Belarus Tax Code.
- [ ] Add legal page templates for Belarus (Law No. 99-Z Privacy Policy with responsible officer contacts, public offer and 14-day return notice under Law No. 90-Z, UNP, and Trade Register entry date).
- [ ] For a local Belarusian store: deploy the production instance on **Belarusian hosting** with **BelGIE** registration and a `.by` / `.bel` domain.
- [ ] Write contract tests for the UNP validator, `country_code='BY'` in CDEK, and the 14-day return workflow.

---

## 9. Items Requiring Mandatory Review by a Belarusian Lawyer

1. Does the VAT registration and payment obligation under **Art. 141-1 of the Belarus Tax Code** apply to a Russian **self-employed seller (NPD)** for occasional B2C sales to Belarus shipped via CDEK?
2. Is BelGIE / Trade Register registration required for a Russian storefront selling into Belarus via a Telegram/MAX Mini App without a Belarusian legal entity?
3. Are direct Belkart-Mir card payments into a Russian YooKassa merchant account permitted (Russian and Belarusian currency controls, refunds)?
4. Current list of countries with adequate PD protection under the 2027 NCPDP order (for servers in Russia, SMTP, and Telegram).
