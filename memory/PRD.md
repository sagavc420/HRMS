# SGI HRMS - Product Requirements Document

## Original Problem Statement
Build a comprehensive HRMS for Sanjay Ghodawat Institute's educational campus. Multi-entity management with entity-specific compliance.

## Tech Stack
- Frontend: React + Shadcn UI + Tailwind CSS + face-api.js (@vladmandic/face-api)
- Backend: FastAPI (Python)
- Database: MongoDB
- PDF: ReportLab | Biometric: pyzk

## What's Been Implemented (Complete)
- Multi-entity RBAC, Employee CRUD, ATS, Payroll, Leaves, Performance, L&D
- ESSL Biometric Integration, Geo-Fence per Institute
- Admin Panel with entity filter, credential management
- User Manuals, Birthday Notifications, Audit Trail
- Force Password Change on First Login
- GPS Fine-Tuning Tool, Mobile Responsive Design, Bottom Nav Bar
- Swipe gesture check-in on mobile
- Performance: DB indexes, connection pooling, thread-pool bcrypt
- Human-friendly error messages
- IST timezone for all attendance operations
- Login page cleaned (no register, no Google, no demo data)

### Face Detection + Geo-Fence Attendance (NEW)
- **Face Registration**: HR captures via webcam (auto-approved) or employee self-registers (pending HR approval)
- **Face Verification**: Client-side face-api.js (TensorFlow.js) — zero API cost, runs in browser
- **Liveness Detection**: Blink detection (EAR algorithm) prevents photo spoofing
- **Combined Check-in Flow**: GPS Only OR Face + GPS mode toggle
  - Step 1: Geo-fence verification (must be on campus)
  - Step 2: Camera opens, face detected with landmarks
  - Step 3: Liveness check (2 blinks required)
  - Step 4: Face embedding compared to stored embedding (cosine similarity + euclidean distance)
  - Step 5: Attendance marked with type `face_geo`
- **Backend**: `/api/face/register`, `/api/face/approve`, `/api/face/status/{id}`, `/api/attendance/face-geo-checkin`
- **Frontend**: FaceCapture component (webcam + overlay + liveness), mode toggle in Attendance, FaceRegistrationPanel in Settings
- **Models**: Hosted at `/models/` (~6.8MB total): tiny_face_detector, face_landmark_68, face_recognition

## Key DB Collections
- `face_registrations`: `{registration_id, employee_id, descriptor[128], status, registered_by}`
- `attendance`: now includes `attendance_type: 'face_geo'`, `face_verified`, `face_distance`, `face_similarity`

## Recent Work (Feb 2026)
- **Forgot Password OTP flow** (Resend email integration) - DONE
- **server.py refactor health-check** - DONE: server.py is now a clean 80-line orchestrator wiring 21 modular routers
- **Dead code cleanup** - Removed unused `ESSLDeviceManagement` React component (~528 lines) from `Attendance.js`

## Where things live (memory docs)- `PRD.md` (this file) — problem statement, tech stack, core requirements, key collections.
- `CHANGELOG.md` — every iteration's implementation log, newest entries appended at the end.
- `ROADMAP.md` — prioritised backlog (P0/P1/P2) of what is still open.
- `COMMERCIAL_COSTING.md` — development / AMC quotation for selling the system.
- `SAAS_PLAN.md` — multi-tenant SaaS plan.
- `test_credentials.md` — logins for testing.

## Core attendance / payroll day model (authoritative, Iter 87-88)
Every calendar date of a month lands in EXACTLY ONE bucket per employee:

    month_days = present + approved paid leave + LWP + declared holidays + weekly offs + absent
    net payable days = month_days − LWP − absent − late-mark deduction

- Weekly offs are configurable per entity (`entity_payroll_policy.weekly_off_days` 0=Mon..6=Sun +
  `saturday_rule` none|all|2_4|1_3) and are PAID. HR can also mark extra weekly offs by hand, or
  cancel a policy off for one month (`month_holidays.holiday_type='working_day'`).
- Declared holidays come from `month_holidays` (HR's Holiday calendar) and are PAID.
- EVERY approved leave is PAID leave (Medical, On-Duty, Academic, Study, Vacation, Comp-Off …)
  unless HR ticked Leave Without Pay, the type name says without-pay, or `paid_days` was set.
  See `helpers/leave_pay.py` — never reintroduce a paid-leave whitelist.
- HR decides unjudgeable days from the day-by-day grid (`day-action` endpoint): full-day present,
  half day (0.5 off the chosen leave balance), LWP, absent, or reset.
- Payroll prorates every earning by `payable_days / month_days`.
- Single source of truth helper: `backend/helpers/calendar_policy.py :: month_calendar()`.

## Employee Master (authoritative, Iter 89)
- Every master field is editable from the **Employees → Master Data (Editable)** grid; salary
  columns are calculated live by `frontend/src/lib/salaryCalc.js`, mirroring
  `backend/helpers/salary_master.py :: compute_master_salary()` — which `routes/payroll.py` also
  imports its slab helpers from. Never duplicate a salary rule anywhere else.
- `gross_salary` on the employee record is always recomputed on save; it is derived, never typed.
- Two locks: `employee_master_locks` (whole table per entity) and `employees.master_locked`
  (per row). Both are enforced by the grid save AND the single-employee PUT.

## Master Data governance (authoritative, Iter 90)
- Campus reference lists live on `master_data_entries` `{entry_id, type, value, entity_id, active,
  display_order}`, scoped PER institute/branch. Types: department, designation, category,
  appointment_type, pay_scale, bank, qualification, blood_group (`helpers/master_data.MASTER_TYPES`).
- The 4 ENFORCED types (department, designation, category, appointment_type) BLOCK employee
  create / bulk-upload / master-grid save when the value isn't in the list — matched
  case-insensitively and normalised to the stored casing. Enforcement is SKIPPED when the list
  for that (type, entity) is empty (not configured yet). Single source of truth:
  `helpers/master_data.enforce_and_normalize()`. Never bypass it on a staff write path.
- Renaming a value cascades to every staff record of that entity; a value still in use can't be
  deleted without `force=true`. `POST /api/master-data/import-existing` bootstraps the lists from
  the distinct values already on staff records. UI: Employees → "Manage Master Data"
  (`components/master/MasterDataManager.js`); the Add-Employee dialog's 4 enforced fields render as
  dropdowns driven by these lists.

## Attendance worked-status rule (authoritative, Iter 90)
- In `monthly_approval._build_snapshot`, a day counts as PRESENT when the record has a real
  check-in OR status in (present, pending_approval, half_day) — only explicit absent/on-leave is
  NOT worked. This fixes staff who punched in & out fine but whose record was still
  `pending_approval` (late/outside-window) showing under Unaccounted/Absent.
- Front-end & API: `toast.error` must never receive a raw FastAPI 422 `detail` array — route it
  through `lib/errorMessage.js` (coerces arrays/objects to a string).


## Statutory Salary Reports (authoritative, Iter 91)
- `routes/salary_reports.py` (`/api/salary-reports/*`) generates the official Excel reports from
  the GENERATED monthly payroll only (`db.payroll`); formatting lives in `helpers/salary_sheets.py`.
  Never recompute salary here — read the stored payroll figures (respects HR's manual edits).
- Reports: salary-statement (A3, 12/page, repeating header, signatory footer), summary (A4),
  pf, pt, net-pay, and workbook (SUMMARY + per Institute×Category detailed sheets + PF/PT/Net Pay).
- Fixed signatory block: Prepared By / Checked By / Chief Accountant / Registrar / Director /
  Trustee (`salary_sheets.SIGNATORIES`). Trust name constant `salary_sheets.TRUST_NAME`.
- Category grouping helper `_category_group`: Contract > Non-Teaching > Teaching. Degree/Diploma is
  implied by which institute entity is selected (no employee-level wing field yet).
- The detailed statement's FIXED (monthly CTC) columns come from `routes/payroll._ctc_components`;
  the EARNED columns come from the stored payroll record — single source of truth, do not duplicate.


## Mid-month leaver inclusion in payroll (authoritative, Iter 95)
- Leaving dates are stored in MIXED formats (ISO, DD-MM-YYYY, DD/MM/YYYY, datetimes). NEVER filter
  leavers with a raw Mongo `{"date_of_leaving": {"$gte": "YYYY-MM-01"}}` — a non-ISO date silently
  fails that string comparison and the leaver vanishes from the payroll run (while still showing in
  the locked Monthly Approval snapshot that was frozen while they were active). This was the Sept-2026
  "Bepari / Utkarsha Patil missing from payroll" production bug.
- Single source of truth: `routes/monthly_approval.fetch_month_employees(entity_ids, month)` — fetches
  the scope, then INCLUDES active staff + any inactive leaver whose `_leaving_date(emp)` (normalised via
  `_norm_iso`) is >= month start. Used by `_build_snapshot`, payroll `generate-bulk`, and `/payroll/coverage`.
- `generate-bulk` additionally UNIONS in every employee_id present in the locked approval snapshot
  (belt-and-suspenders) so anyone HR already approved gets paid even if their live record can't be matched.
- `GET /api/employees` now accepts `status=active|inactive|all` (overrides `is_active`) so HR can view
  exited/deactivated staff. The `?month=` payroll view uses the same normalised leaver logic.
- Frontend: Employees page has a Status filter (`data-testid="status-filter"`: active / inactive / all).
  Deactivate + Permanent Delete (super_admin only) both already confirm before acting.


## RBAC: editable built-in roles + per-role module hiding (authoritative, Iter 97)
- Permission resolution (`auth.get_user_permissions`): super_admin = ALL. Otherwise = custom-role-doc
  perms + (built-in role: admin override perms if set, else config DEFAULT_ROLES) + user custom_permissions
  − user revoked_permissions − `permissions_for_hidden_modules(hidden)`. The last subtraction is how
  per-role module hiding is ENFORCED at the API layer (the module's perms disappear so require_permission 403s).
- `role_overrides` collection (keyed by `role_code`) stores built-in-role edits: `{permissions?, hidden_modules}`.
  Absent/null permissions ⇒ use config defaults. Reset = delete the override. Config DEFAULT_ROLES is never mutated.
- Custom roles carry their own `hidden_modules` on the role doc.
- `config.HIDEABLE_MODULES` (14 entries: key/label/paths/permissions) is the single source of truth; frontend
  mirrors keys in `Layout.js PATH_TO_HIDEABLE_KEY`. super_admin can never be restricted.
- Endpoints: `GET /api/role-modules`, `PUT /api/roles/builtin/{code}`, `POST /api/roles/builtin/{code}/reset`;
  `/api/roles` returns hidden_modules+default_permissions+is_customized for system roles.
- Frontend enforcement: sidebar drops hidden items; a route guard in Layout redirects to /dashboard with a
  toast when a user opens a hidden module's URL. `user.hidden_modules` comes from login + /auth/me.
- UI: Role Management (/roles, super_admin) → every system role (except super_admin) is editable via a dialog
  with a module on/off panel + permission checklist + Reset to Default.


## Partial leave approval = paid + LWP split (authoritative, Iter 98)
- A PARTIAL approval splits a leave into paid days (deducted from the leave balance) + without-pay days
  (LWP → reduce payable days). The record carries `paid_days`, `unpaid_days`, `partial_approval:true`.
- `helpers/leave_pay.paid_quota(lv, total_days)`: returns 0 for a whole-leave LWP/unpaid type; returns the
  explicit `paid_days` when `partial_approval` OR `unpaid_days>0` (clamped to total); else full days. NEVER
  revert this to "always full" — that is the exact bug that dropped the LWP portion from payroll.
- Only top-approver roles are principal/dean/director (`TOP_APPROVER_ROLES`); they CANNOT do partial
  approvals (paid_days forced to full). HR / admin / super_admin perform the partial split.
- `routes/monthly_approval._leave_map` must keep `partial_approval` in its projection; payable_days =
  served − lwp − absent − late_deduction.

## Per-type employee visibility in Leave Policy (authoritative, Iter 98)
- Leave Policy → Leave Allotment tab (`components/PolicyQuotaTable.js`): per type = allotted days +
  "Show to Employees" toggle. Saving sends `{leave_quotas_replace, employee_hidden_types, propagate:true}`.
- Policy stores `employee_hidden_types`. `update_leave_policy` propagate stamps `employee_visible` on every
  staff `leave_balances` row (True unless hidden). `GET /api/me/leave-balance` hides rows where
  `employee_visible==False`; `GET /api/leaves/balance/{emp}` (HR) returns ALL types so HR can still apply them.


## Leave module overhaul (authoritative, Iter 99 — 2026-06)
- **Zero-default balances**: new employees now init EVERY leave type at total=0 / balance=0
  (`routes/employees.py` ~L225 + ~L1510). HR assigns later. Existing employees untouched.
- **Always-available leave types** (`config.ALWAYS_AVAILABLE_LEAVE_TYPES = ['Casual Leave','Medical Leave','On-Duty','Compensatory Off']`):
  injected into BOTH `GET /api/me/leave-balance` and `GET /api/leaves/balance/{id}` even at 0 balance / no row,
  tagged `always_available:true`. They bypass the employee_visible hide so staff can always apply; HR decides
  eligibility/balance impact at approval. `POST /api/leaves` never blocks on insufficient balance (only true overlap).
- **All-Balances-only Leave Policy UI** (`pages/LeavePolicy.js`): removed Policy Templates, Employee Leaves &
  Leave Allotment tabs. Remaining: All Balances (default), Correct Used Days, Comp-Off Register, Change Log.
  All Balances → edit (`bal-edit-{emp_id}`) opens ONE dialog: every leave type with editable days + Shown/Hidden
  Switch per type + "Add custom leave type" + Save All. Persists via `PUT /api/employees/{id}/leave-balances`
  (bulk list of {leave_type,total,employee_visible}; preserves `used`; supports new custom type names).
  `GET /api/leaves/balances/all` now returns `employee_visible` per type.
- **Partial-approval LWP in daily attendance log** (`routes/attendance.py` monthly-report ~L1008): daily log uses
  `routes.monthly_approval._leave_map`, so a 0.5 paid + 0.5 unpaid day shows "X paid leave + Y LWP (without pay)"
  with an LWP status; `summary.lwp` added. Payroll/Monthly-Approval LWP math unchanged (still authoritative via _leave_map).
  Future-dated leave shows 'Upcoming' and only annotates LWP once the date arrives (payroll reads leave_requests directly).
- **Newest-first leave list**: `GET /api/leaves` sorts created_at desc so HOD/HR see latest applications on top.
- **Independent institute (ITI) roll-up exclusion**: `helpers/entity_tree.get_descendant_entity_ids(root, exclude_independent=True)`
  — a descendant flagged `independent_unit=true` (and its subtree) is EXCLUDED from an ancestor's roll-up
  (payroll/attendance/scope) but IS returned when selected directly. Default off = zero change to existing data.
  Toggle in Branches entity edit (`branches-form-independent`, saved via PUT /api/entities/{id}).
  ACTION FOR USER (production): open the ITI institute in Branches → turn on "Separate / independent institute"

## Add Comp-Off from the register (Iter 100 — 2026-06)
- Removing the Employee Leaves tab removed the only UI to credit a comp-off. Restored via an "Add Comp-Off"
  button + dialog INSIDE the Comp-Off Register tab (`components/CompOffRegister.js`, button
  `co-register-add-btn`, dialog `co-register-add-dialog`). Shown only to hr/admin/super_admin
  (`canAdd` prop from LeavePolicy).
- Dialog: searchable staff picker (from `GET /api/employees?entity_id=..&include_descendants=true`),
  comp-off days, worked-on date, reason. Submits `PUT /api/employees/{id}/leave-balance?leave_type=Compensatory Off&add_days=X&comp_off_date=Y`.
- ADDITIVE ONLY: the endpoint inserts a NEW `comp_off_credits` ledger row and re-syncs the balance from the
  ledger — existing credits are never altered/removed (verified: add #2 kept credit #1 byte-identical, balance summed).
- Hardening: `PUT /employees/{id}/leave-balance` now rejects `add_days <= 0` (a negative add would silently
  reduce a balance with no ledger row); comp-off notification now reports the actual credited days.

## Partial leave approval — full fix (Iter 100 — 2026-06)
- Bug: approving a leave as Partial (e.g. 0.5 paid) deducted the FULL leave from balance.
- Causes: (1) the paid/unpaid split + deduction happened only at the FINAL approval step, so an
  intermediate HR split was lost; (2) `process_leave_action` cleared `action.paid_days` for
  TOP_APPROVER_ROLES (principal/dean/director) and the final-authority UI had no Partial option.
- Fix (`routes/leaves.py`): added `leave_true_total()`; the split is now PERSISTED on every approve
  step and CARRIED FORWARD to final approval (priority: explicit action > prior recorded split > full);
  removed the `action.paid_days = None` reset for top approvers. Frontend (`Leaves.js`): the approval
  dialog now shows Full / Partial / LWP to EVERY approver (openApprove + confirmApprove unified).
- Verified: 1-day CL @0.5 → −0.5; carry-forward across levels → −0.5; principal partial @0.5 → −0.5;
  2-day @1.5 → −1.5; full → −1.0.

## Salary Sheet Templates (per-appointment-type custom salary sheets) (Iter 100 — 2026-06)
- Need: the "Gurumauli Services" outsourced-staff salary sheet uses completely different heads than the
  standard SGI sheet (Basic+DA, Washing/Conveyance/Canteen Allowance, Service Charges, Arrears, ESIC @3.25%,
  Bus Charges, Advance). User wants multiple salary-sheet layouts, chosen by appointment type.
- Design (user-approved): match template by APPOINTMENT TYPE; each head's value source chosen per head
  (built-in field / % formula / fixed per-employee / manual); statutory %s auto-calc; ONE standard page
  layout, only columns change; templates ADDED alongside the existing sheet (unmapped staff → standard SGI sheet).
- Backend:
  - `routes/salary_templates.py`: CRUD `/api/salary-templates`, `/meta` (field catalog + formula bases +
    appointment types), `GET /{id}/employees` (mapped staff + saved amounts), `PUT /{id}/employee-values`
    (bulk per-employee amounts; entity+appointment scoped — bogus/out-of-scope ids ignored).
    Manage roles: super_admin, admin, hr, institute_admin, branch_admin, finance, finance_head.
  - `helpers/salary_templates.py`: FIELD_CATALOG (27 fields), FORMULA_BASES, `head_value`/`resolve_row`/
    `template_for_appointment`. Per-employee amounts stored on `employee.salary_head_values[template_id]`.
  - `helpers/salary_sheets.py` `build_templated_statement`: dynamic-column A3 sheet reusing the SGI frame;
    auto-appends GROSS SALARY / TOTAL DEDUCTION / NET PAYABLE.
  - `routes/salary_reports.py`: `detailed_salary_statement` & `full_monthly_workbook` group staff by their
    template (one worksheet per template, named after it) + a 'Standard' sheet for unmapped staff
    (helpers `_active_templates`/`_split_by_template`/`_templated_rows`). Reads generated db.payroll.
- Frontend: `pages/SalaryTemplates.js` — builder (name, appointment-type multiselect, add/reorder/delete heads
  with per-head bucket + source + conditional field/formula/fixed inputs) and a per-employee amounts grid.
  Nav 'Salary Templates' + route (RoleGuard aligned to backend manage roles).
- Verified E2E: field + fixed(per-emp override) + formula(ESIC 3.25%) heads resolve correctly; separate sheet
  per template; computed Gross/Deduction/Net correct; scope guard drops bogus employee ids.
- BACKLOG (optional, flagged by QA): clarify formula base 'gross_earned' vs the sheet's computed GROSS column;
  warn on two templates claiming the same appointment type; templates are currently global (not entity-scoped).

## On-Duty / Medical paid-grant + LWP no-deduct (Iter 101 — 2026-06)
- On-Duty / Medical (and other always-available types) are approved by HR as PAID. On approval the
  balance deduction is now CLAMPED to the available balance (`routes/leaves.py` approval block):
  On-Duty / Medical with a 0 balance deduct nothing, create no balance row, and never go negative —
  yet the day stays fully paid (paid_days = full), so attendance/payroll count it as paid. Medical with
  a real balance still deducts up to what's available. Scoped via `_ALWAYS_AVAILABLE_LOWER`.
- LWP confirmed/behaving correctly: marking a day LWP sets paid_days=0 → NO leave-balance deduction;
  only attendance/payable days are reduced. Verified: LWP on Casual left balance (10,0) untouched.
- Duplicate-apply guard (`POST /leaves`) is working as intended: blocks only overlapping dates whose
  status is NOT rejected/cancelled, so the same day can't be double-applied but re-apply after rejection works.
- Verified via API: On-Duty(0 bal)→paid, no row; Medical(bal5)→deduct1; Medical(bal0)→paid, deduct0; LWP→no deduct.

## Invisible/orphan leave request fix (Iter 102 — 2026-06)
- Symptom: a staff member (e.g. Suhas Patil) got "Duplicate request: On-Duty already exists (pending)"
  on re-apply, yet the pending request appeared in NO approver queue (HOD / HR / super_admin).
- Root cause: the duplicate guard (`POST /leaves`) matches only by employee_id (no scope), but the leave
  LIST queues (`GET /leaves`) scoped by the leave document's denormalised `entity_id`, which drifts when
  staff move between branches/wings — hiding valid pending requests from HOD & HR. Super_admin's pending
  queue also returned [] when the role mapped to no hierarchy level.
- Fix (`routes/leaves.py get_leave_requests`): HOD now scopes by department staff across the institute
  subtree, matched by employee_id ONLY (drops the stale leave entity_id filter); HR now uses `_institute_scope`
  (entity-subtree OR employee-master union, same guard as Principal); super_admin/admin pending queue always
  shows status ∈ {pending, pending_l2, pending_l3}. All role branches set scope_locked.
- Verified via API: an orphan On-Duty with a drifted entity_id is now visible to HR (all-leaves), HOD
  (all-leaves) and super_admin (pending queue + all-leaves) — so it can be rejected/cancelled and re-applied.

## Starter salary templates seeded (Iter 103 — 2026-06)
- Created two ready-made templates from the user's uploaded sheets via a one-time startup seed
  (`helpers/seed_salary_templates.py`, called from server.py startup; guarded by
  `app_migrations.seed_salary_templates_v1` so it runs once per DB and never recreates a deleted one):
  1. **Teaching (Engineering)** — all columns from payroll fields: Present Days, Pay, A.G.P., D.A., H.R.A.,
     C.L.A., H.O.D. Allowance, Special Allowance, Arrears | PF, Profession Tax, ESIC, TDS, Advance,
     Electricity, Local Mart Deduction.
  2. **Gurumauli Services** — Monthly Days, Earned Basic+D.A. (field), H.R.A. (field), Washing/Special/
     Service Charges/Arrears (fixed per-employee) | ESIC @3.25% (formula: 3.25% of Basic+DA),
     Bus Charges/Canteen Allowance/Conveyance Allowance/Advance (fixed per-employee).
- Added `agp` (earned, prorated from CTC) to the salary-template FIELD_CATALOG for the Teaching sheet.
- appointment_types left EMPTY intentionally — HR assigns each template to its real appointment type in
  the builder so payroll routing is never mis-guessed. Templates are inert until assigned.
- Verified: both seeded (idempotent); Gurumauli generation E2E correct (Gross 13163, ESIC 325, Net 10188).
- ACTION FOR USER: deploy so production runs the seed, then open each template → assign its appointment
  type; for Gurumauli, enter each person's Washing/Service/Bus/Canteen/Conveyance amounts in "Per-employee amounts".

## Salary template live preview (Iter 104 — 2026-06)
- Added `POST /api/salary-templates/preview` (`routes/salary_templates.py`) — renders the given heads
  against 3 built-in demo staff and returns {columns, rows} with field/formula/fixed heads resolved.
  Accepts heads directly, so it previews the in-progress (unsaved) builder too.
- Frontend (`pages/SalaryTemplates.js`): "Preview" button on each template card (`preview-template-{id}`)
  and in the builder footer (`preview-builder-btn`) → opens a modal (`template-preview-dialog`) showing the
  sheet layout with EARNINGS/DEDUCTIONS grouping, per-row GROSS/TOTAL DED./NET and a TOTAL row.
- Verified: preview of the seeded Gurumauli template returns 3 rows; ESIC @3.25% computes (2600 on 80000 Basic+DA).

## Salary template preview with REAL selected employee (Iter 105 — 2026-06)
- User ask: while building a salary template, pull a selected real employee's actual salary into each
  column's live value + preview, so HR can confirm the sheet reads their figures correctly before locking.
- Backend (`routes/salary_templates.py`):
  - `GET /api/salary-templates/sample-employees?q=` — up to 50 scoped active staff {employee_id,name,designation}.
  - `GET /api/salary-templates/employee-fv?employee_id=` — returns {name,designation,fv} of real full-month
    field values (via `helpers/salary_templates.field_values()` which reuses payroll `_ctc_components` +
    `helpers/salary_master.compute_master_salary`), used to drive builder Live values client-side.
  - `POST /api/salary-templates/preview` now also accepts `employee_ids:[]` + `template_id`; when ids given it
    returns one row per real employee (source='employees', applies saved per-employee amounts for fixed heads),
    else 3 demo rows (source='demo').
- Frontend (`pages/SalaryTemplates.js`):
  - Builder has a "Check against a real employee" picker (`builder-emp-picker`/`builder-emp-search`/
    `builder-emp-select`); picking a staff makes every column's Live line + the live GROSS/DED/NET summary
    use that employee's real salary. `liveValue(h, builderFv, isReal)`.
  - Preview dialog has its own employee picker (`preview-emp-picker`/`preview-emp-select`); switching renders
    real vs demo; shows "Showing real salary figures" note. Selected employee stays pinned in the dropdown
    even when a search filters them out (`pickerOptions` + `empLabels` cache).
- Verified: backend curl (Basic 20000, DA 9999, HRA 10% of 25000=2500, PF 12% of 29999=3599.88, Washing 500);
  testing_agent frontend 100% (builder Live switched demo 42000→real 20000, summary GROSS 22500; builder &
  card previews render 1 real row vs 3 demo rows). Note: screenshot tool's in-browser /api/auth/me is blocked
  by the preview WAF (401) though curl is 200 — an environment limitation, not a code bug.
  so ITI staff stop appearing under SGI; verify in production (preview has no ITI entity).
## Monthly Status Report — abbreviated tallying summary (Iter 105 — 2026-06)
- Per-employee summary line in Monthly Status Report now uses abbreviations only (no full words):
  P (Present) · HD (Half Day) · L (Leave) · LWP · A (Absent) · WO (Weekly Off) · H (Holiday) · TOT (Total Days) · Dur (Total Duration).
- Added `summary.total_days` in `routes/attendance.py` = P+HD+L+LWP+A+WO+H. Day buckets are mutually
  exclusive (one per calendar day), so TOT always tallies to the number of days in the month.
- Updated the Excel export summary row and frontend `MonthlyStatusReport.js` (+print view) to the new
  abbreviated format; TOT is bold. Legend extended with H/TOT/Dur.
- Verified live: May-2026 report — all 80 staff TOT=31=days-in-month, 0 mismatches; Excel row OK.

## Payable days + record visibility + HR day-corrections (Iter 106 — 2026-06)
- Status Report total changed from gross TOT to **PAY (payable days = month days − LWP − Absent)**;
  `summary.payable_days` added in `routes/attendance.py`; frontend/Excel/legend show PAY. Verified 51/51 staff.
- **Missing records fixed**: `/api/leaves` cap 1000→50000 and added `?month=YYYY-MM` overlap filter;
  `/api/leaves/my-approvals` cap 100→20000; `/api/attendance/decided-approvals` 300→5000.
- **Leave tab** now defaults to the CURRENT month (local clock, not UTC) via `monthFilter`; filter bar has
  a month picker (`leave-month-filter`) + `leave-month-toggle` ("Show all"/"This month"). Refetches on change.
- **HR day-correction (PayableTallyPanel)** completed the matrix — added `leave` (Full-day Paid Leave)
  and `half_leave_lwp` (½ Leave + ½ LWP) in `routes/monthly_approval.py` DAY_ACTIONS + handler + verbs;
  relabeled all 11 options clearly. Full set: Full-day Present / Full-day Leave (paid) / ½ Present+½ Leave /
  ½ Present+½ LWP / ½ Leave+½ LWP / Full-day LWP / Full-day Absent / Holiday / Weekly Off / Working Day / Revert.
- **HIGH race fixed** in `MonthlyAttendanceApproval.js`: request-id guard in refresh() drops stale month
  responses; data+whyRow cleared on month/entity change; tally panel gets `month={data.month||month}`.
  Prevented HR writing day-actions to the wrong month's dates. Re-tested 100% (iteration_101.json).
- Polish: PayableTallyPanel refetches leave balance after a day-action (bal label updates); day-action
  success toast now names the date.

## HR central approval authority + all-stage visibility (Iter 107 — 2026-06)
- HR complaint: couldn't see leaves pending at HOD/Principal, and couldn't approve a leave shown
  pending in the attendance log (it was stuck at the HOD step with no HOD to act).
- User decision: HR/admin/branch_admin are CENTRAL authorities — can SEE and APPROVE a leave at ANY
  stage within their institute. HR approval forwards to an active Principal if one exists, else finalises.
- `GET /api/leaves/my-approvals` (routes/leaves.py): central roles + super_admin now return all pending
  (pending/pending_l2/pending_l3) within institute scope; HOD/others stay strict per level+department.
- `PUT /api/leaves/{id}/action`: added central-authority override — HR/admin/branch_admin can approve
  any-stage leave in scope (`_leave_in_user_scope`); forwarding computed from HR's own level up (active
  Principal → pending_l3, else approved). Toast now "Leave approved (final)" / "forwarded to <stage>".
- Apply-time: new leaves auto-skip an HOD-only step that has no HOD for the applicant's department
  (`_level_has_approver`, dept-scoped) so they don't get stuck; all other levels kept (conservative to
  avoid false-skips when approver users have null entity_id). Verified dept-with-HOD still → pending/L1.
- Frontend (Leaves.js): ROLE_CAN_APPROVE gives hr/admin/branch_admin all three pending statuses; added
  a stage chip (`stage-chip-<leave_id>`) reading "Waiting at HOD/HR/Principal" on Pending My Approval cards.
- Verified: HR sees all 3 stages, approves stuck L1 + L3 (no 403), forwarding finalises when no Principal,
  HOD queue stays strict, apply flow intact. Testing agent iteration_102 = 100% frontend pass.
- Known low/UX: Leaves stat cards (Total/Pending/Approved) follow the current-month filter while
  "My Approvals" counts all-stage pending — can look mismatched for older-month pendings (not fixed).

## Universal, per-institute customizable Salary module (Iter 108 — 2026-06)
User choices (confirmed): template = per Institute + Appointment Type; "Finalize & Lock" locks the
template STRUCTURE and only locked templates drive payroll; staff whose institute has no locked
template fall back to the standard SGI sheet; per-employee salary fields editable in Employee module
(ALREADY existed via EmployeeMasterGrid + masterFields.js — not rebuilt).

Backend:
- helpers/salary_templates.py: source_type adds "none" (Not applicable → value 0, omitted via
  visible_heads()); template_for_employee(templates, emp, entity_chain, require_locked) matches by
  institute (entity + ancestors) + appointment type, most-specific wins, locked-only for payroll.
- routes/salary_templates.py: SalaryTemplateIn adds entity_ids ([]=all) + locked; POST /{id}/lock & /unlock;
  /meta returns entities (scoped) + case-deduped appointment_types; preview excludes "none"; template_employees
  + employee-values match institute+appt scope; DELETE $unset employees.salary_head_values.<template_id>.
- routes/salary_reports.py: generation uses locked templates; routes each employee by institute via
  _entity_chains + _split_by_template(items, templates, chain_map); visible_heads only.
- helpers/seed_salary_templates.py: starter templates seeded locked:true, entity_ids:[]; startup backfills
  locked/entity_ids on legacy templates (starter→locked, others→draft) idempotently.

Frontend (SalaryTemplates.js):
- Institute MultiSelect (template-entities) + optional appointment types; blank = all (MultiSelect emptyLabel).
- Value modes: Fixed / Per-employee / Percentage of… / From payroll field / Not applicable. Client-side DEMO +
  liveValue() give each column a live value (head-live-<i>) and a live GROSS/DED/NET strip (builder-live-summary).
- Draft/Locked badges; Finalize & Lock / Unlock (lock-template-<id>); footer Save as Draft + Finalize & Lock.
- Dialog width fixed to sm:max-w-4xl (was clipping at 512px).

Verified: backend curl (DA 38%→15960, PF 12% of Basic+DA→9600, CLA none excluded, institute scope + lock +
delete); testing agent iteration_103 = 95% (all functional flows pass); fixed flagged dialog width +
"None selected"→"All institutes" + delete-orphan + meta case-dup. Known low: cleanedHeads duplicated;
client DEMO may drift from backend preview profile (matched this run).

## Attendance/leave fixes — manual marks, half-day splits, duty, principal approve (Iter 109 — 2026-06)
Four user asks, all implemented + verified:
1. MANUAL MARKS REFLECT (routes/attendance.py status-report): the per-day loop now honours the
   attendance record's actual `status` (a manual 'absent' shows **A**, not P) and the `half_day` flag.
   Monthly Approval already honoured manual marks (no change needed there).
2. HALF-DAY ON DUTY: On-Duty is applied by staff and approved by HR as PAID with NO balance check or
   deduction (routes/leaves.py — any leave_type containing 'duty' deducts 0 on approval). The other
   half resolves naturally via attendance (worked) / approved leave / HR day-action.
3. STATUS REPORT HALF-DAY SPLIT (routes/attendance.py): per-day present/leave/lwp/absent are now
   FRACTIONAL. A half-day leave shows as **½P½L**; a PARTIAL approval (paid_days<days) splits into
   **½L½LWP** using the leave's paid ratio; day cell code built from the fractions; summary P/L/LWP/A
   fractional; total_days no longer double-counts a half-day bucket; PAY = total − LWP − Absent.
   Verified: ½P½L (P0.5/L0.5, PAY5); partial ½L½LWP (L0.5/LWP0.5, PAY4.5); manual absent → A.
4. PRINCIPAL APPROVE = ONLY APPROVE/REJECT (Leaves.js): isFinalAuthority (principal/dean/director)
   no longer sees Full/Partial/LWP radios — confirmApprove approves with paid=null so HR's split is
   preserved (backend keeps prior_paid/partial). Balance/INSUFFICIENT panel hidden for final authority.
   HR/super_admin still get all 3 options. Verified by testing agent iteration_104 (ITEM 4 + HR regression PASS).

Test account added: principal.test@sginstitute.in / principal123 (entity_a1b1dc51) — see test_credentials.md.
Testing agent iteration_104 flagged the partial-approval gap in item 3 (HIGH) → fixed + self-verified.

## Iteration 110 (Nov 2, 2026) — Status Report accuracy (supersedes item 3 above where noted)
The Monthly Status Report (routes/attendance.py `monthly_status_report`) was refined per user:
- **Approved leave claims its fraction before the worked portion** so a half-day On-Duty/leave with a
  full punch renders **½P½L(type)** instead of hiding the leave (was: punch computed first → leave→0).
- **Check-in with no check-out = ½P** (half-day present); both punches = full P.
- **Work on a weekly-off / holiday is counted present** (WO/HO tally not incremented for that day).
- **Leave is shown by type** via `_leave_abbr()` (CL/ML/DL/CO/… ; DL = On-Duty "Duty Leave").
- **Summary dropped HD & A counts.** `total_days` = calendar days of month; **`payable_days = total_days − LWP`**
  (absent/un-worked leftover is left to HR and shown as `–` Pending, NOT auto-deducted). `TOT` shown beside `PAY`.
- Frontend MonthlyStatusReport.js: `cellColor()` + leave_types map in summary; Excel summary row rebuilt; legend updated.
- Verified end-to-end via status-report API (all 4 scenarios), Excel export, and UI render. No testing_agent run
  (single-endpoint report logic, each scenario asserted directly). User-confirmed rules: leftover = ½P + HR decides later; Payable = Total − LWP.


## Iteration 111 (Nov 2, 2026) — NEW module: Excel-uploaded Salary Templates
User ask: the column-builder template is complex; instead let HR UPLOAD an existing Excel salary
structure (one real employee's values + formulas), auto-create a template, preview with a real
employee's values, lock/finalize, and after payroll is generated download the salary files per
template. "Do not change any current payroll options — add this as new only." User choices:
table layout (header + one sample row); auto-detect mapping from header labels; the Excel formulas
compute the sheet from employee MASTER data; download = one combined workbook (row per employee);
overlap = warn on lock + priority number (higher wins) resolves which template claims a shared staff.

Implementation (fully additive — existing payroll, salary_reports and column-builder templates untouched):
- Dep added: **pycel==1.0b30** (+ networkx, ruamel.yaml) — evaluates the uploaded workbook's real
  Excel formulas (=, +−×÷, SUM, ROUND, IF, cell refs). pip freeze updated.
- `helpers/excel_salary.py`: `parse_workbook()` finds header row + sample row and classifies each
  column as **field** (header matches a synonym → employee/payroll data), **formula** (sample cell is
  `=...`), or **constant**. `TEXT_FIELDS` (name/code/designation/dept/category/appointment) + numeric
  FIELD_CATALOG are the mappable fields. `TemplateEngine` compiles the uploaded xlsx once (pycel),
  pre-evaluates the sample row, then per employee `set_value`s the field cells and re-evaluates every
  cell — reused across all rows (set_value invalidation verified across multiple employees).
- `routes/salary_excel_templates.py` (collection **salary_excel_templates**, stores file_b64):
  `GET /meta` (fields, appointment_types, categories, departments, entities, payroll_months),
  `POST /upload` (multipart xlsx → parse + create draft), `GET /`/`GET /{id}`/`PUT /{id}`/`DELETE /{id}`,
  `POST /{id}/preview {employee_id}` (one real employee, full-month master via salary_templates._synth_payroll),
  `POST /{id}/lock` (returns overlap warnings; higher priority wins), `POST /{id}/unlock`,
  `POST /{id}/generate {month}` (combined workbook of all matched staff WITH a db.payroll record for that
  month; de-dups so only the highest-priority template claims a shared employee; 400 if no payroll for month).
  Field values on generate come from the month's db.payroll record + payroll._ctc_components (no payroll change).
  Registered in server.py.
- Frontend `pages/ExcelSalaryTemplates.js` + route `/excel-salary-templates` + sidebar "Excel Templates"
  (Layout.js, same manage roles). Upload button → hidden file input; cards with Preview / Edit (disabled when
  locked) / Finalize & Lock (Unlock) / Delete; locked cards show month select + Download. Editor dialog:
  name, priority, description, applies-to MultiSelects (appointment/category/department; selecting All → [] =
  no filter) and per-column kind + field mapping. Preview dialog: employee picker → live recalculated row.
- Verified: backend curl end-to-end (upload auto-detect 4 fields/4 formulas; preview Basic 20000 → HRA 2000 10%,
  Gross 31999, PF 2400, Net 29599; lock overlap warnings; priority de-dup on generate; valid xlsx out).
  testing_agent iteration_106 frontend **100%** of flows. Post-test fixes: dialog widths `sm:max-w-3xl/4xl`
  (base `sm:max-w-lg` was clipping), MultiSelect All→[] = no filter, upload-toast optional chaining, load() r.ok guard.
## Iteration 112 (Nov 2, 2026) — CLA made per-institute (configurable), was hardcoded 800/400
User: CLA was auto Teaching INR800 / Non-Teaching INR400; some institutes have no CLA. Make CLA decided
per institute and flexible (do NOT remove it). Choices: each institute can turn CLA on/off AND edit the
Teaching & Non-Teaching amounts; unconfigured institutes default to ON at 800/400; applies to payroll
generated from now on (already-generated months keep their numbers unless regenerated).

Implementation:
- CLA rule centralised in helpers/salary_master.py: new DEFAULT_CLA + cla_amount(emp, cfg). compute_master_salary()
  now takes optional cla_cfg. Removed the two hardcoded 800/400 lines.
- routes/payroll.py: _ctc_components(emp, cla_cfg=None) uses cla_amount; _compute_payroll_for_employee resolves
  the institute cfg (get_cla_cfg). New helpers get_cla_cfg(entity_id) + cla_cfg_map(entity_ids). Collection
  **payroll_cla_settings** {entity_id, enabled, teaching, non_teaching}. Endpoints: GET /api/payroll/cla-settings
  (every scoped institute with defaults + configured flag), PUT /api/payroll/cla-settings/{entity_id},
  DELETE /api/payroll/cla-settings/{entity_id} (reset to default). All CTC/workbook/review-sheet call sites pass cfg.
- routes/salary_reports.py: _load_rows attaches each emp["_cla_cfg"]; _statement_row/_templated_rows/summary read it.
- routes/salary_templates.py _synth_payroll(emp, month, cla_cfg) + preview/employee-fv resolve cfg.
- routes/salary_excel_templates.py preview + generate pass cfg. routes/employees.py master grid + gross-on-save pass cfg.
- Frontend: components/ClaSettingsDialog.jsx (toggle + two amount inputs + Save + Reset-to-default per institute),
  mounted in Payroll.js header (admins only, data-testid cla-settings-btn).
- Verified: backend curl (default 800 -> off 0 -> custom 1000 -> reset 800; DELETE reset works); testing_agent
  iteration_107 frontend 100% (edit/persist, toggle off disables inputs, cleanup). Post-test adds: Reset button + Save aria-label.
## Iteration 113 (Nov 2, 2026) — Excel templates now drive payroll view template-wise (separate sheets)
User: after generating payroll, staff covered by an uploaded Excel template were mixed into the NORMAL
staff list with default heads. Want them SEPARATE, shown with the TEMPLATE's columns, on screen + download;
removed from the normal sheet; on-screen values from that month's payroll with a toggle to recalc live; reports
kept template-wise.

Implementation:
- NEW helpers/excel_payroll.py: assign_excel_templates(emps) -> {emp_id: highest-priority LOCKED template that
  claims them}; covered_employee_ids(emps); build_template_rows(template, emps, pay_by_emp, month, mode, cla_map)
  reusing the pycel engine (payroll mode = that month's db.payroll figures; live mode = _synth_payroll master).
- NEW endpoint GET /api/salary-excel-templates/payroll-view?month=&mode=payroll|live -> per-template groups
  {name, columns, rows, totals, count} + untemplated_count + total_payroll. (Literal route placed above /{template_id}.)
- EXCLUSION (removes template staff from the normal sheet, single choke points):
  * routes/salary_reports.py _load_rows(..., exclude_excel_templated=True) drops covered staff from ALL statutory
    reports + consolidated summary.
  * routes/payroll.py get_payroll_review_sheet filters out covered staff from the on-screen review.
- Frontend ExcelSalaryTemplates.js: new tab bar "Manage Templates" | "Payroll Sheets". Payroll Sheets = month
  picker + mode toggle (As generated / Live) + one section per template (its columns, staff rows, TOTAL row) +
  per-section Download. Untemplated-count note.
- Verified: backend curl (payroll-view payroll+live correct incl totals; review-sheet 1->0 with locked matching
  template ->1 after delete); testing_agent iteration_108 frontend **100%** (tab, both modes, totals, download,
  cleanup). Post-test: merged generate() into downloadTemplateMonth() (DRY).
- NOTE: statutory PF/PT/net-pay reports currently EXCLUDE template staff (they live in the template sheet). Explicit
  per-template subtotal SECTIONS inside those fixed-column reports is the remaining P1 follow-up for "reports template-wise".

## Iteration 114 (Nov 2, 2026) — Single template system + HRA fix + CLA removed from employee edit
User: (1) "why both? remove salary template option completely" — drop the old column-builder Salary Templates;
(2) master saved HRA not reflecting (Smita Shendage); (3) remove fixed CLA from edit-employee.

1. SINGLE TEMPLATE SYSTEM:
   - Removed old builder nav + /salary-templates route; renamed the Excel-upload page's nav + heading to just
     "Salary Templates" (now the only one). Old page file kept but unreachable.
   - salary_reports._active_templates() now returns [] → builder templates no longer group the salary statement
     (user chose "stop them completely"). Removed the ensure_default_salary_templates() seeding from server.py.
     The 2 existing builder docs (Gurumauli Services, Teaching Engineering) left in DB but inert.
2. HRA FIX (root cause: when da_percentage>0, HRA was forced to 10% and the ENTERED hra ignored; the HRA input
   was also DISABLED in both forms):
   - helpers/salary_master.py compute_master_salary + routes/payroll.py _ctc_components + frontend lib/salaryCalc.js
     computeMaster: when da%>0, use entered hra if >0 else 10%.
   - Employees.js Add + Edit forms: HRA input ENABLED even when DA% set (placeholder "blank = auto 10%").
3. CLA REMOVED FROM EDIT EMPLOYEE (CLA is per-institute now):
   - Removed cla input from Add form (cla-input) + Edit form (edit-cla), the 'CLA (fixed)' chip in StatutoryPreview,
     the 'C.L.A.' detail row, and the cla_amount column from master grid (masterFields.js).
   - Preview GROSS is now CLA-config-aware: Employees.js fetches /api/payroll/cla-settings into claMap and passes
     the institute's config to computeMaster (Add/Edit forms + EmployeeMasterGrid), so the live estimate matches
     backend payroll (default 800/400 fallback if config unavailable).
- Verified: HRA unit test (3000 entered → 3000; blank → 2500); review-sheet works with no builder grouping;
  testing_agent iteration_109 frontend **100%** (single menu, /salary-templates redirects, HRA enabled & reflects,
  CLA gone from add/edit/detail/preview). Post-test: made preview CLA-config-aware (was hardcoded 800/400).

## Iteration 115 (Jun 2026) — Template-wise payroll: match preview, whole-rupee rounding, assigned-template edit
User: "salary template only to create/preview/lock; payroll generated at Payroll module (one generate),
then view/download template-wise. Gurumauli preview correct EXCEPT round-up fractional; generated payroll
values mismatch; Edit Payroll Attribute opens DEFAULT template not the ASSIGNED one — open assigned template,
make it simple & clear just template-wise."
User choices (ask_human): (1) round to NEAREST whole rupee; (2) [skipped→default] template-covered staff numbers
come FROM THE TEMPLATE'S OWN FORMULAS (so generated == preview); (3) Edit opens the ASSIGNED template's columns.

ROOT CAUSE of mismatch: template preview used _synth_payroll (master-based), but payroll-view mode='payroll' and
the Excel download fed the STORED payroll record (diverged base: basic=pay+agp vs pay, proration, PF/PT slabs) →
different numbers; plus cells were shown to 2 decimals.

FIX (all template-wise, payroll generation itself UNTOUCHED):
1. helpers/excel_salary.py `_round` → whole rupee round-half-up (2500.40→2500, 2500.60→2501). One central change;
   fixes preview AND generated/download rounding identically.
2. helpers/excel_payroll.py: new `compute_template_fv(emp,month,cla_cfg,overrides,md)` = SAME master path as preview
   (_synth_payroll + field_values) + optional per-month HR edits; `_apply_overrides` (numeric inputs only, skips
   DERIVED_KEYS). `build_template_rows` now uses it for BOTH modes (payroll applies edits; live recalcs fresh).
3. routes/salary_excel_templates.py: payroll-view + download load per-month edits from new collection
   `salary_excel_template_overrides` and apply them. NEW endpoints (Payroll module uses these):
   - GET  /api/salary-excel-templates/payroll-edit/{payroll_id} → {covered, template, columns[], ...}; non-covered → {covered:false}
   - POST /api/salary-excel-templates/payroll-edit/{payroll_id} {overrides,dry_run,persist_to_master} → recompute (dry_run)
     or save per-month edit (+ optional write-back to employee master via MASTER_FIELD_MAP). Field columns editable; formula/constant read-only.
4. frontend Payroll.js: Edit button → `openEditPayroll(pay)` calls payroll-edit GET; if covered opens new
   template-wise dialog (edit field inputs, Recalculate=dry_run, Save; "also save to master" checkbox); else the
   default edit dialog unchanged. data-testids: template-edit-dialog, tmpl-edit-input-{field_key}, tmpl-edit-value-{col},
   tmpl-recalc-btn, tmpl-save-btn, tmpl-persist-master.

VERIFIED: backend fixture e2e (seeded locked xlsx template + covered emp + payroll) — preview == generated,
all cells whole-rupee, edit GET covered with editable basic/da/hra, dry_run recomputes w/o persisting, save
persists for 'payroll' mode while 'live' recalcs fresh, Excel download OK. Frontend: payroll page loads, no
console errors; template-covered dialog path proven at backend level (env has no templates to click through).

## Iteration 115b (Jun 2026) — Template sheet now honours attendance (proration bug)
User: "SMITA SHRIDHAR SHENDAGE present 27 days but taken 31" — after 115, templated staff were paid the FULL
month because compute_template_fv used the full-month master (_synth_payroll) and ignored attendance.
FIX: helpers/excel_payroll.py new `_prorate_to_attendance(p_full, payroll, md)` scales earnings
(basic/da/hra/cla/hod/special/gross) + A.G.P. and sets present_days/monthly_days to the GENERATED payroll
record's payable_days / month_days. compute_template_fv now takes payroll=; passed from build_template_rows
(payroll mode only; live mode stays full-month = preview), generate_workbook download, and both payroll-edit
endpoints. Full attendance (31/31) still equals the preview exactly.
VERIFIED (fixture, 27/31 + 31/31 staff): Days col=27, earnings prorated (25333→22064 etc.), final gross rounded
from unrounded parts (whole rupees), 31/31 == preview, edit dialog shows prorated values. NOTE: fix is in preview;
redeploy required for production (Smita's data).

## Iteration 115c (Jun 2026) — Templated staff missing from view/download (visibility bug)
User: "default 25 employee salary sheet displayed but gurumauli 5 employee i couldnt find them; in download
if i select gurumauli appointment type ... say payroll not generated". ROOT CAUSE (reproduced live in preview
with leftover Fixture2 template): template-wise view & download only ever fetched employees that ALREADY had a
payroll record for the month (emps built from pay_by_emp.keys()) and build_template_rows had `if not pr: continue`.
So any template-claimed employee whose payroll wasn't generated for that month (e.g. skipped at generation, or a
wing that wasn't generated) silently vanished, and the download returned "No payroll found / No employees match".
FIX (backend):
 - helpers/excel_payroll.py build_template_rows: removed the `if not pr: continue` gate; every claimed employee is
   now a row. Each row carries `generated: bool`. When a payroll record exists → prorated to attendance (unchanged);
   when absent → full-month master figures.
 - routes/salary_excel_templates.py payroll_view + generate_workbook: now fetch ACTIVE in-scope employees
   (status != inactive) PLUS any payroll employee (leaver) missed by that filter, instead of only payroll-holders.
   Removed the hard "No payroll found for {month}" 400 in generate_workbook; download only errors when NO staff
   match the template at all. untemplated_count = payroll employees not claimed (semantics preserved).
FIX (frontend ExcelSalaryTemplates.js): rows with generated===false (payroll mode) get an amber "Not generated"
badge + amber row tint; per-template amber banner: "Some staff have no generated payroll for {month} yet — showing
full-month figures. Generate payroll ...". data-testids: sheet-ungenerated-badge-{emp}, sheet-ungenerated-note-{tmpl}.
VERIFIED (live curl + screenshot, super_admin, Fixture2 template):
 - payroll-view 2026-05: shows Fix27 (gen, 27 days, prorated 28684), Fix31 (gen, 31, 32933), and a no-payroll emp
   (generated=false, full-month, badged).
 - download 2026-05 → HTTP 200, xlsx has all 3 rows; download for 2026-09 (ZERO payroll that month) → HTTP 200.
 - Desktop + mobile (390px) UI renders badge + banner correctly. NOTE: fix is in preview; redeploy for production.

## Iteration 115d (Jun 2026) — Template-wise salary view INSIDE Payroll + proration-reset root cause
User (choices): wanted template-wise salary visible INSIDE the Payroll module (not only the separate
/excel-salary-templates page). Chosen UX: a template dropdown at the top of Payroll → Records; "Default" =
standard salary sheet for staff NOT on a custom template; each Excel template (e.g. Gurumauli) is its own
separate-format sheet with its own Download. "both template columns are different so want separate sheet".
IMPLEMENTED (frontend /app/frontend/src/pages/Payroll.js, PayrollRecordsTab):
 - New dropdown data-testid 'payroll-template-select' (shown only to managers when ≥1 template claims staff for
   the month). Options: 'Default (standard salary)' + each template 'payroll-template-opt-{id}'.
 - Default → existing stat cards + Review Sheet/Records toggle + standard review sheet (unchanged).
 - Template selected → renders that template's own-column sheet (data-testid 'payroll-template-sheet-{id}') with
   prorated/generated rows, 'Not generated' amber badge for staff without payroll, TOTAL row, amber banner, and a
   Download button ('payroll-template-download-{id}') that POSTs /salary-excel-templates/{id}/generate. Stats cards
   + view toggle are hidden in template mode. Fetches GET /salary-excel-templates/payroll-view?month=&mode=payroll.
 - Fallback: if the selected template no longer covers anyone (month change) it resets to Default.
 - Default-mode stat cards now EXCLUDE template-covered staff (coveredIds from payroll-view) so they match the
   standard Review Sheet. Toolbar row given md:flex-wrap so 'Apply to Master' is not cut off.
BACKEND ROOT-CAUSE FIX (/app/backend/routes/payroll.py _refresh_stale_payrolls): GET /api/payroll auto-refresh
was resetting payable_days to the FULL month whenever a record had no locked monthly snapshot (payable stayed
None → recompute → full month), silently wiping generation-time proration. Now falls back to the record's existing
p['payable_days'] when no snapshot. This is the record-level cause of "present 27 but taken 31". Snapshot, when
present, is still authoritative.
VERIFIED (testing_agent iter_110 PASS on all UI flows + self-test): dropdown, Default vs Template modes, badge,
TOTAL, download HTTP 200, switch-back. After fix: EMP_FIX27 KEEPS payable_days=27 after a GET /api/payroll refresh
(was 31); payroll-view shows 27 days / basic 22064 / gross 28684; toolbar no longer clipped; stats exclude covered.
NOTE: all fixes are in preview; REDEPLOY/PUBLISH required for production (Smita / Gurumauli live data).

## Iteration 115e (Jun 2026) — Each template option is a FULL separate payroll flow + correct data
User (frustrated): the Payroll template dropdown must make Default and each custom template (Gurumauli) their
OWN separate flow with the SAME capabilities (Single + Bulk generate + sheet + Download) but SEPARATE staff
lists; Default's Bulk was listing Gurumauli staff too; Gurumauli had Single but no Bulk; Gurumauli sheet showed
WRONG data / wrong present days. "same as default template flow gurumauli template flow build and give exact
same report as default template."
FIXES (frontend /app/frontend/src/pages/Payroll.js PayrollRecordsTab):
 - Added coveredIds + templateEmpIds + scopedEmployees memos. scopedEmployees = (Default) staff on NO template,
   (template) only that template's staff. Single-generate dropdown and Bulk dialog (via filterByCategory, now
   based on scopedEmployees) are scoped per selected option. Bulk honors these via employee_ids body.
   => Default Bulk/Single list 54 non-template staff (Gurumauli excluded); Gurumauli Bulk/Single list ONLY the
      3 Gurumauli staff. Bulk dialog text names the selected option.
 - Both Single AND Bulk now available in template mode (buttons never gated by template).
 - Default-only (gated selectedTemplate==='default'): Salary Statement, Monthly Reports, Bank Export, Delete All,
   stat cards, Review/Records toggle. (Delete All hidden in template mode — it clears the whole entity/month, so
   it must not be reachable while viewing a single template.) Template mode uses the sheet's own Download button.
FIX (backend /app/backend/helpers/excel_payroll.py compute_template_fv): template sheet now reads the ACTUAL
generated payroll record (actual basic/da/hra, present & payable days, deductions, net) instead of re-synthesizing
full-month master values and linearly prorating. _prorate_to_attendance deprecated (no-op). => Gurumauli sheet
matches the real payroll exactly and shows correct present days (EMP_FIX27 Days=27, Basic 22,064). Full-month
master synth is used ONLY as a fallback for staff with no payroll yet (flagged generated=false).
VERIFIED (testing_agent iter_111 ALL PASS + screenshots): Default bulk/single exclude Gurumauli (54, no Fix*);
Gurumauli bulk/single list exactly [Fix 27,Fix 31,Fix NoPay]; sheet Days 27/31/31 with actual figures + TOTAL +
Not-generated badge; Download HTTP 200; report buttons + Delete All hidden in template mode, shown in Default;
switching back restores Default. NOTE: all changes in preview — REDEPLOY/PUBLISH required for production.

## Iteration 115f (Jun 2026) — Template mode now has FULL option parity with Default
User (frustrated, attached both toolbars): "make same flow as default template ... implement same as default
template work for gurumauli template as well." Template mode was missing stat cards, the Review/Records toggle,
Salary Statement, Monthly Reports and Delete All vs Default.
FIX (/app/frontend/src/pages/Payroll.js PayrollRecordsTab): introduced groupRecords = payroll records scoped to
the selected option (Default = non-template staff; a template = only that template's staff). Now shown in BOTH
modes, scoped to groupRecords: the 4 stat cards (Records/Gross/Deductions/Net), the Review Sheet/Records toggle,
the Records table (lists only the group's staff), Salary Statement, Monthly Reports, Delete All, Who's Missing,
Apply to Master. In template mode: Review Sheet = the template-format sheet (own columns); Records = raw records
table for that template's staff; Salary Statement downloads the template .xlsx (works even before generation since
the sheet shows full-month fallback); Delete All is per-record scoped to the group (handleBulkDelete loops over
groupRecords, so Default delete no longer wipes template staff and vice-versa). Bank Export stays Default-only.
Backend compute_template_fv (iter 115e) already makes the sheet read the ACTUAL payroll record (correct days).
VERIFIED (testing_agent iter_112 ALL PASS, retest_needed=false): template mode shows all 13 toolbar/stat testids
(parity with Default); stats scoped (Records=2 for Fixture2); Review=template sheet (Fix27 Days=27 Basic=22,064,
NoPay 'Not generated' badge, TOTAL), Records=only Fix27/Fix31; Salary Statement downloads Fixture2_2026-05.xlsx
(HTTP 200), Monthly Reports opens dialog; Delete All confirm scoped to 'Fixture2' (2 records). Default mode: all
options present, template sheet gone, stats/records/bulk/single exclude Fix* staff; Salary Statement opens the
standard dialog. NOTE (by design, not a bug): a template's own 'Gross' formula column can differ from the system
gross_salary shown in the stat cards (e.g. a template Gross = Basic+DA+HRA excludes CLA). All changes in preview —
REDEPLOY/PUBLISH required for production.

---
## STATUS 2026-06 (Iter 113) — Excel Salary Template ↔ Payroll parity: COMPLETE & VERIFIED
Custom locked Excel templates now mirror the Default Payroll workflow but scoped to their own staff and using their own template format. Verified: template Records/stats use template mapped figures with ACTUAL attendance; Edit Payroll Attribute makes every column editable (manual value wins) and reflects for that month; template formulas are editable with a live employee example (workbook-aware); Monthly Reports / Salary Statement / Delete All scoped to the selected template; bank file & reports totals MATCH the template sheet.
Deferred (P2, non-blocking): write template month-edits back to the raw payroll record so individual payslip / Salary History / Form-16 also show template figures. Details in CHANGELOG.md.

---
## STATUS 2026-06 (Iter 114) — Name-based salary-template formulas: COMPLETE & VERIFIED
Template formulas are now authored by COLUMN NAME ([Basic]+[DA]+[HRA]) with a builder (chips + function buttons) and a live example employee; a safe built-in engine (SUM/IF/MIN/MAX/ROUND/%, round-half-up) calculates values (replacing the embedded-Excel/pycel path, fixing static/wrong numbers); the uploaded Excel is used only for the download's format/styling; old cell-letter formulas auto-migrated to names; bad formulas are rejected on save. 15/15 backend + 100% frontend tests passed. See CHANGELOG.md for details.

---
### Update 2026-12-01 — Role rights: HR / Finance Head / Finance Manager
- HR, Finance Head and Finance Manager now hold the full payroll permission set (view, generate, approve, view_all, edit, delete, bulk) — same as Super Admin but still **scoped to their own institute & branches** (per-institute isolation retained per user decision).
- Salary-template management remains open to these roles (MANAGE_ROLES) within their scope; the "Apply this template to" dropdowns pull appointment type / category / department from master data within the user's institute subtree.
- Applied at the built-in-role level (config.py DEFAULT_ROLES), so every current and future user of these roles inherits the rights.

---
### SaaS conversion STARTED 2026-12-03 (see /app/memory/SAAS_CONVERSION.md)
- Phase 1 (tenant-aware foundation) + Phase 2 (platform control plane backend) + Platform Console UI DONE & tested on preview. SGI untouched (Tenant #1, own DB). Platform owner: admin@vidyahr.com at /platform.
- NEXT: frontend restructure — public directory at `/`, each tenant workspace under `/{slug}`, tenant branding. This is the visible switch (changes how SGI is reached). Not yet deployed.
