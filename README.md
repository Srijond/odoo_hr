# NexHR

> **Smart HR & Payroll for Modern Factories** — Built on **Odoo 20.0 Community** with native Odoo Accounting, OWL 3 Dashboard, and reusable UI theme.

Designed with a **3-layer modular architecture** so the generic HR/Payroll engine can be reused across any industry, with Bangladesh localization and RMG/Garments rules cleanly separated.

---

## Architecture (12 Modules)

### 1. Generic Base Layer
| Module | Description |
| :--- | :--- |
| `srijon_hr_base` | Employee code sequences (`W-`/`S-`), pay grades, MFS providers, payment methods, `hr.version` extensions (`inherited=True`) |
| `srijon_hr_shift` | Shifts (including overnight night shifts), grace/late/OT rounding rules, roster & bulk roster assignment |
| `srijon_hr_attendance_device` | Punch devices (`ZKTeco` / `Anviz` / `Generic`), raw punch log with duplicate protection, CSV/paste import |
| `srijon_hr_attendance_day` | Daily Job Card, attendance policy, adjustment approvals, monthly lock/unlock with audit log, **Bulk Manual Attendance** |
| `srijon_hr_payroll` | Payroll engine: structures, rules, inputs (`ARREAR`/`ADVANCE`), payslip runs, rollback audit log, bonus runs, payment sheets, native Odoo `account.move` posting & `_reverse_moves()` |

### 2. Bangladesh Localization Layer
| Module | Description |
| :--- | :--- |
| `srijon_l10n_bd_hr` | Bangla name, NID/birth details, religion, blood group, `bKash`/`Nagad`/`Rocket`, BD leave types (`CL`/`SL`/`EL`/`ML`/`LWP`) |
| `srijon_l10n_bd_hr_payroll` | Revenue stamp slabs (`> 10,000 → 10 BDT`), Bangla Payslip QWeb PDF |

### 3. Garments / RMG Industry Layer
| Module | Description |
| :--- | :--- |
| `srijon_hr_garments` | `Unit / Floor / Section / Line` hierarchy, Grades 1–7, eligibility flags, Bangla Appointment Letter & ID Card PDF |
| `srijon_hr_garments_payroll` | Garments Worker salary structure (gross breakdown, OT 2×, attendance bonus, night bill), night/tiffin/shift allowance configs, Salary Sheet PDF |

### 4. UI, Dashboard & Settings
| Module | Description |
| :--- | :--- |
| `srijon_ui_theme` | Modern backend theme, collapsible Left Drawer / Top Bar toggle, slide-out chatter drawer, sticky form save button, list serial numbers |
| `srijon_hr_dashboard` | Unified **HR** app menu (LinesPay-style) + modern OWL 3 Executive Dashboard (home page) |
| `srijon_hr_settings` | Centralized `Settings → Srijon HR` (`res.config.settings`) for UI, HR, Attendance & Payroll policies |

---

## Quick Start

```bash
# Install all NexHR modules into a fresh Odoo 20 database
./odoo-bin --addons-path=addons,/path/to/odoo_hr -d nexhr_db \
  -i srijon_hr_base,srijon_l10n_bd_hr,srijon_hr_garments,srijon_hr_shift,srijon_hr_attendance_device,srijon_hr_attendance_day,srijon_hr_payroll,srijon_l10n_bd_hr_payroll,srijon_hr_garments_payroll,srijon_ui_theme,srijon_hr_dashboard,srijon_hr_settings \
  --stop-after-init --without-demo=True

# Run server
./odoo-bin --addons-path=addons,/path/to/odoo_hr -d nexhr_db --http-port=8069
```

---

## Key Highlights
- **100% Native Odoo Accounting:** Payroll confirmation posts `account.move`; post-confirm rollback uses `_reverse_moves()`.
- **Full Auditability:** Attendance unlock logs and payroll rollback audit trail.
- **Zero Core Modifications:** Clean `_inherit` extensions on Odoo 20 Community.
- **License:** LGPL-3
