# Legal Requirements: Russia (`RU`)

> 🌐 **Languages:** **English** | [Русский](../../ru/countries/ru/legal.md)

> **Last updated:** `2027-01-01`  
> **Support status in `marketbase` / `artmarket`:** **Implemented** (primary Stage 1 market; select enhancements scheduled for Stages 2–3).  
> **Legal disclaimer:** this document is prepared as a technical compliance map for developers and the platform owner based on Russian legislation in force as of **2027-01-01**. It does not constitute legal or tax advice; prior to production launch and whenever a seller changes tax regime, mandatory sign-off by a Russian lawyer and accountant is required (see Section 8).

---

## 1. Fiscalization and VAT (`54-FZ`, Russian Tax Code as Amended for 2026–2027)

### 1.1. Online Cash Registers (KKT) and `tax_system_code`
- Sole proprietors (IE) and LLCs (under OSN, USN, ESKhN, or PSN) must use a fiscal cash register (KKT) under **Federal Law No. 54-FZ of 2003-05-22** (e.g., via YooKassa Receipts or a cloud cash register).
- **Self-employed sellers (NPD)** are exempt from KKT (Art. 2(2.2) of 54-FZ) — it is **prohibited** to send a `receipt` block with `tax_system_code=1` for NPD sellers.
- Mapping of tax systems (`tax_system_code` in YooKassa):
  - `1` — OSN (general tax system)
  - `2` — USN "Income"
  - `3` — USN "Income minus Expenses"
  - `4` — ENVD *(historical code; regime abolished)*
  - `5` — ESKhN (unified agricultural tax)
  - `6` — PSN (patent system)

### 1.2. `22%` VAT Rate and 2027 USN Thresholds
- **Standard VAT rate (effective 2026-01-01):** raised from 20% to **22%** (calculated rate **22/122**). Reduced rates of **0%** and **10%** (10/110) remain unchanged.
- **USN VAT exemption (Art. 145 of the RF Tax Code, Federal Law No. 228-FZ of 2026-07-04):** the revenue threshold is fixed at **20M RUB** for **2026, 2027, and 2028** (the previously planned drop to 15M RUB in 2027 was postponed). If revenue exceeds 20M RUB for full-year 2026, VAT liability starts on 2027-01-01; if exceeded cumulatively during 2027, it starts on the 1st day of the following month. When combining USN + PSN, revenues are summed.
- **Reduced USN VAT rates (without input VAT deduction rights):**
  - The USN deflator coefficient for **2027** is **1.153** *(verify the final published Ministry of Economic Development order with an accountant)*.
  - **5%** — for revenue up to **288.25M RUB** ($250\text{M} \times 1.153$).
  - **7%** — for revenue above 288.25M RUB and up to the overall USN cap of **518.85M RUB** ($450\text{M} \times 1.153$).
- **Regional USN tax relief (Federal Law No. 363):** starting in 2027, regions' authority to lower USN rates is substantially restricted to a federal list of priority sectors *(retail and several services are excluded — verify the seller's specific OKVED code with an accountant)*.
- **54-FZ enforcement:** cash-discipline enforcement has been tightened (including registers of violators). Moving from USN exemption into VAT triggers electronic VAT invoices and electronic filing (TCS).

### 1.3. YooKassa `vat_code` Table (`1..12`, Current for 2027)

| `vat_code` | VAT Rate | Status as of `2027-01-01` |
| :---: | :--- | :--- |
| `1` | No VAT | Active (USN up to 20M RUB, PSN, and other exempt taxpayers) |
| `2` | 0% | Active |
| `3` | 10% | Active |
| `4` | 20% | Historical (prior to 2026-01-01; adjustments/offsets only) |
| `5` | 10/110 | Active (advances / calculated rate) |
| `6` | 20/120 | Historical (prior to 2026-01-01; adjustments/offsets only) |
| `7` | **5%** | Active (special USN rate) |
| `8` | **7%** | Active (special USN rate) |
| `9` | **5/105** | Active (calculated special USN rate) |
| `10` | **7/107** | Active (calculated special USN rate) |
| `11` | **22%** | **Standard rate since 2026-01-01** |
| `12` | **22/122** | **Standard calculated rate since 2026-01-01** |

---

## 2. Professional Income Tax / Self-Employed (`422-FZ`)

- **Experiment duration:** through **2028-12-31** (Art. 1 of Federal Law No. 422-FZ of 2018-11-27).
- **Annual revenue cap:** **2.4M RUB** (not indexed; exceeding it results in deregistration from NPD with 20 calendar days to choose a new regime, e.g., IE under USN/AUSN).
- **Critical restriction for marketplaces (Art. 4(2)(5) of 422-FZ):** a self-employed person **may not** act as an agent, commission agent, or attorney (collecting payment for third-party goods and retaining a commission). Therefore:
  - In Stage 1, the platform uses **`SeparatePaymentsRouting`** (a separate direct payment to each seller's store).
  - Split payments (`SplitPaymentsRouting`) or escrow ("Safe Deal") require the platform owner to hold **IE or LLC** status and a separate agreement with YooKassa.
- **Product restrictions:** only self-produced goods (`is_resale=False`), non-excisable (`is_excisable=False`), and not subject to mandatory Chestny ZNAK marking (`requires_marking=False`).
- **Taxable base and Moy Nalog (My Tax) receipts:** tax (4% from individuals / 6% from IEs and legal entities) is calculated on **the full amount paid by the buyer before deducting YooKassa's commission**. Official automation uses YooKassa's **Receipts for Self-Employed** service with partner confirmation of **YooMoney NBCO LLC** inside the Federal Tax Service **Moy Nalog (My Tax)** app (*Other → Partners*). On refund, the receipt is voided.

---

## 3. Personal Data (`152-FZ`, `420-FZ`, `421-FZ`, `156-FZ`, `41-FZ`)

- **Database localization (Art. 18(5) of 152-FZ):** initial collection, recording, and storage of Russian citizens' personal data (PD) must physically reside in a data center within Russia (user consent **does not waive** this requirement). Fines for localization violations for legal entities/IEs reach **1–6M RUB** (up to **18M RUB** for repeat offenses).
- **Roskomnadzor (RKN) notification (Art. 22 of 152-FZ):** must be filed before processing PD. Effective 2025-05-30, the fine for failing to notify (**Art. 13.11(10) of KoAP**, Federal Law No. 420-FZ) is **100,000–300,000 RUB** for commercial legal entities and IEs.
- **Separate consent (Federal Law No. 156-FZ, effective September 2025):** consent to PD processing must be executed **strictly separately** from the public offer (terms of service) and privacy policy; the checkout checkbox must be **unchecked by default**.
- **Breach notifications and fines (`420-FZ`, effective 2025-05-30; `421-FZ` — Art. 272.1 of the RF Criminal Code):**
  - RKN breach notification deadlines: **24 hours** (initial notice) and **72 hours** (results of internal investigation).
  - Summary of fines under **Art. 13.11 of KoAP** *(confirm exact subsection and IE vs. LLC status with a lawyer)*:
    - Unlawful processing / incompatibility with stated purposes (Part 1): legal entities **150–300k RUB** (repeat — **300–500k RUB**).
    - Breach of 1–10k data subjects: legal entities **3–5M RUB**.
    - Breach of 10–100k data subjects: legal entities **5–10M RUB**.
    - Breach of > 100k data subjects: legal entities **10–15M RUB**.
    - Breach of biometric/special categories: up to **15–20M RUB**.
    - **Repeat breach:** turnover-based fine of **1%–3% of revenue** (**20M** to **500M RUB**).
    - Criminal liability (**Art. 272.1 of the RF Criminal Code**): for unlawful trafficking/transfer of PD databases (up to 10 years' imprisonment with aggravating circumstances).
    - The 50% early-payment discount does not apply to breach fines.
- **Cross-border transfer (Art. 12 of 152-FZ) and foreign messenger restrictions (`41-FZ` / `149-FZ`):**
  - Per RKN guidance, correspondence between Russian residents inside Telegram does not by itself constitute cross-border transfer; however, using foreign servers/CRM/email/AI requires a separate **prior RKN notification**.
  - **Federal Law No. 41-FZ (effective 2025-06-01, amendments to Art. 10 of 149-FZ):** the ban on sending PD, receipts, and order statuses via foreign messengers (Telegram, WhatsApp) applies to government bodies, banks, telecom operators, state companies, social networks, and **large marketplaces / aggregators with > 500,000 daily Russian users**. Regular SME stores may communicate with customers given valid 152-FZ consent and Russian DB localization, but scaling plans should treat **MAX** and email as the primary domestic communication contour.

---

## 4. Consumer Protection (`ZoZPP`, `RF Government Decree No. 2463`)

- **Distance selling (Art. 26.1 of ZoZPP, RF Government Decree No. 2463 of 2020-12-31):** mandatory disclosure of seller details, price (including full delivery price prior to payment), consumer properties, and delivery/return timelines and terms. Effective **2026-09-01**, products subject to mandatory certification/declaration must include links to the Rosakkreditatsiya / EAEU registers on the product page.
- **Return window for goods of proper quality:** **7 calendar days** after receipt (if salable condition is preserved); **3 months** if return procedures and deadlines were not provided to the buyer **in writing** upon delivery.
- **Refund deadline:** no later than **10 calendar days** from the date the claim is submitted (minus the seller's return shipping costs).
- **Exception:** goods with **individually defined properties**, custom-made for a specific buyer.
- **Electronic claims:** sellers must accept claims/return requests electronically (email/form) and observe pre-trial dispute resolution procedures.
- **Chestny ZNAK marking:** marked product categories must be withdrawn from circulation via KKT or the Chestny ZNAK portal (and self-employed NPD sellers are prohibited from selling such goods).

---

## 5. Advertising (`38-FZ`, Ban on Telegram Advertising Effective `2027-01-01`)

- **General labeling (Art. 18.1 of 38-FZ):** all online advertising targeting Russia requires an **Ad / Advertisement** label, advertiser details (name/TIN/link), an **ERID** token issued via an ORD, and monthly reporting to ERIR. Fines under Art. 14.3 of KoAP reach **500,000 RUB** for legal entities.
- **Telegram (effective `2027-01-01`):** strict **FAS** enforcement took effect prohibiting **advertising placements on Telegram and YouTube** (Art. 5(10.7) of 38-FZ). Sponsored posts, integrations, promo codes, and barter reviews on Telegram carry fines up to **500,000 RUB**. *Distinguish carefully between a storefront/service bot (`t.me/...`) and paid ad integrations — confirm with a Russian lawyer.*
- **MAX:** operates within the Russian legal framework and is fully governed by standard **38-FZ** labeling rules (ERID + ORD + ERIR for all ad integrations and sponsored placements).

---

## 6. Legal Disclosures, Payments, and Delivery

- **Mandatory storefront disclosures:**
  - Self-employed (NPD): full name, status, TIN (INN, 12 digits), email/phone, address for claims.
  - IE / LLC: legal/full name, TIN (INN), OGRNIP/OGRN, registered address and address for claims, tax regime, contact details.
- **Payments:** YooKassa (Mir, RF cards, SBP), mandatory statement that payments are secured by YooMoney NBCO LLC, and display of payment-method logos for onboarding review.
- **Delivery:** CDEK (primary live carrier), Russian Post, Ozon Delivery; Yandex Delivery B2B adapter (`YandexDeliveryProvider`) is implemented for IE/LLC contracts and supersedes retired Boxberry (`2025-10-01`, removed in Phase 3); 5Post is currently a stub in code.

---

## 7. Compliance with Current `marketbase` / `artmarket` Code and Stage 2–3 Gaps

| Russian Requirement | Where Implemented in Code | Status | Remaining Gaps |
| :--- | :--- | :---: | :--- |
| YooKassa `vat_code` `1..12` (22%, 5%, 7%) | `market_base/core/tax.py:DEFAULT_YOOKASSA_VAT_CODES` | **Done** | Verify calculated rates when adding prepayments/offsets (currently `full_payment`). |
| `tax_system_code` (1..6) and forbidding `receipt` for NPD | `market_base/payments/receipts.py:Fz54ReceiptStrategy`, `NpdReceiptStrategy` | **Done** | Enable automated Moy Nalog (My Tax) receipts in the YooKassa dashboard in Stage 2. |
| Ban on resale/excise/marking for NPD | `AbstractProduct.clean()`, `artmarket/models.py:Product.clean()` | **Done** | — |
| `SeparatePaymentsRouting` (no NPD agency scheme) | `market_base/payments/routing.py` | **Done** | When switching to LLC/IE — `SplitPaymentsRouting` + YooKassa agreement. |
| Unchecked 152-FZ consent checkbox + timestamp | `cart.html`, `views.py:create_order`, `Order.pd_consent_at` | **Done** | Extract a dedicated "Consent to Personal Data Processing" page (156-FZ) separate from the Privacy Policy text. |
| PD protection in `/orders/<id>/` (152-FZ) | `artmarket/views.py:order_status` | **Gap (High)** | **IDOR** — close with a signed token in Stage 3 (`AM-SEC-02`, `MB-SEC-01`). |
| PD minimization in chat messages and logs | `artmarket/views.py:_format_order_message`; `market_base` | **Partial** | `market_base/django_app/views.py:notify_order_paid` still includes the address; `django_smtp.py`/`receipts.py` log email addresses (`MB-SEC-06`). |
| Legal pages (Offer, Policy, Delivery/Returns, Details) | `templates/marketplace/*.html` | **Partial** | No `Seller` exists in the demo DB (`seed_demo_store`); missing Mir/SBP logos; no fields for Rosakkreditatsiya certificate links on `Product`. |
| DB localization in Russia + RKN notifications | Operations contour | **Outside code** | Deploy production in a Russian data center (`deploy/cloud.ru.md`), file RKN notification, verify cross-border transfers (SMTP/Telegram/DaData/OSM). |

---

## 8. Questions Requiring Mandatory Review by a Russian Lawyer / Accountant

1. Confirm operator status with RKN (PD processing notification + cross-border transfer assessment for the Telegram bot, OpenStreetMap Nominatim fallback, and chosen SMTP provider).
2. Verify the final 2027 USN deflator coefficient (`1.153` used in calculations), eligibility for regional USN relief for the specific OKVED code after Federal Law No. 363, and the 20M RUB VAT transition rules.
3. Approve a standalone **Personal Data Processing Consent** text (under 156-FZ, separate from the offer and privacy policy) and a **written return notice** included with distance deliveries (so the 7-day rather than 3-month window under Art. 26.1 of ZoZPP applies).
4. Clarify the boundary between informational/service use of the store's own Telegram bot/channel and prohibited Telegram advertising under FAS guidance effective `2027-01-01`.
5. Confirm which specific catalog products require links to the Rosakkreditatsiya register / EAEU declarations (rule effective 2026-09-01) or Chestny ZNAK marking.
