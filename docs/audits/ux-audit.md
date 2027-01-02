# Interactive UX Audit Report (`Part 3c`)

> 🌐 **Languages:** **English** | [Русский](../ru/audits/ux-audit.md)

> **Audit date:** 2027-01-01 (2027)  
> **Test environment:** isolated demo server `http://127.0.0.1:8091/marketplace/` (`demo_yoomoney.sqlite3`, `MEDIA_ROOT=demo-runtime\media`, 7 demo products with local images, 1 paid demo order `#1`, superuser `demo_admin`). The live local server `:8080` and directory `C:\Code\artmarket-local-data` **were not modified**.  
> **Tooling:** built-in Orca browser (`orca browser`) with live DOM measurements (`scrollWidth`, `clientWidth`, `naturalWidth`, `getBoundingClientRect`), `RU / EN` language switching, empty-search verification, browser console inspection, and visual screenshot review.

---

## 1. Summary Matrix of Modes and Metrics (After Fixes)

| Mode / Screen | Viewport | Horizontal scroll (`scrollW / clientW`) | Broken images | JS console errors | Elements `< 32 px` (`smallTargets`)* | Verdict |
|---|---|---|---|---|---|---|
| Desktop Catalog | `1440×900` | `1425 / 1425` (**none**) | `0 / 7` | `0` | 11 | **OK** |
| Desktop Product Detail | `1440×900` | `1425 / 1425` (**none**) | `0 / 2` | `0` | 10 | **OK** |
| Desktop Cart & Delivery | `1440×900` | `1425 / 1425` (**none**) | `0 / 1` | `0` | 13 | **OK** |
| Desktop Order Status `#1` | `1440×900` | `1425 / 1425` (**none**) | `0 / 0` | `0` | 9 | **OK** |
| Legal: Seller Details | `1440×900` | `1440 / 1440` (**none**) | `0 / 0` | `0` | 9 | **OK** |
| Legal: Public Offer | `1440×900` | `1425 / 1425` (**none**) | `0 / 0` | `0` | 10 | **OK** |
| Legal: Personal Data Policy (152-FZ) | `1440×900` | `1425 / 1425` (**none**) | `0 / 0` | `0` | 10 | **OK** |
| Legal: Delivery and Returns | `1440×900` | `1425 / 1425` (**none**) | `0 / 0` | `0` | 10 | **OK** |
| Admin DB Manager (`/admin/database-tools/`) | `1440×900` | `1425 / 1425` (**none**) | `0 / 0` | `0` | 30 (Django Admin menu links) | **OK** |
| Tablet Catalog | `768×1024` | `753 / 753` (**none**) | `0 / 7` | `0` | 11 | **OK** |
| Tablet Cart | `768×1024` | `753 / 753` (**none**) | `0 / 1` | `0` | 13 | **OK** |
| Mobile Catalog | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 7` | `0` | 10 | **OK** |
| Mobile Product Detail | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 2` | `0` | 9 | **OK** |
| Mobile Cart & Checkout Modal | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 1` | `0` | 20 (incl. checkbox and close button) | **OK** |
| Telegram Mini App Catalog (compact) | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 7` | `0` | 11 | **OK** |
| Telegram Mini App Cart (compact) | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 1` | `0` | 15 | **OK** |
| MAX Mini App Catalog (`/marketplace/max/`) | `390×844` (2x, touch) | `390 / 390` (**none**) | `0 / 7` | `0` | 11 | **OK** |

\* `smallTargets` consists primarily of inline footer links, the `RU | EN` language switcher (borderless text links), the `152-FZ` consent checkbox, and compact `+/-` cart buttons. Primary CTA buttons ("Add to Cart", "Checkout", "Proceed to Payment", "Check Payment") maintain a comfortable `≥ 40–48 px` height.

### Interactive Checks
- **`RU ↔ EN` language switching:** verified on the home page — the navigation link toggled `{"en": "Catalog", "ru": "Каталог"}` without reloading the page.
- **Empty search state (`/marketplace/?search=nonexistent_xyz_2027`):** displays the expected empty-state message `"No products found"` (RU: `Товары не найдены`, `EMPTY_SEARCH_OK=True`).
- **Django Admin index card (`/admin/`):** visible to superusers (`ADMIN_INDEX_CARD=True`), links to `/admin/database-tools/`.
- **Browser console:** `0` errors (`CONSOLE_ERRORS=0`).

---

## 2. UX / CSS Defects Found and Fixed in Stage 2A (P1)

The initial run and **visual inspection of actual screenshots** identified 8 specific defects caused by the static file `static/marketplace/css/app.css` (~12 KB) containing a prebuilt subset of Tailwind without several newer utility classes (and `node`/`npm` not being installed in this environment). All P1 defects were resolved with semantic CSS rules independent of Tailwind rebuilds and re-verified on the restarted `:8091` instance:

1. **Footer links jammed together (P1, all pages):** missing `gap-x-4`, `gap-y-1`.  
   *Fix:* added `.footer-links` with `display: flex; flex-wrap: wrap; justify-content: center; gap: 8px 18px;` in `templates/base.html`.
2. **Washed-out / monochrome payment system badges (P1):** missing `text-emerald-700`, `text-blue-900`.  
   *Fix:* added `.pay-badges`, `.pay-badge`, `.pay-badge-mir` (`#047857`), `.pay-badge-visa` (`#1e3a8a`), `.pay-badge-mc` (`#1e293b`), and `.pay-badge-sbp` (`#312e81`) in `base.html`, applied across the footer, cart summary, and checkout modal (`cart.html`).
3. **Missing borders, shadows, and padding on order and legal pages (P1):** `border-2`, `shadow-[4px/6px_0px_#0f172a]`, and `p-6 sm:p-10` were absent from `app.css`.  
   *Fix:* added `.legal-card` (`base.html`) and `.order-card` (`order_status.html`) with crisp borders, spacing, and responsive padding at `≤ 640 px`.
4. **Collapsed yellow logo square and wrapped cart button in the mobile header (P1):** `w-3.5 h-3.5` were missing, and on `390×844` the cart button wrapped onto 2 lines.  
   *Fix:* added `.brand-dot` (`14×14 px`, `#facc15`), `white-space: nowrap` on nav items, and compact spacing under `@media (max-width: 520px)`.
5. **Clipped payment buttons in the mobile checkout modal and wrapped `350.00 / RUB` (P1):** at `390×844`, the bottom buttons scrolled past the modal fold.  
   *Fix:* added a sticky action bar `.modal-actions-sticky` in `cart.html`, compact vertical layout under `@media (max-width: 640px)`, and `white-space: nowrap` on `#checkoutDeliveryPrice`. Re-capturing `07-mobile-cart-modal.png` confirmed both buttons ("Cancel" and "Proceed to Payment") are fully visible.
6. **Floating "Go to Cart" button obscured legal reading and was oversized on mobile (P1):**  
   *Fix:* hid the button on `order_status.html`, `seller_requisites.html`, `offer.html`, `privacy_policy.html`, and `delivery_returns.html`; resized to `144×42 px` at `≤ 640 px` respecting `env(safe-area-inset-bottom)`.
7. **`4:3` image cropping, uneven catalog card heights, and wrapped "Back to Catalog" link (P1/P2):**  
   *Fix:* switched catalog cards in `marketplace.html` to `display: flex; flex-direction: column; height: 100%;` with prices and "Add to Cart" pinned to the bottom, and changed images to `object-fit: contain` over `#f8fafc`. Added `white-space: nowrap` on the "Back to Catalog" link in `product_detail.html`.
8. **Clipped text inside `<select>` in Block 6 of the Admin DB UI (P1):** in Django Admin's dark theme, the `PostgreSQL (recommended for...` option text was clipped at the bottom.  
   *Fix:* set `min-height: 38px; line-height: 1.4; padding: 6px 10px;` for `.mb-field select` in `db_manager.html`.

---

## 3. Evaluation by Mode and User Journey

### Desktop (`1440×900`)
- Catalog, product detail, cart, checkout modal, order status, and all 4 legal pages render cleanly in a consistent neo-brutalist style (`#0f172a` + offset shadows).
- All 7 cards share equal row height; titles, prices, stock badges, and "Add to Cart" buttons align neatly.
- The Database Management section (`/admin/database-tools/`) is legible in Django Admin's dark theme, logically organized into 6 cards, clearly flags **Demo / test environment**, and never exposes passwords.

### Tablet (`768×1024`)
- The catalog grid reflows cleanly without horizontal scrolling (`753 / 753`).
- The cart and delivery/checkout modal maintain comfortable widths and clear hierarchy.

### Mobile (`390×844`)
- The single-column catalog scrolls smoothly, and the cart button in the header stays on a single line.
- The checkout modal fits completely on screen with payment badges, the `152-FZ` consent checkbox, and the "Cancel" / "Proceed to Payment" buttons.

### Telegram Mini App (`390×844`, `tg-compact`)
- Compact mode respects `--tg-content-safe-area-inset-top` and `env(safe-area-inset-bottom)` with zero horizontal overflow; `BackButton`/`MainButton` integrate through `base.html` and `order_status.html`.

### MAX Mini App (`390×844`, `/marketplace/max/`)
- The `max-compact` shell renders the same catalog with an explanatory MAX Bridge `initData` banner and zero console errors.

---

## 4. Remaining Recommendations (P2 / P3 for Stage 3 and Beyond)

| Priority | Observation | Recommendation |
|---|---|---|
| **P2** | On `390 px` headers, the `.brand-sub` subtitle ("author crafts marketplace") wraps into 3 narrow lines | Hide `.brand-sub` at `@media (max-width: 440px)`, leaving a clean `ArtMarket` title |
| **P2** | Static `app.css` omits several newer Tailwind classes | Add a Tailwind CSS build step in CI (or continue using semantic CSS classes in `base.html`) |
| **P2** | Small interactive targets (`smallTargets`: footer links, `152-FZ` checkbox, `RU | EN` switcher) are below the recommended `44×44 px` touch target size | Increase vertical padding (`padding: 8px 6px`) on mobile footer links and around the `152-FZ` checkbox |
| **P3** | On real iOS/Android WebViews, test on-screen keyboard behavior inside the delivery and checkout modals | During live device testing in Telegram/MAX (Stages 3/5), verify scroll-into-view behavior for `input` fields when the keyboard opens |
| **P3** | Unified cart item count indicator (currently hidden via `display: none` on `#navCartCount`) | Consider a compact count badge next to the Cart button |
| **P3** | Demo order `/marketplace/orders/1/` displays the live creation date `02.01.2027` | Acceptable as-is, or pin `created_at` in `seed_demo_store --with-demo-order` for deterministic screenshots |

---

## 5. Full Index of Saved Screenshots

### YooKassa / YooMoney Moderation (`artmarket/docs/screenshots/yoomoney/`)
1. `01-catalog-desktop.png` — product catalog (Desktop `1440×900`, Mir/Visa/Mastercard/SBP badges)
2. `02-product-detail.png` — product detail page, description, workshop block, and dispatch schedule
3. `03-cart-and-delivery.png` — cart and delivery calculator
4. `04-checkout-modal.png` — checkout modal with `152-FZ` consent and PCI DSS notice
5. `05-order-status.png` — paid demo order `#1` status (tracking number, items, total)
6. `06-legal-requisites.png` — seller details (demo NPD, INN `500100732259`)
7. `07-legal-offer.png` — Public Offer (current for 2027)
8. `08-legal-privacy.png` — Personal Data Processing Policy (`152-FZ`, current for 2027)
9. `09-legal-delivery-returns.png` — delivery and return terms (PP RF No. 2463)
10. `10-admin-db-manager.png` — DB management panel (`/admin/database-tools/`, superuser `demo_admin`)

### UX Audit (`artmarket/docs/screenshots/ux/`)
1. `01-desktop-catalog.png` — Desktop `1440×900` (catalog)
2. `02-desktop-cart.png` — Desktop `1440×900` (cart)
3. `03-tablet-catalog.png` — Tablet `768×1024` (catalog)
4. `04-tablet-cart.png` — Tablet `768×1024` (cart)
5. `05-mobile-catalog.png` — Mobile `390×844` (catalog)
6. `06-mobile-product.png` — Mobile `390×844` (product detail)
7. `07-mobile-cart-modal.png` — Mobile `390×844` (checkout modal)
8. `08-telegram-miniapp-catalog.png` — Telegram Mini App `390×844` (`tg-compact`, catalog)
9. `09-telegram-miniapp-cart.png` — Telegram Mini App `390×844` (`tg-compact`, cart)
10. `10-max-miniapp-catalog.png` — MAX Mini App `390×844` (`/marketplace/max/`, catalog)
