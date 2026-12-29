# Import & LC Management (`lc_flow`) — Product Context & Progress Log

This document serves as the single source of truth for **business context, architectural decisions, bug fixes, and chronological commit history** of the `lc_flow` Odoo 20 module.

> **Development & Commit Rule:**
> 1. Always explain the *reason* and *proposed solution* to the user and obtain explicit approval **before** editing code.
> 2. Before every commit, append a new entry to the **Chronological Commit Log** below explaining **Why (Problem / Business Need)**, **What Changed (Fix / Feature)**, and **Files Touched**, and push `progress.md` together with the code.

---

## 1. End-to-End Business Flow (Bangladesh Import Lifecycle)

1. **Import Indent (`lc.indent`):** Pre-PI price quotation brought by a Local Indentor on behalf of a Foreign Supplier in foreign currency (e.g., `USD`).
2. **Proforma Invoice (`lc.proforma.invoice`) & Purchase Order (`purchase.order`):**
   - **PI:** Official supplier trade document containing Supplier PI No., HS Code, Port of Loading (POL), and Port of Discharge (POD) — legally required to open an LC.
   - **PO:** Internal procurement document generated in 1 click from PI to drive Warehouse Receipts (`WH/IN`) and 3-way Vendor Bill matching.
3. **Letter of Credit (`lc.application`) & Amendments (`lc.amendment`):**
   - Tracks Bank LC Number, Issuing/Advising Bank, Tolerance %, Partial Shipment rules, 8-step Mandatory Lifecycle Progress, LC Margin Deposit, Bank Charges, and LTR/UPAS financing.
4. **Import Shipment (`lc.shipment`) & Trade Documents (`lc.document`):**
   - Supports full or partial shipments (Sea / Air / Road), BL/AWB, Vessel, Containers, ETD/ETA, Trade Document verification checklist (CI, PL, BL, COO, Insurance), and automatic CI vs PL vs BL vs PI quantity/price discrepancy control (`warn` or `block` policy).
5. **Customs Clearance & Bill of Entry (`lc.customs.clearance`):**
   - Tracks ASYCUDA B/E No., IGM, C&F Agent, Challan Ref, Release Order, and splits **Non-Recoverable Duties (`CD`, `RD`, `SD` $\rightarrow$ Inventory Cost)** from **Recoverable Taxes (`VAT`, `AIT`, `AT` $\rightarrow$ Current Asset)**.
6. **Warehouse Receipt (`stock.picking`), Clearing & Landed Cost (`stock.landed.cost`):**
   - Goods are received into inventory under `Average Cost (AVCO)`. Acquisition bills (C&F, Freight, Insurance) reconcile through `LC Landed Cost Clearing` against validated Landed Costs, updating product unit cost (`standard_price`).
7. **LC Settlement (`lc.settlement.wizard`) & Financial Summary:**
   - Settles Supplier Payable using LC Margin Deposit, LTR/UPAS Bank Loan, and/or Direct Bank Payment while automatically booking Foreign Exchange Gain/Loss (`booked_rate` vs `settlement_rate`).

---

## 2. Key Technical & Accounting Design Decisions

- **Reusing Odoo Core Accounting Engine:** Rather than replacing `account.move` / `account.account`, `lc_flow` extends them (`lc_id`, `lc_shipment_id`, `import_cost_type`) so Odoo Inventory Valuation (`stock_account`) and Landed Costs (`stock_landed_costs`) remain 100% native.
- **Odoo 20 Community Visibility Bypass (`group_account_readonly`):** In Odoo 20 Community, `Accounting: Administrator` (`group_account_manager`) only implies `group_account_invoice`, hiding `product.category` Costing fields and Vendor Bill line `account_id`. `lc_flow` explicitly exposes **Costing & Valuation (`AVCO`)** on Product Categories and **`Account`** on Invoice Lines for `lc_flow.group_lc_manager`.
- **Bangladesh Customs Tax Separation:** `CD/RD/SD` flow into Landed Cost (`not is_recoverable`), whereas `VAT` and `AIT` (`is_recoverable = True`) post via `Post VAT & AIT Entry` to `Input VAT Receivable` and `Advance Income Tax (AIT)` asset accounts so product unit cost is never inflated by recoverable taxes.
- **Clearing Account Reconciliation:** Vendor Bills for C&F/Freight/Duty default to `LC Landed Cost Clearing` (`company_id.lc_clearing_account_id`), and `button_create_landed_costs` preserves that exact clearing account on `stock.landed.cost` lines so the clearing account nets to `0.00` once validated.

---

## 3. Chronological Commit Log

### `3a8f156` — 2026-11-27
**Title:** `feat(lc_flow): initial MVP of Import & LC Management module for Odoo 20`
- **Why (Business Need):** Standard Odoo lacks commercial import workflows required by Bangladeshi importers (Indents, PIs, Bank LCs, Amendments, Multi-Shipments, B/E Customs Clearance, and LC-centric dashboards).
- **What Changed:** Built end-to-end models, views, security groups (`group_lc_user`, `group_lc_manager`), sequences, master data (ports, LC types, landed cost service products), QWeb PDF reports, OWL Dashboard, Inventory Explorer, collapsible left drawer, and slide-out chatter.
- **Files:** Initial 58 module files (`models/`, `views/`, `static/src/`, `report/`, `security/`, `data/`).

### `64ff274` — 2026-11-27
**Title:** `docs(lc_flow): add README with features, requirements, and installation guide`
- **Why:** Needed clear onboarding documentation for module setup, dependencies, and feature overview.
- **What Changed:** Added comprehensive `README.md`.
- **Files:** `README.md`.

### `45f6907` — 2026-11-27
**Title:** `feat(lc_flow): add default issuing bank on vendor and auto-select on LC`
- **Why:** Importers repeatedly open LCs through a preferred Issuing Bank for specific suppliers; selecting it manually every time was repetitive, and Beneficiary dropdowns needed clean party filtering.
- **What Changed:** Added `default_issuing_bank_id` on `res.partner` and auto-populated `issuing_bank_id` on `lc.application` via onchange, create, and PI `Apply for LC`. Filtered LC Beneficiary to vendor/untyped partners.
- **Files:** `models/res_partner.py`, `models/lc_application.py`, `models/lc_proforma_invoice.py`, `views/res_partner_views.xml`, `views/lc_application_views.xml`.

### `58bbe2c` — 2026-11-27
**Title:** `feat(lc_flow): add transport mode (Sea/Air/Road) to Customs Clearance & Dashboard`
- **Why:** Customs clearance teams and management needed visibility into arrival mode (Chattogram Sea Port vs Dhaka Airport vs Land Port) directly on B/E records and Dashboard KPIs.
- **What Changed:** Added `transport_mode` on `lc.customs.clearance` synced from `shipment_id`, exposed it in list/form/search views, and added Sea/Air/Road breakdown counts to the Dashboard Customs KPI card.
- **Files:** `models/lc_customs_clearance.py`, `views/lc_customs_clearance_views.xml`, `models/lc_dashboard.py`, `static/src/dashboard/lc_dashboard.xml`.

### `cba6648` — 2026-11-28
**Title:** `style(lc_flow): add Corporate Navy theme, two-tier navbar, and dashboard KPI fallback`
- **Why:** Default Odoo purple styling did not match commercial trade software aesthetics, and clicking Dashboard KPI cards when active/pending count was `0` showed an empty screen instead of historical records.
- **What Changed:** Added Corporate Navy (`#0F4C81`) & Teal (`#0D9488`) SCSS theme, card-style sheets, two-tier dark navy navbar, and fallback domains on Dashboard KPI cards.
- **Files:** `__manifest__.py`, `static/src/theme/primary_variables.scss`, `static/src/theme/backend_theme.scss`, `static/src/dashboard/lc_dashboard.xml`.

### `8ab8ad2` — 2026-11-28
**Title:** `build(deploy): add Dockerfile, Neon entrypoint, and Hugging Face Spaces guide`
- **Why:** Needed a zero-cost cloud deployment pipeline to host live Odoo 20 + `lc_flow` demos backed by serverless PostgreSQL (Neon.tech).
- **What Changed:** Added Ubuntu 24.04 + Odoo 20 `Dockerfile` (with `wkhtmltopdf`), `entrypoint.sh` auto-parsing `DATABASE_URL` and auto-initializing `lc_flow`, `.dockerignore`, and `DEPLOY_HUGGINGFACE.md`.
- **Files:** `Dockerfile`, `entrypoint.sh`, `.dockerignore`, `DEPLOY_HUGGINGFACE.md`.

### `0bcc096` — 2026-11-30
**Title:** `feat(accounting): add LC margin/LTR/FX entries, VAT/AIT separation, clearing reconciliation, financial summary & accounts balance list`
- **Why:**
  1. Product unit cost was not updating on Landed Cost because `Average Cost (AVCO)` on `product.category` was hidden in Odoo Community (`group_account_readonly`).
  2. Warehouse receipts (`WH/IN`) could not link to Shipments still in `draft`/`arrived` states due to overly restrictive domain on `stock_picking.py`.
  3. Commercial & Accounting teams needed automated journal entries for **LC Margin Deposit & Bank Charges**, **LTR/UPAS Loan & FX Gain/Loss settlement**, **Customs CD/RD vs Recoverable VAT/AIT separation**, **Vendor Bill ↔ Landed Cost clearing reconciliation**, **1-click LC Financial Summary PDF**, and a clean **Accounts (Balances)** list view with Type filtering.
- **What Changed:**
  - Exposed **Costing & Valuation** tab (`property_cost_method`, `property_valuation`) on `product.category` for LC Managers.
  - Relaxed `lc_shipment_id` domain on `stock.picking` to `[('state', '!=', 'cancelled')]`.
  - Added 6 default LC accounts + `Auto-Setup LC Accounts` button in Settings (`res.config.settings`).
  - Added `Post Margin & Charges` and `lc.settlement.wizard` (`Settle LC / LTR & FX`) on `lc.application`.
  - Split `non_recoverable_duty_amount` vs `recoverable_vat_amount` / `recoverable_ait_amount` and added `Post VAT & AIT Entry` on `lc.customs.clearance`.
  - Added Bill ↔ Landed Cost clearing variance tracking on `lc.shipment`, **Financial Summary** tab & PDF table on `lc.application`, and **Accounting → Accounts (Balances)** list/search view with row-level `Ledger` button.
- **Files:** 21 files across `models/`, `views/`, `report/`, `security/`, and `static/src/dashboard/`.

### `d19ba1e` — 2026-11-30
**Title:** `fix(lc_flow): compute implied FX rate from lc_amount_company and use partner_id in settlement wizard`
- **Why:** `lc.application` stores `lc_amount` and `lc_amount_company` (via `lc.company.currency.mixin`) rather than an `exchange_rate` field, and names the supplier field `partner_id` (not `supplier_id`). Opening or confirming the settlement wizard would have raised `AttributeError`.
- **What Changed:** Computed `implied_rate = lc_amount_company / lc_amount` for default wizard rates, replaced `lc.supplier_id` with `lc.partner_id`, and used `lc.issuing_bank_id` directly as partner on LTR lines.
- **Files:** `models/lc_application.py`, `models/lc_settlement_wizard.py`.

### `34e0667` — 2026-11-30
**Title:** `fix(lc_flow): auto-sync shipment received_qty, expose bill line account_id, and preserve clearing account on landed costs`
- **Why:** Discovered during end-to-end user testing:
  1. Clicking `Goods Received` on Shipment locked `line_ids` (`readonly`), preventing entry of `received_qty` and leaving `Short Qty = 1,000`.
  2. Returned receipts (`WH/IN/00004`) were still being auto-selected alongside active receipts (`WH/IN/00005`) when creating Landed Costs, splitting costs in half.
  3. Vendor Bill line `Account` column was hidden in Odoo Community (`group_account_readonly`), and Odoo core's `+ Landed Costs` button on Vendor Bills ignored the bill line's `LC Landed Cost Clearing` account and hardcoded `Expenses`.
- **What Changed:**
  - Kept `received_qty` and `damaged_qty` editable in `received` state, added automatic net receipt sync (`incoming` minus `returns`) on `Goods Received`, and added a `Sync Received Qty` header button.
  - Filtered out returned pickings when auto-populating `picking_ids` on Landed Costs.
  - Exposed `account_id` on Vendor Bill lines for `group_lc_manager`, auto-defaulted `LC Landed Cost Clearing` on LC bill/landed cost lines, and overrode `button_create_landed_costs` to preserve the bill line's `account_id` and LC/Shipment links.
- **Files:** `models/lc_shipment.py`, `views/lc_shipment_views.xml`, `models/account_move.py`, `views/account_move_views.xml`, `models/stock_landed_cost.py`.

### `0687d6b` — 2026-11-30
**Title:** `feat(lc_flow): track settled_fcy_amount and hide Settle LC button once fully settled`
- **Why:** After settling 100% of an LC (`$10,000`), the `Settle LC / LTR & FX` button remained visible on the LC header, creating a risk of accidental duplicate settlement while still needing to support multi-installment partial settlements when `< 100%` is settled.
- **What Changed:** Added `settled_fcy_amount` and computed `is_fully_settled` on `lc.application`, defaulted wizard `lc_fcy_amount` to remaining unsettled FCY, updated `settled_fcy_amount` on settlement confirmation, and hid `Settle LC / LTR & FX` once `is_fully_settled` is `True`.
- **Files:** `models/lc_application.py`, `models/lc_settlement_wizard.py`, `views/lc_application_views.xml`.

### `2db4890` — 2026-11-30
**Title:** `docs(lc_flow): add progress.md with full product context, architecture decisions, and commit history`
- **Why:** Maintain complete product, business, and engineering context inside the repository so every past and future change has a documented rationale (`Why` + `What`).
- **What Changed:** Created `progress.md` covering the end-to-end Bangladesh import flow, technical/accounting design choices, and detailed rationale for all commits from initial MVP through end-to-end verification.
- **Files:** `progress.md`.

### `4ab3cc2` — 2026-12-01
**Title:** `feat(dashboard): add 4 native Odoo Chart.js executive analytics charts to LC Command Center`
- **Why:** The Import & LC Command Center dashboard only displayed KPI tiles, tables, and static progress bars without visual BI charts for landed cost build-up, bank financing exposure, 6-month volume trends, or customs tax recovery splits.
- **What Changed:**
  - Added `_get_charts_data()` in `models/lc_dashboard.py` computing live datasets for: (1) Landed Cost & FX Waterfall (`[start, end]` floating bars), (2) Bank-wise LC Exposure, Margin Locked & LTR Loan grouped bars, (3) 6-Month LC Volume vs Landed Shipments mixed bar+line trend, and (4) Customs Non-Recoverable Duty vs Recoverable VAT & AIT doughnut split.
  - Integrated Odoo 20's native `useChart` (`@web/core/utils/chart_hook` / `Chart.js v4.5.0`) in `lc_dashboard.js`, `lc_dashboard.xml`, and `lc_dashboard.scss` with interactive click-to-drilldown and zero external JS dependencies.
- **Files:** `models/lc_dashboard.py`, `static/src/dashboard/lc_dashboard.js`, `static/src/dashboard/lc_dashboard.xml`, `static/src/dashboard/lc_dashboard.scss`, `progress.md`.

### `1e5c9f8` — 2026-12-05
**Title:** `feat(dashboard): show latest 3 Active LCs & Shipments with View All total counts`
- **Why:** Showing up to 8 rows in both Dashboard summary tables made the Command Center unnecessarily tall once more LCs and Shipments were created; management wanted to see only the latest 3 records on the dashboard and open the full list via `View All`.
- **What Changed:**
  - Changed `_get_active_lcs()` and `_get_live_shipments()` in `models/lc_dashboard.py` from `limit=8` to `order='id desc', limit=3`.
  - Added `active_lc_total` and `shipment_total` counts in `get_dashboard_data()` and displayed them on the `View All (N) →` links with updated subtitles in `static/src/dashboard/lc_dashboard.xml`.
- **Files:** `models/lc_dashboard.py`, `static/src/dashboard/lc_dashboard.xml`.

### `f2f67c2` — 2026-12-05
**Title:** `feat(stock_picking): auto-populate receipt lines from Shipment onchange and value moves from Shipment price`
- **Why:** Selecting an `Import Shipment` on a manual draft receipt (`Inventory -> Receipts`) filled `lc_id` but left `Operations` lines empty, and validating a non-PO shipment receipt in Odoo 20 left `stock.move.value = 0.0` and product `AVCO` cost (`standard_price`) stuck at `0.00`.
- **What Changed:**
  - Added `StockPicking._onchange_lc_shipment_id()` in `models/stock_picking.py` to auto-fill `lc_id`, `partner_id`, `origin`, and unreceived product lines (`move_ids`) when `move_ids` is empty on a draft receipt (preserving PO-generated moves when present).
  - Extended `StockMove._get_value_from_quotation()` to value non-PO incoming LC Shipment receipts from the shipment line's FCY price converted into company currency (BDT) at the shipment date, updating product AVCO cost on receipt validation.
- **Files:** `models/stock_picking.py`, `progress.md`.

### `Latest` — 2026-12-09
**Title:** `feat(lc_flow): add Receipts Entry Date, Shipment Vendor Bill & Landed Cost auto-fill, fix bill labels & duty double-counting`
- **Why:** Discovered during end-to-end demo entry on `SHP/2026/0012`:
  1. `/odoo/receipts` hid `Effective Date` and had no `Entry Date` column (`Scheduled Date` disappeared once `Done`).
  2. Shipment detail page hid the `Vendor Bills` stat button when `0` bills existed and lacked a 1-click `Create Vendor Bill` action.
  3. On Vendor Bill form, `lc_id`, `lc_shipment_id`, and `import_cost_type` had no left labels because they were injected inside `partner_id`'s `div.o_col`.
  4. Selecting `Foreign Supplier Commercial Invoice` on a Shipment-linked Vendor Bill required manually re-typing supplier, currency, and product lines.
  5. Clicking `Create Landed Cost` on a Shipment created an empty draft instead of pulling un-landed posted acquisition bill lines, and `_compute_cost_breakdown()` double-counted Customs Duty when billed alongside a Customs Clearance (B/E) and bucketed mixed bills by header instead of per line.
- **What Changed:**
  - Inherited `stock.vpicktree` in `views/stock_picking_views.xml` to display `Entry Date` (`create_date`, `widget="date"`) and `Effective Date` (`date_done`, `widget="date"`).
  - Added `Create Vendor Bill` header button and always-visible `Vendor Bills` stat button on `lc.shipment` (`models/lc_shipment.py`, `views/lc_shipment_views.xml`) pre-filling `LC` & `Shipment`.
  - Moved `lc_id`, `lc_shipment_id`, and `import_cost_type` into `header_left_group` on `account.view_move_form` (`views/account_move_views.xml`) so left labels render properly.
  - Added `_onchange_supplier_shipment_lines()` in `models/account_move.py` to auto-populate Foreign Supplier, Currency, Ref, and Shipment product lines (with cleared taxes) for `supplier` bills.
  - Updated `action_create_landed_cost()` in `models/lc_shipment.py` to auto-pull un-landed posted acquisition bill lines (`LC Landed Cost Clearing` account) and `vendor_bill_id`, and refactored `_compute_cost_breakdown()` to classify bill lines individually and take `max(billed_duty, clearance_duty)` so Customs Duty is never double-counted.
- **Files:** `views/stock_picking_views.xml`, `models/lc_shipment.py`, `views/lc_shipment_views.xml`, `models/account_move.py`, `views/account_move_views.xml`, `progress.md`.

### `Pending` — 2026-12-10
**Title:** `feat(doc_check): rule-based PI / CI / PL upload & product-wise Discrepancy Matrix (Phase 1)`
- **Why:** Commercial teams receive PI, CI, Packing List, Challan and B/E as PDF / Excel files. Quantity, unit-price and HS-code mismatches between them (and against the system PI / LC) are found by eye today, which causes bank discrepancy charges (e.g. USD 30 + 5 per set) and customs problems. Management asked for a deterministic (no AI) extractor that can be extended to new file layouts without new code.
- **What Changed:**
  - New pure-Python engine `doc_extract/` (no Odoo imports): readers for PDF (pdfplumber word positions), XLSX, XLS, CSV; header-synonym table detection with column geometry; multi-line rows (size / GSM lines); summary totals & charges; header-field regexes (doc no., date, LC no., BIN, currency, HS list); number / HS / size normalisers. All rules live in `doc_extract/config.py` and can be overridden per supplier / document type with an `lc.doc.template` JSON.
  - New models in `models/lc_doc_check.py`: `lc.doc.import` (upload + extraction + auto-sync to the `lc.document` checklist + "Apply to Shipment" for PL/BL qty and CI qty/price), `lc.doc.import.line`, `lc.doc.template`, `lc.product.alias` (learned when a user fixes a match manually).
  - Deterministic one-to-one matching to LC PI lines: learned alias → same size/spec (+HS) → difflib description similarity.
  - `models/lc_doc_check_matrix.py`: `lc.application.get_doc_check_data()` builds the product × document matrix (qty vs PI or linked shipment with LC tolerance, unit price vs PI, HS same-heading warning vs different heading error, missing / extra lines, cumulative CI qty vs PI) and document-level checks (PI no., LC no., currency, goods total, total ≤ LC value, HS list, supplier BIN, document date within LC validity, duplicate uploads).
  - OWL client action `lc_flow.doc_check` (`static/src/doc_check/`): drag-and-drop multi-file upload, colour-coded matrix with filters, document cards, and a detail panel with the source text and PDF page preview; entry points on LC and Shipment forms, menu `Import Operations → Document Check Uploads`, configuration menus for templates and learned aliases.
  - Fixed fresh-install order: `report/lc_reports.xml` now loads before `views/lc_application_views.xml` (the LC form references `action_report_lc_summary`).
  - Shipment mismatch summary now shows unit-cost differences with 4 decimals (was `+0.00` for sub-cent prices).
  - Tests: `tests/test_doc_check.py` (engine + matrix + alias learning).
- **Requires:** `pip install pdfplumber` in the Odoo Python environment for PDF uploads (Excel/CSV work without it). Set *Decimal Accuracy → Product Price* to at least 4 digits for sub-cent unit prices (e.g. USD 0.0192).
- **Files:** `doc_extract/*`, `models/lc_doc_check.py`, `models/lc_doc_check_matrix.py`, `models/__init__.py`, `models/lc_shipment.py`, `views/lc_doc_check_views.xml`, `views/lc_menus.xml`, `data/lc_doc_check_data.xml`, `security/ir.access.csv`, `static/src/doc_check/*`, `tests/*`, `__manifest__.py`, `README.md`, `progress.md`.

### `Pending` — 2026-12-11
**Title:** `feat(doc_check): Phase 2 - LC (MT700/MT707) reading from scanner OCR layer, Values to Confirm, LC-level checks`
- **Why:** LC copies (and B/E) usually arrive as scanned PDFs. Installing Tesseract was rejected as too heavy, but office scanners (e.g. Canon "IJ Scan Utility") already embed an OCR text layer. The LC itself must be checked against the system LC and PIs (dates, amount, PI numbers & dates in F45A, HS list, BIN) before shipping documents are prepared.
- **What Changed:**
  - `doc_extract/swift.py`: SWIFT tag reader for raw (`:20:`) and printed (`F20:`) MT700/MT707 text, OCR-tolerant (fixed letter→digit map only inside numeric tokens, every corrected value flagged `ocr_fixed`). Reads F20, F31C, F31D, F32B, F39A, F43P, F43T, F44C, F45A (HS codes, PI numbers + dates, "TOTAL VALUE"), F47A (BIN, Export LC), F59, F26E, F30. No new Python/system dependency.
  - Image-only PDFs no longer fail: they are accepted with `no_text` so the key values can be typed in.
  - New model `lc.doc.import.field` ("Values to Confirm") with per-type field lists for LC, LC Amendment and B/E; values from a scan stay unconfirmed until a person confirms or edits them; editing marks a value manual + confirmed. Header columns (LC no., date, currency, BIN, HS) are synced from these values.
  - `lc.application._doc_check_fields()`: LC number, issue / expiry / latest shipment dates, currency, amount, F45A total vs F32B amount, tolerance, partial shipment / transhipment, every PI in F45A linked in the system with the same date (and system PIs missing from the LC), PI HS codes covered by the LC, supplier BIN. Mismatches on unconfirmed scanned values are shown as warnings, not errors.
  - Matrix: LC / amendment / B/E documents appear as cards + document-level checks only (no item columns); "Confirm values / Enter values" dialog shows the values next to the PDF.
  - Real findings on the sample BTB LC 2971260404042: F45A states TOTAL VALUE USD 1159.44 while F32B is USD 1169.44; F45A lists 4 PIs (002524, 002743, 003206, 004748) and HS 6217.10.00; BIN required by F47A reads 001926599-0103.
  - Tests: SWIFT reader (scanned print + raw), LC value checks & confirmation flow.
- **Files:** `doc_extract/swift.py`, `doc_extract/__init__.py`, `doc_extract/config.py`, `doc_extract/readers.py`, `models/lc_doc_check.py`, `models/lc_doc_check_matrix.py`, `views/lc_doc_check_views.xml`, `security/ir.access.csv`, `static/src/doc_check/doc_check.js`, `static/src/doc_check/doc_check.xml`, `tests/test_doc_check.py`, `progress.md`.

### `Pending` — 2026-12-11
**Title:** `feat(i18n): English / Bangla interface with language dropdown in Import & LC settings`
- **Why:** Commercial teams asked to use the Import & LC module in Bangla, switchable from the module's own configuration.
- **What Changed:**
  - `i18n/bn.po` (1,358 of 1,374 terms translated: menus, fields, selections, help texts, views, server messages, Document Check UI) and `i18n/lc_flow.pot`. Trade terms (LC, PI, CI, PL, B/E, HS, BIN, C&F, LTR, VAT, AIT) stay in English inside Bangla sentences, as used in practice. Technical strings (report filename expressions, field names, developer errors) are left untranslated on purpose.
  - Settings → Import & LC → Workspace UI & Layout: `Interface Language` (English / বাংলা) and `Apply to` (Only me / All Import & LC users). On change, the language is activated (translations loaded once) and set on the chosen users; saving other settings never overrides a user's own Preferences language.
  - Activating Bangla switches Odoo's bn_IN number format to `1,169.44` (default bn_IN uses a decimal comma).
  - LC progress labels ("Not Shipped", "LC Opened", ...) are now translatable; fixed `_` being shadowed by a loop variable in `_compute_mandatory_progress`.
  - Bengali font fallback (Kohinoor Bangla / Bangla Sangam MN / Noto Sans Bengali / Nirmala UI) in `backend_theme.scss`.
  - Note: Odoo core (Save, Discard, Discuss, Settings...) has almost no Bengali translation upstream, so those stay English.
- **Files:** `i18n/bn.po`, `i18n/lc_flow.pot`, `models/res_config_settings.py`, `views/res_config_settings_views.xml`, `models/lc_application.py`, `static/src/theme/backend_theme.scss`, `progress.md`.

### `Pending` — 2026-12-15
**Title:** `feat(partner): add Default Issuing Bank Branch on Foreign Supplier and auto-fill on LC`
- **Why:** Foreign Suppliers previously stored `default_issuing_bank_id` without the specific issuing bank branch, requiring manual entry of `bank_branch` (`Issuing Bank Branch`) every time an LC was opened or applied from a PI.
- **What Changed:**
  - Added `default_bank_branch` on `res.partner` (`models/res_partner.py`) and exposed it below `default_issuing_bank_id` on the Foreign Supplier form (`views/res_partner_views.xml`).
  - Auto-populated `bank_branch` on `lc.application` during supplier `onchange`, `create`, and PI `Apply for LC` (`models/lc_application.py`, `models/lc_proforma_invoice.py`).
  - Added Bangla translations in `i18n/bn.po`.
- **Files:** `models/res_partner.py`, `views/res_partner_views.xml`, `models/lc_application.py`, `models/lc_proforma_invoice.py`, `i18n/bn.po`, `progress.md`.

### `Pending` — 2026-12-23
**Title:** `fix(import): correct settlement, landed cost, duty and margin accounting; add shipment and amendment controls`
- **Why:** An end-to-end test of a 10,000 USD LC showed wrong balances and missing controls.
- **What Changed:**
  - Settlement: the entry is posted in the LC currency at the open bills' rate and reconciled with the supplier bills, also when the bill is posted after the settlement. It cannot exceed the LC (or shipped) amount, nor use more margin than is posted.
  - Landed cost: each cost line keeps its source (`vendor_bill_line_id` / `customs_clearance_id`), so a cost is never landed twice and later duty can still be added; an open draft is reused.
  - Customs: `Post Duty, VAT & AIT` also posts non-recoverable duty to the clearing account, unless `Duty Billed by C&F Agent` is set or a duty bill exists.
  - Total LC Acquisition Cost no longer counts shipped goods twice.
  - Margin: new `Margin Still at Bank` and `Release Margin`; an LC with margin at the bank cannot be cancelled.
  - Received quantity: receipts without a shipment are only used when they can belong to one shipment, and are split over lines of the same product.
  - Controls: a shipment after the latest shipment date needs an amendment; an LC amount cannot go below its shipped or settled value; amendments are allowed on fully shipped LCs.
  - A Purchase Order created after the LC is linked to the LC and its shipments.
  - `_get_lc_account_specs()` and the amendment model are now extensible (used by `srijon_export_lc`).
- **Upgrade:** `migrations/20.0.1.1.0` links existing landed cost lines to their source.
- **Files:** `models/*`, `views/lc_application_views.xml`, `views/lc_customs_clearance_views.xml`, `migrations/20.0.1.1.0/post-migrate.py`, `tests/common.py`, `tests/test_import_lc_flow.py`.

### `Pending` — 2026-12-23
**Title:** `feat(doc_extract): read buyer, documents, conditions and MT701 continuation from an LC`
- **Why:** The LC No. lost its suffix (`...636-F`), the beneficiary was read as `:`, and conditions sent in MT701 were ignored.
- **What Changed:**
  - LC No. keeps a bank suffix; beneficiary and applicant are read from bank print-outs; BDT is recognised.
  - F45A / F46A / F47A continue over MT701 messages and stop at the end of the message block.
  - New values: applicant, drafts, ports, incoterm, goods, required documents, conditions, charges, presentation days.
  - `split_required_documents()` splits F46A into documents with originals and copies (used by `srijon_export_lc`).
- **Files:** `doc_extract/swift.py`, `doc_extract/config.py`, `doc_extract/__init__.py`.

### `Pending` — 2026-12-23
**Title:** `feat(lc_flow): read size-wise garments packing lists`
- **Why:** Export packing lists (one row per carton, one column per size) were typed again by hand.
- **What Changed:** Added `extract_packing_list()` to `doc_extract` for PDF, XLSX, XLS and CSV. Every row is checked against its own Total and the grand total; differences are reported, never corrected silently. Used by `srijon_export_lc`.
- **Files:** `doc_extract/packing.py`, `doc_extract/__init__.py`.

### `Pending` — 2026-12-23
**Title:** `fix(lc_flow): column widths of all lists with the "#" column`
- **Why:** Odoo matches column widths by position and did not know the "#" header, so every width went to the next column.
- **What Changed:** The column width hook is called with the "#" column included.
- **Files:** `static/src/list/list_serial_number.js`.

### `Pending` — 2026-12-24
**Title:** `fix(security): enforce manager decisions on the server`
- **Why:** Manager buttons were only hidden. An LC User could open, close or amend an LC, or post and settle money, by calling the method or writing `state` through the API.
- **What Changed:**
  - `lc.state.guard.mixin`: `_check_user_group()` for decisions; `_workflow_fields` change only through `_set_state()` / `_write_workflow()`; `_locked_terms` (e.g. the LC amount) are fixed once the document left draft.
  - The mark of a workflow write is a Python object in the context, which a client cannot send.
  - Managers may still write these fields directly, e.g. to import running LCs.
  - `lc.document` has no manager decision and is not restricted.
- **Files:** `models/*`, `tests/test_access_rights.py`, `tests/test_import_lc_flow.py`, `i18n/*`.

### `Pending` — 2026-12-24
**Title:** `feat(lc_flow): posting belongs to Accounts, and LC forms open without stock manager rights`
- **Why (Problem):** The new Factory Roles (`srijon_factory_roles`) separate the person who approves an LC from the person who posts its entries, but only LC Managers could post. Testing each role also showed that an LC User without Inventory Administrator rights could not open any LC form: the progress bar searched `stock.landed.cost` with the rights of the user.
- **What Changed:**
  - Margin & charges, margin release, settlement and duty posting now need `account.group_account_invoice` instead of `group_lc_manager` (button and server check). An LC Manager who also posts needs the Invoicing right.
  - Cancelling an LC now needs `group_lc_manager` (button and server check).
  - Progress flags, landed cost counters and clearing totals are computed with `sudo`; they show no record a user may not open.
  - Accounts & Balances list: the New button follows the user's rights.
- **Files:** `models/lc_application.py`, `models/lc_customs_clearance.py`, `models/lc_settlement_wizard.py`, `models/lc_shipment.py`, `views/lc_application_views.xml`, `views/lc_customs_clearance_views.xml`, `views/account_move_views.xml`, `tests/test_access_rights.py`.

### `Pending` — 2026-12-24
**Title:** `fix(security): opened LC terms change only through an amendment`
- **Why:** Only the LC amount was fixed after opening. An LC User could still move the expiry or shipment date, tolerance or issue date of an opened LC without an amendment.
- **What Changed:** `_locked_terms` of `lc.application` now holds beneficiary, currency, amount, tolerance, issue date, latest shipment date and expiry date. The form shows them read-only once the LC is opened. LC Managers can still write them through the API, e.g. to import running LCs.
- **Files:** `models/lc_application.py`, `views/lc_application_views.xml`, `tests/test_access_rights.py`.
