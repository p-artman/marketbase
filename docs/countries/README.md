# Multilingual and Multi-Country Legal Requirements Registry (`marketbase`)

> 🌐 **Languages:** **English** | [Русский](../ru/countries/README.md)

> **Last updated:** `2027-01-01`  
> **Document status:** reference and technical registry of requirements for designing and operating `marketbase` / `artmarket` in Russia and EAEU markets.  
> **Legal disclaimer:** the materials in this section are provided solely for reference and technical purposes and **do not replace** advice from a qualified local lawyer, tax advisor, or accountant. Before entering each country's market, all tax rates, thresholds, terms of service (public offers), privacy policies, and payment provider terms must be reviewed by local specialists.

---

## 1. Country Registry and Support Status

| Country | ISO Code | Currency | Status in `marketbase` | Legal Document | Notes |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **Russia** | `RU` | `RUB` (₽) | **Implemented** (Phase 1–3 foundation) | [`ru/legal.md`](./ru/legal.md) | 54-FZ, 422-FZ (NPD), 152-FZ, ZoZPP / RF Government Decree No. 2463, 38-FZ, YooKassa / T-Bank Kassa (IE/LLC), CDEK / Russian Post / Ozon / Yandex Delivery (IE/LLC; Boxberry removed). |
| **Belarus** | `BY` | `BYN` (Br) / `RUB` | **Planned (EAEU)** | [`by/legal.md`](./by/legal.md) | Baseline CDEK readiness (`country_code='BY'`). Requires BelGIE / Decree No. 60 (for a local store), Trade Register, ERIP / Belkart-Mir, SKKO/SKNO, and VAT under Art. 141-1 of the Belarus Tax Code. |
| **Kazakhstan** | `KZ` | `KZT` (₸) / `RUB` | **Planned (EAEU)** | [`kz/legal.md`](./kz/legal.md) | Requires PD localization (Law No. 94-V), compliance with the New Tax Code of Kazakhstan with **16%** VAT (from 2026-01-01), conditional registration with SRC (KGD), Kaspi / FreedomPay, WebKassa / OFD, and `kk`/`ru` bilingualism. |
| *New country* | `XX` | — | **Onboarding template** | [`country-onboarding-template.md`](./country-onboarding-template.md) | Mandatory legal and technical checklist for adding any next jurisdiction. |

---

## 2. Summary Comparison Table (`2027-01-01`)

| Criterion | Russia (`RU`) | Belarus (`BY`) | Kazakhstan (`KZ`) |
| :--- | :--- | :--- | :--- |
| **Currency** | `RUB` (Russian ruble) | `BYN` (Belarusian ruble; cross-border cards also `RUB`) | `KZT` (Kazakhstani tenge; cross-border cards also `RUB`) |
| **Standard VAT rate (2027)** | **22%** (since 2026-01-01; previously 20%); USN **5%** / **7%** (exemption threshold **20M RUB** for 2026–2028, Federal Law No. 228-FZ) | **20%** (verify Art. 141-1 of the Belarus Tax Code for distance sales from Russia; for local sellers, per the Belarus Tax Code) | **16%** (since 2026-01-01 under the New Tax Code of Kazakhstan; previously 12%); VAT threshold **10,000 MCI** (~46.93M KZT at the base 2027 MCI of **4,693 KZT**) |
| **Fiscalization** | 54-FZ (online cash register / YooKassa, `vat_code 1..12`) or 422-FZ NPD (Moy Nalog / My Tax, **2.4M RUB** limit) | Local: cash register / software POS with **SKNO / SKKO**. Cross-border from Russia: RF 54-FZ/NPD + Belarus VAT review | Local: online cash register (KKM) + **OFD** / **WebKassa**. Cross-border from Russia: RF 54-FZ/NPD + conditional SRC (KGD) registration |
| **Personal data law & regulator** | **152-FZ**, **420-FZ**, **156-FZ**, **41-FZ**; regulator **Roskomnadzor (RKN)** | **Belarus Law No. 99-Z**; regulator **NCPDP** | **Kazakhstan Law No. 94-V** (incl. Art. 16 cross-border transfer); competent authority MDDIAI |
| **Database localization** | Yes (Art. 18(5) of 152-FZ — servers in Russia) | Hosting in Belarus and **BelGIE** registration required for commercial websites/stores in Belarus (Decree No. 60); verify cross-border case with a Belarus lawyer | Yes (Art. 12 of Law No. 94-V — databases containing PD of Kazakh citizens must be stored on servers in Kazakhstan) |
| **Return window (distance sales)** | **7 days** (**3 months** without a written notice); refund within **10 days** (ZoZPP Art. 26.1, Decree No. 2463) | **14 days** (Belarus Law No. 90-Z; check exclusions and list of non-returnable goods) | **14 calendar days** (Kazakhstan Law No. 274-IV on Consumer Rights Protection) |
| **Payment rails** | **YooKassa / YooMoney** (Mir, RF cards, SBP) | **ERIP**, **Belkart**, **Mir** (Belkart-Mir), local acquirers (bePaid, WEBPAY, etc.) | **Kaspi Pay / QR**, **FreedomPay**, Visa/Mastercard/Mir cards (subject to bank restrictions) |
| **Delivery carriers** | CDEK (`country_code='RU'`), Russian Post, Ozon Delivery, Yandex Delivery (`YandexDeliveryProvider`, IE/LLC; Boxberry removed), 5Post (*stub*) | **CDEK** `RU→BY` (`country_code='BY'` supported), Russian Post / Belpochta, Evropochta | **CDEK** `RU→KZ` (`country_code='KZ'`), DPD, Russian Post / Kazpost, Yandex Delivery KZ |
| **Advertising & messengers** | **38-FZ** (`ERID` / ORD / ERIR); **ban on advertising in Telegram effective 2027-01-01 (FAS)**; **MAX** — general labeling rules | Belarus Law on Advertising + Register of Advertising Distributors (**MART**); ban on direct social-media sales without a `.by`/`.bel` website and Trade Register entry | Kazakhstan Law on Advertising + **Law on Languages** requirements (`kk` + `ru` for storefront and labeling) |
| **Status in `marketbase`** | **Implemented** (Stage 1) | Partial (`CdekProvider.country_code`) | Not started (design phase) |

---

## 3. Documentation Maintenance Procedure

1. Whenever tax, consumer protection, or information law changes (typically on January 1 and September 1 of each calendar year), update the corresponding `<country>/legal.md` and refresh its `Last updated` line.
2. To add a new country, copy [`country-onboarding-template.md`](./country-onboarding-template.md) to `docs/countries/<iso_code>/legal.md`, complete every section, confirm contested points with a local lawyer, and add a row to the tables above.
