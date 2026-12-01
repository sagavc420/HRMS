# SGI HRMS — Implementation Changelog
Oldest first. Core requirements live in PRD.md; open items live in ROADMAP.md.

### Iteration 121 (Jun 2026) — Maharashtra PT slab auto-applied in every template
User request: apply the attached Maharashtra Professional Tax slab across ALL templates; and (user choice) PT should ALWAYS use the slab, ignoring any fixed PT amount in the master.
The slab (`salary_master.compute_profession_tax_slab`) already existed and matches the sheet exactly (Male ≤7500→0 / 7501–10000→175 / >10000→200 / Feb→300; Female ≤25000→0 / >25000→200 / Feb→300). It was only auto-used in payroll generation (when master PT=0), not forced in templates.
Change: `stat_rules_for(emp, gross, month)` now computes the PT slab (from gender + gross + month) and returns it as `pt.slab`. `compute_template_row` now resolves any PT-role/PT-detected column as: not applicable → 0; **applicable → the slab (ignores the column's value AND any fixed master amount)**. PF/ESIC behaviour unchanged (not applicable→0; fixed→fixed; 0→formula). All 6 call sites (Records view, template-edit GET/POST, preview, preview-draft, download) now pass `fv["gross_earned"]` + month. So every template's PT column auto-fills from the statutory slab — no per-template formula needed. Handicapped/senior stay exempt (0); gender defaults to male if unset.
Verified: all slab brackets + February + "ignore fixed amount" + not-applicable + senior-exempt; slab overrides a deliberately-wrong field value. Tests: 15 passed. Needs redeploy. Note to user: set each employee's gender in master for the correct male/female slab.


Prod RCA (deployer): in template "SGJC Non Teaching", UMESH GHODKE's override doc held BOTH a field override `{other_deductions:5000}` AND a stale `cell_overrides={T:1090}` pin on the TOTAL DEDUCTION (a formula column) from an earlier manual edit. `build_template_rows` computes all formulas first — so NET PAYABLE (= Earnings − Total) used the correctly-computed Total incl. 5,000 (Net right) — then `apply_cell_overrides` overwrote the *displayed* Total with the stale 1090 (Total wrong, contradicting Net). Config itself was correct (OTHER DEDUCTION=field other_deductions, TOTAL DEDUCTION formula references it).
Fix: `apply_cell_overrides(row, cell_ov, columns, field_ov_keys)` now ignores a pinned value on any FORMULA column that transitively references a field column whose field_key is currently overridden by an input edit (new helper `excel_salary.stale_pinned_cols` using `formula_engine.extract_refs`). The formula wins, so derived columns stay consistent with their inputs (Total matches Net). Applied at all 4 override sites: Records view (`build_template_rows`), template-edit GET + POST, and the download (`generate_workbook`). **Self-healing** — no data cleanup needed; stale pins are simply ignored on next display/download. Legitimate pins on columns NOT fed by an active input override are still honored.
Updated 2 iter114 fixture assertions that had locked in the old buggy "stale pin wins" result (EMP_FIX27 Gross now recomputes 29619 == Net, was pinned 30000). Tests: 15 passed. Needs redeploy.


User: dynamic deductions (electricity, other) entered via edit-payroll/template-edit don't reflect in payroll value or the Excel download.
Findings (from the user's real SGJC_Teaching_2026-10.xlsx): **electricity already works** — col Q shows 1780 and is included in TOTAL DEDUCTION (3180) and NET (25520). The real gap was **`other_deductions` was not a supported template field at all**: missing from `FIELD_CATALOG` (so not selectable in the editor), from `field_values` (so no column could read it), and from `SYNONYMS` (so an "OTHER DEDUCTION" header auto-classified as a fixed constant). Worse, `_apply_overrides` skips any key not present in `field_values`, so an edited Other-Deduction override was silently dropped.
Fixes:
- `helpers/salary_templates.py`: added `other_deductions` to `FIELD_CATALOG` (label "Other Deduction") and to `field_values` (reads `p["other_deductions"]`).
- `helpers/excel_salary.py` SYNONYMS: added other-deduction variants (otherdeduction(s), other, misc, miscellaneous, recovery) and broadened electricity (electric charges, light bill, electric bill) + local mart (lmart).
- `routes/salary_excel_templates.py` MASTER_FIELD_MAP: `other_deductions → other_deduction` so template-edit persist-to-master works.
Now Other Deduction is selectable in the editor, auto-detected on upload, flows through edit→recalculate→save→download, and feeds Total Deduction/Net. Verified: field picker lists it; header detection works; `_apply_overrides` applies it (900/250); a template with Electricity+Other Deduction+Total computes 900+250=1150.
**User action for existing templates:** the SGJC Teaching template has NO Other-Deduction column — to use it, add/map a column to the "Other Deduction" field. Any existing Other-Deduction column that was saved as a fixed value must be re-mapped to the field in the editor. Needs redeploy. Tests: 15 passed.


Based on the user's real downloaded SGJC_Teaching_2026-10.xlsx (17 employees) and report feedback:
1. **Download had duplicate/garbage rows (ROOT CAUSE + FIX).** The uploaded template ships with a MULTI-ROW sample block (SGJC Teaching = 19 sample rows), but `_render_formatted_workbook` only treated `pattern_row` as the single sample — it wrote N employees from row 6 and left the other sample rows (stale names + row formulas) sitting below as rows 23–40. Rewrote the renderer to detect the FULL sample block (contiguous rows from pattern_row that have a serial/name and are not a vertical-SUM/"total" row) and resize it to exactly N: `delete_rows` the surplus when N<samples, `insert_rows` when N>samples. Totals row (first row after the block) is detected and rewritten with real column sums (whole rupees; day columns keep 1 decimal). Title/header merges preserved, per-row sample merges replicated, footer/total merges shifted by the resize delta. Verified on a synthetic 22-col / 19-sample template with N=17 (delete 2), N=25 (insert 6), N=19 (no change): no leftover rows, correct totals, merges intact, day fractions (30.5) preserved.
2. **Statutory reports were MISSING staff (FIX).** `routes/salary_reports.py::_load_rows` defaulted `exclude_excel_templated=True`, dropping any employee claimed by a locked Excel template from the salary statement / PF / PT / ESIC / net-pay / summary. Now that ALL staff are template-driven, that emptied the reports. Per user ("reports are separate statutory formats covering everyone"), flipped the default to **False** so every employee with generated payroll appears. Verified: 2026-05 report went from 1 → 3 staff; salary statement renders all 3 + TOTAL with correct layout. The "format wrong" complaint was a side-effect of the near-empty sheets.
User confirmed "remove non-essential" = the duplicate download rows (handled by #1). Reports keep their own statutory rules (NOT the template numbers). Both fixes need redeploy. Tests: 15 passed.


Three user requests + a continuation of the download-formatting work:
1. **Copy/duplicate a template** — new `POST /api/salary-excel-templates/{id}/duplicate` clones columns, formatting, applies-to, entity scope AND the uploaded file into a new **unlocked draft** named "… (Copy)". Frontend: a **Copy** button on each template card (`data-testid=copy-btn-<id>`) that duplicates then opens the editor. Verified via curl (copy is draft, 8 cols, retains file_b64 for download; file_b64 not leaked in JSON).
2. **Don't round payable/present days up** — `compute_template_row` now rounds `present_days`/`monthly_days` field columns to 1 decimal (e.g. 30.5 stays 30.5) instead of whole-rupee half-up (which turned 30.5→31). All other amounts still round to whole rupees. Affects both Records view and download. Verified.
3. **Download subtotal wrong** — root cause: openpyxl `insert_rows` does NOT expand SUM ranges, so a template TOTAL row `=SUM(C2:C2)` stayed single-row. `_render_formatted_workbook` now detects the subtotal row (row below the sample; has a formula or a "total" label), and after inserting data rows writes the **real computed column totals** (whole rupees) into the shifted total row, preserving text labels. Verified (3 employees → correct 45000/7500/52500 totals; day fractions preserved).
Also still in this renderer (from iter115/116, pending deploy): preserves title/header merges, replicates sample-row merges per employee, shifts footer/total merges down.
**OPEN / needs user:** "name came duplicate" in download could NOT be reproduced with standard layouts (title+header+sample+total) — likely the old DEPLOYED renderer mangling merges (fixed in preview, not yet live) or a file-specific layout. Need the user's actual downloaded .xlsx to pinpoint. All fixes require redeploy to reach production. Tests: 15 passed.


User reported HRA = flat 18,700 for all staff in the Records view (prod). Deployer RCA (RCA_711acef1...) found the template "SGJC Teaching" (xltmpl_389e1eaa) has its HRA column (col F, role=hra) set as kind="formula" with a hard-coded literal "13700+5000"=18700 — no employee/field reference — so every row inherits 18,700 (and GROSS=consolidated+HRA, EARNED HRA=[HRA]/31*days copy it). Master + payroll data are CORRECT and varied (ISHWAR hra 18700 / SACHIN 0 / ABHIJEET 4000). Sibling "SGJC GURUMAULI SERVICES" maps HRA correctly as kind=field. **Resolution = user action: in the template editor, re-map HRA col F from the hard-coded formula to kind=field "H.R.A. (earned)" (field_key=hra), save & re-lock. No source change, no redeploy.** Potential guardrail (backlog): warn in editor when a column mapped to a field-role (hra/gross/net/etc.) is a formula containing no [Column] references (a hard-coded literal).

### Iteration 115 (Jun 2026) — Production RCA fixes: untagged PF/PT/ESIC + download merges
Root-caused via production deployer RCA (Gurumauli template `xltmpl_84e1a66e`, month 2026-10).
1. **PF/PT/ESIC master rule now applies even when the column has no explicit `role`.** Gurumauli's PF columns O ("PF 13%") and T ("P.F 12%") are formula columns with `role=null`, so `compute_template_row` was bypassing the master applicability rule and computing PF from Earned Basic even for ABHIJEET BHOSALE (pf_applicable=false). Added `detect_stat_role(header)` in `helpers/excel_salary.py` (recognises PF/P.F/EPF, ESIC/ESI, PT/Prof.Tax incl. slab suffixes like "13%"); `compute_template_row` now uses explicit role OR detected role. Verified: not-applicable→0, applicable+0→formula, applicable+fixed→fixed.
2. **Download merged-cell fix hardened.** `_render_formatted_workbook` already preserved title/header merges and replicated the sample-row merge per employee; added shifting of footer/total merges that sit *below* the pattern row by `n-1` so they move down with inserted rows instead of being dropped/misaligned. All other workbook sheets are preserved (whole workbook saved). Verified on synthetic workbook (title A1:F1, per-row A3:B3/A4:B4/A5:B5, footer shifted A4:F4→A6:F6).
3. **Data-side notes for user (not code bugs):** SACHIN SHRAWASTHI HRA=0 is correct (he is ADHOC not Gurumauli; da_percentage=0 & stored hra=0). Gurumauli col V formula double-counts `[BUS CHARGES]` — user should remove the duplicate in the template editor.
Tests: 15 passed (iter113/iter114). **Fixes require redeploy to reach production.**


### Iteration 59 (Feb 6, 2026) — 3 institute-admin UX fixes
1. **Bulk-upload template + branch_code per row** — Added `branch_code` column to Excel template (Employees sheet) + new "Branches" reference sheet listing all branches in caller's scope. Bulk upload resolves `branch_code` per-row → out-of-scope codes produce a row-level error with clear message. Blank uses caller's default scope.
2. **Add Employee dialog UX** — Restructured from single 2-col grid (squashed nested sections) to a vertical stack with per-section grids. Personal / Employment / Salary / Deductions / Qualifications each get coloured section heading and properly-aligned multi-column inputs.

### Iteration 60 (Feb 7, 2026) — P0 Face Attendance Security + Comprehensive Report
1. **P0 SECURITY FIX — Face impersonation blocked.** `face.py` now does TWO checks:
   - (a) Direct distance: live descriptor must match logged-in user's stored descriptor with euclidean distance < 0.5 (tightened from 0.6).
   - (b) Reverse-match: no OTHER approved face_registration in the DB may match more closely than the user's own. Cross-entity protection by design (stricter than spec).
   - Both failures return HTTP 403 with a clear message and write `face_impersonation_attempt` to the audit log.
2. **Rich check-in / check-out response.** Backend now returns `message`, `minutes_late`, `minutes_early`, `half_day`, `distance` so the UI can show contextual badges (⏰ Late by N min, 🌅 Early by N min, AM/PM Half-day, Awaiting HR approval, Distance from campus). `FaceAttendance.js` toast uses `toast.warning` when the user is LATE so it can't be missed.
3. **NEW — Comprehensive Attendance Report.** `GET /api/attendance/comprehensive-report?start_date=&end_date=&employee_id=&entity_id=&department=` returns enriched per-record metrics (check-in/out, work hours, distance, late/early minutes for in & out, half-day, geofence flag, approval status) + summary aggregates (totals, late mins, early-out mins, total work hours, avg distance). Date validation: bad format → 400, start>end → 400, range > 366 days → 400. Scoping: Employee role: forced to own employee_id. HOD/Principal/HR/Branch/Institute Admin: scoped to current entity sub-tree. Super Admin: unrestricted.
4. **NEW — Attendance > Report tab UI** (`/app/frontend/src/components/ComprehensiveAttendanceReport.js`). Date pickers, employee picker (privileged only), department picker, generate button, CSV export, 10 summary tiles, scrollable records table with colour-coded badges per record.

### Iteration 61 (Feb 8, 2026) — Payroll v2 (SGI Manual-Sheet Match) + HR Monthly Attendance Approval Gateway
1. **NEW — HR Monthly Attendance Approval workflow** (`/app/backend/routes/monthly_approval.py`, `/app/frontend/src/components/MonthlyAttendanceApproval.js`):
   - GET `/api/attendance/monthly-approval/{entity_id}/{month}` — live preview of every employee's working_days / present_days / approved_leave_days / late_marks / payable_days.
   - POST `.../approve` — HR locks the snapshot. Optional `working_days` override (default = Mon–Sat count).
   - POST `.../unlock` — HR releases the lock (blocked if any payroll record already exists).
   - New `monthly_attendance_approvals` collection stores `employees_snapshot` array.
   - **Payroll generation BLOCKED (HTTP 412)** until the month is approved. Both `/payroll/generate` and `/payroll/generate-bulk` check via `_get_locked_attendance`.
2. **Payroll model v2 (matches SGI's manual salary sheet).** `PayrollRecord` extended with: `pay`, `agp`, `gross_basic`, `cla`, `allowance`, `special_allowance`, `arrears`, `bus_charges`, `advance`, `staff_quarters`, `electricity`, `local_mart_deduction`, `attendance_approval_id`.
3. **New unified salary calculator** `_compute_payroll_for_employee(emp, working_days, present_days, approved_leave_days, late_marks, manual_overrides)`. Breakdown vs Consolidated logic split.
4. **Designation-level CLA defaults** + HR can edit payroll values + salary slip PDF rewritten.
5. **Testing**: 13/13 backend pytest pass (`/app/backend/tests/test_iter60_payroll_v2.py`).

### Iteration 62 (Feb 8, 2026) — Monthly Approval v2: Holiday Calendar + Per-Employee Overrides + Filters
1. **NEW — Per-entity Holiday Calendar** (`/api/attendance/holidays` CRUD + `mark-sundays` shortcut). HR ticks dates on a visual month grid → they automatically count as PAID into every employee's `payable_days`. Sundays render blue, public/institute holidays render red. "Mark all Sundays" button bulk-adds Sundays for the chosen month.
2. Default working_days = calendar_days − approved_holiday_count.
3. Late-marks → day deduction is configurable per entity (`/api/attendance/late-mark-policy/{entity_id}`).
4. Per-employee inline overrides on the snapshot.
5. Permission widened to branch_admin / institute_admin / principal.
6. **Testing**: 14/14 pytest pass (`/app/backend/tests/test_iter62_monthly_approval.py`).

### Iteration 63 (Feb 9, 2026) — Bulk UID/Password + Mobile Dialog Fix + Custom Leave Types
1. **Bulk credentials Excel** (`POST /api/employees/bulk-generate-credentials?entity_id=&only_missing=`) — generates random passwords and returns .xlsx with Credentials + Summary sheets.
2. **Mobile bottom-nav fix** — CSS rule `body[data-scroll-locked] [data-testid="mobile-bottom-nav"] { display:none !important; }` hides the mobile nav whenever any Radix dialog opens.
3. **Leave Types CRUD** — added `/api/leaves/types` module (deferred to Iter64 for UI removal; endpoints remain reachable for future use).
4. **Testing**: 12/12 backend pytest pass + frontend 4/4 verified.

### Iteration 64 (Feb 9, 2026) — Removed Redundant Leave-Types Tab + Balance-in-Dropdown
1. **REMOVED** the "Leave Types" tab from /leaves — Leave Policy page already handles it.
2. **Balance-in-dropdown** in Apply Leave — each leave type shows a "N left" chip.
3. **Testing**: 100/100 verified.

### Iteration 65 (Feb 10, 2026) — Status Label Fix + late-policy migration + Bulk Upload Error UI
1. Status filter labels reconciled (`pending_l2='Pending HR'`, `pending_l3='Pending Principal'` across 3 dropdowns).
2. `late_to_day_ratio` moved to dedicated `entity_payroll_policy` collection (with legacy geofence_configs mirror).
3. Bulk Upload error UI redesigned — proper table + Download error report CSV.
4. **Testing**: 9/9 backend + 100% frontend verified (Iter46 report).

### Iteration 66 (Feb 10, 2026) — Unified Department Mapping Module
1. **NEW page `/department-mapping`** — single-screen workflow for HR/Admin to map every employee to a department AND set HODs. Replaces the piecemeal Departments + Employees editing flow.
   - Left card: departments list with per-dept HOD picker + "Add a new department" inline form.
   - Right card: employees table with search, department filter, per-row dept picker (with "+ Create new…" option).
   - All edits queue locally; single "Save Changes" button submits everything.
2. **NEW endpoint `POST /api/departments/bulk-assign`** — accepts `new_departments`, `employee_assignments`, `hod_assignments` in one payload. Creates dept if missing, updates employee.department (+mirrors to user.department for /leaves HOD scoping), sets department.hod_id, and elevates the chosen employee's user.role to 'hod'. Returns per-item results so the UI can highlight failures.
3. **Bug fix (side effect)** — HODs previously couldn't see their department staff because the user record's `role` and `department` weren't being kept in sync with `departments.hod_id`. The bulk-assign path now sets both when the HOD is assigned → /leaves HOD-scoping works. This resolves the original "SGI HODs don't see their team" complaint.
4. **Navigation** — new sidebar entry "Department Mapping" (Building2 icon) visible to super_admin/admin/hr/institute_admin/branch_admin.
5. **Testing** — 6/6 backend pytest (`test_iter66_department_mapping.py`) + 100% frontend verified end-to-end (bulk create + reassign + HOD promotion + rollback). Iter47 report. No issues found.
2. **late_to_day_ratio moved** into dedicated `entity_payroll_policy` collection (`policy_id` / `late_to_day_ratio` / audit fields). `_get_late_mark_policy` reads new collection first with graceful fallback to `geofence_configs` (legacy) and default 3. PUT mirrors to both so downstream readers stay in sync.
3. **Bulk Upload error UI redesigned**:
   - Backend: Pydantic ValidationErrors formatted as `{field}: {msg}` (max 3 per row), plus friendly hints for common issues (duplicate email, invalid date).
   - Frontend: replaced the small 4-row div with a full `<table>` (data-testid `bulk-upload-errors`) columns Row / Email / Reason, max-h-72 scroll, plus a "Download error report" button (data-testid `bulk-upload-errors-csv-btn`) that emits CSV.
4. **DEFERRED**: Leaves.js 1290-line split → too much shared state, controlled refactor postponed.
5. **Testing**: 9/9 backend pytest + 100% frontend (`test_iter65_late_policy_and_bulk_errors.py`). Iter46 report.
2. **NEW — Balance-in-dropdown** for Apply Leave. Every Leave Type SelectItem now renders a small emerald chip on the right showing remaining balance (e.g. "12 left"). A summary sentence below the selector shows "Balance for {type}: N left" once a type is chosen. Balance data is fetched via `/api/me/leave-balance` (employee) and `/api/leaves/balance/{employee_id}` (HR flow), then stored in a `balanceMap` state keyed by employee → type.
3. Backend endpoints `/api/leaves/types` remain in place (returns built-ins) but no UI consumes them for admin management now.
4. **Testing**: 100/100 (backend + frontend) verified by testing_agent_v3 (Iter64 report). Chips render as "12 left / 12 left / 10 left" against Casual/Earned/Medical leaves for entity_a1b1dc51 employees.
   - `only_missing=true`: generates a 10-char random password & creates a user account for every employee in scope that doesn't already have one. Returns an .xlsx download with two sheets — `Credentials` (Employee ID / Name / Dept / Designation / Email / Password / Action) and `Summary` (created / reset / skipped counts).
   - `only_missing=false`: also resets passwords for everyone already linked. Audit-logged.
   - Response headers `X-Created`, `X-Reset`, `X-Skipped-No-Email`, `X-Errors` for the toast counts.
   - Frontend: new "Generate UID/Password" button on /employees (`data-testid='bulk-gen-credentials-btn'`) with confirm dialog.
2. **NEW — Custom Leave Types** (`/app/backend/routes/leave_types.py`, full CRUD at `/api/leaves/types`):
   - Built-in 11 types are read-only.
   - Super Admin can create `scope='global'` types (campus-wide).
   - HR / Institute / Branch Admin can create `scope='entity'` types tied to their entity sub-tree.
   - Uniqueness enforced per scope; clash with built-in names → 409.
   - Soft-delete (deactivate) by default; hard-delete only when no leave request uses the type.
   - Frontend `LeaveTypeManagement` component as a new "Leave Types" tab in /leaves (HR-only).
   - `LEAVE_TYPES` in `Leaves.js` is now dynamically populated from the API so custom types appear in Apply Leave dropdown immediately.
3. **MOBILE FIX — Apply Leave 'Submit Request' button covered by bottom nav.** Added CSS rules in `index.css`:
   - `body[data-scroll-locked] [data-testid="mobile-bottom-nav"] { display: none !important; }` — Radix sets this attribute on body when a Dialog opens, so the mobile nav disappears the moment any modal opens (verified by testing agent via getComputedStyle).
   - Mobile fallback: `[role="dialog"] form > .sticky.bottom-0 { padding-bottom: calc(1rem + safe-area-inset-bottom); }`.
4. **Testing**: 12/12 backend pytest pass + frontend 4/4 features verified end-to-end by testing_agent_v3 (Iter63 report). No issues found.
2. **Default working_days formula updated**: `working_days = calendar_days − approved_holiday_count` (was Mon–Sat). For Feb 2026 that's 28 − 4 Sundays = 24; HR can override per-month if needed. Unlocked previews always recompute live; locked snapshots preserve the historical working_days.
3. **Late-marks → day deduction is configurable** per entity. `GET/PUT /api/attendance/late-mark-policy/{entity_id}` stores `late_to_day_ratio` (1–10, default 3). Snapshot now reports `late_deduction = late_marks // ratio`.
4. **Per-employee overrides on the Monthly Approval snapshot**. The `/approve` endpoint accepts `{overrides: [{employee_id, present_days?, approved_leave_days?, late_marks?, paid_holidays?, working_days?}]}` in the request body. Overrides are persisted in the locked snapshot so payroll uses HR-edited numbers. The unlocked preview also applies persisted overrides on top of auto-computed values.
5. **New formula** (verified in tests): `payable_days = present + approved_leaves + paid_holidays − (late_marks // ratio)`.
6. **Frontend rewrite** (`MonthlyAttendanceApproval.js`): split into Header / Calendar / Snapshot. Visual calendar with click-to-toggle, "Mark all Sundays" button, late-mark policy editor, inline-edit dialog per row (pencil icon → modal with 5 editable fields), department + salary-type filters, "edited" badge on overridden rows, X button to clear pending overrides before locking.
7. **Permission widened**: branch_admin / institute_admin / principal can now also view & manage Monthly Approval (previously super_admin / admin / hr only).
8. **Bug fix**: Route collision — DELETE `/api/attendance/holidays` was being captured by `/api/attendance/{attendance_id}` (returned 404 "Attendance record not found"). Fixed in `server.py` by registering `monthly_approval_router` BEFORE `attendance_router`. Same pattern as Iter61's designation-cla bug.
9. **Testing**: 14/14 backend pytest pass (`/app/backend/tests/test_iter62_monthly_approval.py`) + frontend testids verified (holiday-calendar, cal-day-{iso}, cal-mark-sundays-btn, ma-edit-{employee_id}, ma-edit-dialog, ma-filter-department, ma-filter-type, ma-late-ratio).
1. **NEW — HR Monthly Attendance Approval workflow** (`/app/backend/routes/monthly_approval.py`, `/app/frontend/src/components/MonthlyAttendanceApproval.js`):
   - GET `/api/attendance/monthly-approval/{entity_id}/{month}` — live preview of every employee's working_days / present_days / approved_leave_days / late_marks / payable_days.
   - POST `.../approve` — HR locks the snapshot. Optional `working_days` override (default = Mon–Sat count).
   - POST `.../unlock` — HR releases the lock (blocked if any payroll record already exists).
   - New `monthly_attendance_approvals` collection stores `employees_snapshot` array.
   - **Payroll generation BLOCKED (HTTP 412)** until the month is approved. Both `/payroll/generate` and `/payroll/generate-bulk` check via `_get_locked_attendance`.
2. **Payroll model v2 (matches SGI's manual salary sheet).** `PayrollRecord` extended with: `pay`, `agp`, `gross_basic`, `cla`, `allowance`, `special_allowance`, `arrears`, `bus_charges`, `advance`, `staff_quarters`, `electricity`, `local_mart_deduction`, `attendance_approval_id`.
3. **New unified salary calculator** `_compute_payroll_for_employee(emp, working_days, present_days, approved_leave_days, late_marks, manual_overrides)`:
   - **Breakdown (permanent)**: pay+agp=gross_basic. All monthly earnings (basic, da, hra, cla, allowance, special_allowance) are stored amounts on the Employee record and PRORATED by `payable_days / working_days`. Arrears are a manual monthly entry. CLA falls back to a designation-level default if employee.cla = 0.
   - **Consolidated**: only `consolidated_salary` exists; prorated by attendance. ONLY profession_tax + manual deductions (advance, local_mart, other) apply — NO PF, NO DA/HRA/CLA/Special.
4. **Designation-level CLA defaults** (`db.designation_cla`): GET/POST/DELETE `/api/payroll/designation-cla` (HR scope). Used when employee.cla = 0.
5. **HR can now edit payroll values** (was Super Admin / Finance only): `canEditPayroll` extended to include `admin` & `hr`. Edit dialog (`Payroll.js`) surfaces all new fields — Pay, AGP, CLA, Special Allowance, Arrears, Bus Charges, Advance, Staff Quarters, Electricity, Local Mart Deduction. `PUT /api/payroll/{id}` auto-recomputes `gross_salary`, `total_deductions`, `net_salary` from any field edit.
6. **Salary slip PDF rewritten** to match the new column layout (Pay, AGP, Gross Basic, CLA, Special Allowance, Bus Charges, Advance, Staff Quarters, Electricity, Local Mart Deduction). Different layouts for breakdown vs consolidated.
7. **New Attendance tab** "Monthly Approval" (HR-only, `data-testid="tab-monthly-approval"`) with month picker, working-days override, Lock & Approve / Unlock buttons, snapshot table, status banner.
8. **Bug fix**: Route ordering — `monthly_approval_router` is now registered BEFORE `payroll_router` in `server.py` so `DELETE /api/payroll/designation-cla` isn't shadowed by the generic `DELETE /api/payroll/{payroll_id}` route. Verified via curl + pytest.
9. **Testing**: Iter60 testing agent — 13/13 backend pytest pass (`/app/backend/tests/test_iter60_payroll_v2.py`). Frontend smoke verified Monthly Approval tab renders.
3. **Mobile Apply Leave Submit button** — DialogContent now `max-h-[85dvh] overflow-y-auto`, action row wrapped in sticky bottom footer. Submit is always visible above the mobile bottom navigation bar.


### Iteration 58 (Feb 6, 2026) — Institute Admin Full Employee Management
- **Request** When SuperAdmin creates an Institute/Branch, the assigned Institute Admin (`branch_admin` role) must be able to perform full employee management — add, update, delete (individual + bulk) — but ONLY for the institute/branch they're scoped to.
- **Fix 1 — Permissions** Added `employees.delete`, `users.add`, `users.edit` to the `branch_admin` system role in `config.py`. Previously branch_admin was missing the delete permission entirely.
- **Fix 2 — Scope enforcement** New helper `_assert_employee_in_scope` in `routes/employees.py` is called from GET-single, PUT, and DELETE. Branch admins can only touch employees whose `entity_id` is in their subtree (BFS via `get_descendant_entity_ids`). Principal/Dean/HOD restricted to own entity (and HOD additionally restricted by department).
- **Fix 3 — Create / bulk-upload guard** `POST /employees` and `POST /employees/bulk-upload` now reject (403) when a branch_admin tries to write to an `entity_id` outside their subtree, even if they pass it explicitly in the payload. The target entity is forced to a scope-valid value.
- **Tests** `test_iter58_institute_admin_employees.py` — 5/5 PASS (list scoped, create in-scope succeeds, create out-of-scope 403, update/delete out-of-scope 403, full in-scope CRUD).
- **Seeded** `inst.admin@sginstitute.in / admin123` (branch_admin, entity_id=entity_a1b1dc51) for regression coverage in `test_credentials.md`.

### Iteration 57 (Feb 6, 2026) — Force-Delete for Branches & Institutes
- **Bug** User reported "unable to delete branch and institute — delete button isn't visible at all" for super_admin. Two issues:
  1. `Branches.js` rendered Edit / Reset / Inherit / Add-Child buttons but no Delete button (UI gap).
  2. Existing `DELETE /api/entities/{id}` blocked the call whenever ANY user was attached — and didn't handle child entities at all.
- **Fix — backend** Upgraded `DELETE /api/entities/{id}` to accept `?force=true`. Default behaviour now reports both child entity count AND user/employee count in the 400 detail. With `force=true` it BFS-collects every descendant, then deletes users + employees + entities in one cascade, and returns counts in the response. Audit log entry includes `force-delete` action with the cascade totals.
- **Fix — frontend** Added Trash2 icon button to the tree-row actions (super_admin only, `data-testid="branch-delete-{id}"`). `handleDelete` does a two-step flow: tries safe-delete first, then on 400 shows the backend's detailed warning in a second confirmation prompt before retrying with `?force=true`. Uses `safeJson` so any non-JSON error response is shown cleanly instead of "body stream already used".
- **Tests** `test_iter57_entity_delete_cascade.py` — 4/4 PASS (safe leaf delete, parent-with-children requires force, force cascades parent+child+grandchild and verifies all gone, non-existent → 404).
- **Smoke test** 3 Delete buttons rendered in Branches page DOM verified via Playwright query.

### Iteration 56 (Feb 6, 2026) — Backup + Academic Year + Payroll Formula + Employee Report
**Four new super-admin / HR modules in one iteration:**

1. **Full Database Backup (Super Admin)** — `/api/backup/collections` lists every collection with doc counts. `/api/backup/download` streams a ZIP of all collections as JSON (plus `_backup_summary.json`). `/api/backup/history` lists past 50 downloads with timestamp, size, total docs, who ran it. UI: AdminPanel → **System** tab → "Download Full Backup" button.

2. **Academic Year Settings (Super Admin)** — new module `routes/system_settings.py`. CRUD on academic years stored in `system_settings.academic_years`. Endpoints: `GET /academic-year`, `GET /academic-year/current` (public to all authenticated users), `POST /academic-year`, `PUT /academic-year/{label}/set-current`, `DELETE /academic-year/{label}`. UI: AdminPanel → System tab + **topbar `AcademicYearBadge`** showing "AY 2025-26" on every page.

3. **Payroll formula — `Payable Days = Present + Approved Leave`** — extended `PayrollRecord` with `approved_leave_days`, `unapproved_absent_days`, `payable_days`, `lop_amount`. Two new helpers in `routes/payroll.py`: `_count_approved_leave_days` (counts paid leave types only — CL/SL/EL/CompOff/Half-Day/Maternity/Paternity/Bereavement; LOP/Unpaid excluded) and `_compute_payable_breakdown` (returns payable+unapproved+lop). Both `/payroll/generate` and `/payroll/generate-bulk` use this. **Bug fix**: `/payroll/generate` now refuses with 409 if a record already exists for (employee_id, month) — prevented duplicates that were shadowing approved payrolls.

4. **HR Verify → Approve → Employee Comprehensive Report** — payroll now requires explicit 2-step release: HR clicks **Verify** (sets `verified=True`), then **Approve** (requires verified, sets `approved=True`). New endpoint `GET /api/payroll/employee/{emp_id}/comprehensive-report?month=YYYY-MM` returns `{employee, payslip, attendance, leave_taken_in_month, leave_balances, ytd}` — 403 if not (verified AND approved), 403 if employee tries to view someone else's. New page `/my-report` with `MyPayrollReport.js` shows it print-friendly (browser Save-as-PDF).

**Regression**: `test_iter56_admin_modules.py` — 5/6 PASS, 1 skipped (payroll already exists). Testing-agent run (iter40): 21/22 PASS, 1 critical bug found (duplicate payroll generation) → **fixed** with 409 enforcement + comprehensive-report picks verified+approved candidate if duplicates exist. 5 legacy duplicates cleaned up in DB.

### Iteration 55 (Feb 6, 2026) — Production auth-resilience + transient-error retry
- **Root cause** Production users (super_admin) reported random auto-logouts + intermittent "data not showing" with a "Server is busy" toast. Diagnosed: `ProtectedRoute.js` treated **any** non-OK response from `/api/auth/me` (including ingress 502/503 and network blips) as "not authenticated", wiping the token and redirecting to `/login`. Recruitment fetches had the same problem (silently blanked the table on transient errors).
- **Fix 1 — `ProtectedRoute.js`** Only log the user out when `/api/auth/me` returns **401 / 403** (genuine auth failure). 5xx, network errors, and other transient failures now keep the cached session intact and let the next request retry. The user no longer gets bounced to /login on a single failed health check.
- **Fix 2 — New `lib/fetchWithRetry.js`** Lightweight wrapper that retries GETs on `429/502/503/504` and network errors (3 attempts total, 350ms → 900ms backoff). Wired into the 5 critical Recruitment fetches: `fetchJobs`, `fetchApplications`, `fetchHodQueue`, `fetchDirectorQueue`, `fetchHireQueue`. The Applications tab no longer shows an empty table on a transient ingress hiccup.
- **JWT lifetime confirmed** `JWT_EXPIRATION_HOURS = 720` (30 days) — so the auto-logout was definitely not token-expiry related.
- **Backend tests** `test_iter55_auth_resilience.py` 4/4 PASS (`/auth/me` returns 200 with valid token, 401 with invalid/missing token, token TTL > 1 hour).
- **Smoke test** Logged in as super_admin → navigated /recruitment → /dashboard repeatedly, no logout, applications render. Lint output for Recruitment.js shows pre-existing errors unrelated to this iteration's changes.
- **Production deploy required** This fix is in preview only; user needs to redeploy to `hrms.sginstitute.in` for it to take effect for production users.


- **Bug** Reported by user: "Recruitment data is not showing and when HOD rejects application the error". Two distinct root causes identified.
- **Bug Fix 1 — HOD couldn't see /api/recruitment/applications (403)**. `rc_list_applications` only allowed `_is_hr_or_admin`. Now also accepts `hod / principal / director` and scopes the query to that HOD's department + pinned `assigned_hod_employee_id` jobs (mirrors `/queue/hod` logic). HODs only see their own department's apps; cross-dept apps stay hidden.
- **Bug Fix 2 — Executive Dashboard recruitment widget always showed `applications_this_month: 0`**. `routes/dashboard_executive.py` queried a non-existent `submitted_at` field; applications actually store `created_at`. Changed 5 references (`submitted_at` → `created_at`) in lines 302, 303, 309, 321, 330. After fix: applications_this_month, trend_6m, time_to_hire_days all populate correctly.
- **Backend tests** `test_iter54_hod_recruitment_visibility.py` — 4/4 PASS (HOD list 200, dept scoping holds, dashboard reflects real apps, HOD reject 200).
- **Testing agent** Iter56 run — 19/20 PASS (1 legacy skip). Permission boundary verified: HOD gets 403 for `approved`/`hired`/`recommended`, 200 for `rejected`/`hod_review`/`shortlisted`. Super Admin regressions intact.
- **Seeded** `hod.cse@sginstitute.in / hod123` (role=hod, dept=CSE) + linked employee `emp_test_hodcse` for permanent regression coverage.

## Bug Fixes (Feb 5, 2026 — Session 2: Face Registration & Attendance Flow)
- **Face registration: prevent duplicate submissions**
  - Backend: `POST /api/face/register` now returns 409 with clear message ("A face registration request is already submitted. Please wait for HR approval.") if a pending request exists for that employee. HR auto-approve path still works and overrides any prior pending requests.
  - Backend: `GET /api/face/status/{employee_id}` now also returns `pending: bool` and `pending_request: {...}` so the UI can reflect waiting state.
  - Frontend `FaceRegistrationPanel`: added pending UI state (blue "Request Submitted — Awaiting HR approval" card with disabled button), `submittingRef` guard against rapid double-clicks, auto-refresh status when 409 hits.
- **Attendance flow: button disabled per-day + clear date+time message**
  - Frontend `FaceGeoCheckIn` now accepts `todayRecord` prop. Check-In button disabled with "Checked in at HH:MM:SS" label after first successful check-in. Check-Out button disabled until check-in done; greys out after check-out.
  - When both done, the whole component is replaced with a green "Attendance complete for today" card.
  - Success toast now includes weekday + date + time: "Attendance marked — Checked in on Tue, 5 May 2026 at 09:15:23".
  - Done step shows full breakdown (date, time, work hours, late mark / awaiting approval badges) plus next-action hint ("Check-in disabled until tomorrow. Use Check Out when leaving.").
  - `submittingRef` guard prevents the face-detection auto-trigger loop from sending duplicate API calls.
## Bug Fixes (Feb 5, 2026 — Session 1: 5 cross-app issues)
- **Permission propagation**: `AuthContext` now polls `/api/auth/me` on mount, on window focus, and every 60s. Backend already returned fresh permissions on each call — only frontend wiring needed.
- **Self-service profile update**: New `PUT /api/users/me` endpoint mirrors name/phone/department to linked employee record. Settings.js was previously MOCKED — now wired with `refreshUser()` for global propagation.
- **Admin employee edits reflect on employee side**: `/api/me/employee-profile` already non-cached; verified by tests.
- **My Attendance scoped to self**: New `GET /api/me/attendance` (no permission required, scoped to email→employee_id). MyAttendance UI switched from `/api/attendance` (which leaked everyone's records to managers/HR) to this endpoint.
- **Payroll delete fix**: Root cause was collection mismatch — `delete_payroll_record` was querying `db.salary_slips` but generate/get/update use `db.payroll`. Fixed; also fixed the same inconsistency in update endpoint. Employee role correctly returns 403. All 13/13 regression tests pass.

### Iteration 33 (Feb 2026) — Payroll edit, Consolidated salary, Bulk leave update, DOB parser
- **Payroll per-attribute edit**: `PUT /api/payroll/{payroll_id}` now restricted to `super_admin`, `finance`, `finance_head` only (HR/admin denied). All components editable (basic/da/hra/ta/pf/esi/professional_tax/tds/late_penalty/other_deductions/other_allowances/status). Gross & net auto-recalculate; PF/ESI/PT recompute from new basic UNLESS body explicitly overrides them.
- **Consolidated salary**: `Employee.salary_type` ∈ {breakdown, consolidated} + `consolidated_salary`. When consolidated, payroll generation/edit sets gross=net=consolidated with zero statutory deductions. Toggle exposed in Add-Employee form, Payroll Edit dialog, and bulk-upload template.
- **HR bulk leave update**: New `PUT /api/leaves/bulk-update` (registered BEFORE `/leaves/{leave_id}` to avoid path collision). Frontend Leaves table now has checkbox column for HR/Super Admin; selecting rows reveals a toolbar with Set Status / Set Leave Type / Apply.
- **DOB ingestion fix**: New `parse_excel_date()` helper supports Indian DD-MM-YYYY, DD/MM/YYYY, ISO, pandas Timestamp, and serials (dayfirst=True). Applied to `bulk-upload`. New `POST /api/employees/bulk-correct-dates` endpoint accepts Excel/CSV with `email`/`employee_id` + `date_of_birth`/`date_of_joining` to retroactively fix existing records. HR-accessible from Bulk Upload dialog. **17/17 backend pytest pass.**

### Iteration 34 (Feb 2026) — Policy-aware leave balance + Half Day & Comp-Off
- **Policy-filtered leave balance**: `/api/me/leave-balance` and `/api/leaves/balance/{id}` now return ONLY leave types that exist in the employee's assigned `leave_policy_id` (minus `disabled_categories`). If no policy is assigned, falls back to a core set (Casual + Earned + Medical) PLUS any type with usage > 0 — eliminates dashboard clutter for HOD/Principal/etc. who don't have a policy.
- **No-policy banner**: Dashboard's "My Leave Balance" card shows amber badge "No policy assigned — showing core types" so HR knows to assign one.
- **Half Day leave type**: New `Half Day` leave_type. `LeaveRequest.days` is now `float`; new fields `half_day:bool` and `half_day_session:Literal["morning","afternoon"]`. Pydantic validator enforces days==0.5, valid session, and same-day start/end. Frontend Apply-Leave dialog hides End Date and shows session selector when Half Day is chosen.
- **Compensatory Off leave type**: Added to `LEAVE_TYPES`, default policy quotas, frontend selectors, and Leave Policy quota grid.
- **Frontend Apply Leave dropdown**: Filters to the picked employee's policy-allowed types (`/leaves/balance/{id}` resolved on selection). Helper text appears when filtered.
- **DB migration**: Seeded `Half Day` and `Compensatory Off` rows (total=0) for all 43 existing employees so policies can simply set quotas. Backend tests: 7/7 PASS.

### Iteration 35 (Feb 2026) — Recruitment Module Phase 1 (QR-based public application)
- **Backend** `/app/backend/routes/recruitment.py` adds full Phase-1 endpoints (new namespace, legacy `/ats/*` preserved):
  - `POST/GET/PUT/DELETE /api/recruitment/jobs` (HR/super_admin only) — creates job posting with 8-char alphanumeric code, returns public apply URL.
  - `GET /api/recruitment/public/jobs/{job_code}` — PUBLIC (no auth) — used by application form to render job header.
  - `GET /api/recruitment/public/jobs/{job_code}/qr` — PUBLIC — returns a PNG QR code (370×370) pointing to the apply URL.
  - `POST /api/recruitment/public/jobs/{job_code}/apply` — PUBLIC — accepts biodata JSON, email+phone format validation, email-based duplicate detection (409).
  - `GET /api/recruitment/applications` (HR) — filter by job_code/category/department/status.
  - `GET /api/recruitment/applications-export` (HR) — multi-sheet Excel: Teaching & Non-Teaching sheets with flattened biodata.
  - `PUT /api/recruitment/applications/{id}/status` — stage transitions persist stage_history.
- **Frontend** `Recruitment.js` rewritten — Jobs grid with status badges + QR/Link dialog (download PNG + copy URL) + Applications table with search/filter/Excel export + Application detail dialog with biodata view + status actions.
- **Frontend** new `PublicApplication.js` at `/apply/:jobCode` — rendered OUTSIDE auth (no login required); auto-switches between Teaching biodata (publications, Ph.D., specialization) and Non-Teaching biodata (total experience, remarks); editable Qualifications + Employment History tables; declaration checkbox.
- **Integrations**: Added `qrcode==8.2` to requirements (no API key).
- Testing: 16/16 backend pytest pass + 1 skipped (env bootstrap). Frontend public-apply flow verified end-to-end via testing agent.

### Iteration 36 (Feb 2026) — Recruitment Phase 2 (HOD → Director → Hire)
- **Backend** `/app/backend/routes/recruitment.py` adds 7 new endpoints:
  - `GET /api/recruitment/queue/hod` — applications waiting for HOD review (auto-scoped to HOD's dept/assigned jobs).
  - `PUT /api/recruitment/applications/{id}/hod-score` — Teaching: 6×0-10 fields auto-summed to /60 (Performa Sheet). Non-Teaching: 4×0-5 fields + Suitable/Not Suitable/Other → /20. Validates ranges.
  - `PUT /api/recruitment/applications/{id}/forward-to-director` — requires prior HOD score; status → `forwarded_to_director`.
  - `GET /api/recruitment/queue/director` (principal / super_admin).
  - `PUT /api/recruitment/applications/{id}/director-review` — recommendation in {recommend, reject} → status `recommended` or `rejected`.
  - `GET /api/recruitment/queue/hr-approval` (HR / super_admin) — recommended candidates awaiting offer.
  - `PUT /api/recruitment/applications/{id}/offer` — HR captures salary, joining_date (validated YYYY-MM-DD), appointment_type, department, designation. Rejects negative numeric values.
  - `PUT /api/recruitment/applications/{id}/hire-approve` (super_admin only) — Atomically creates `Employee` + `User` (with `is_approved=True`, `approval_status="approved"`, `must_change_password=True`) + seeds leave_balances for all LEAVE_TYPES. Returns `temp_password`.
- **Frontend** `Recruitment.js` adds 3 role-aware tabs + 4 inline panels in the detail dialog.

### Iteration 37 (Feb 2026) — Data Integrity & Mapping module
- New `/api/data-integrity/*` endpoints + `/data-integrity` frontend page (HR/super_admin only).
- Surfaces every employee with audit flags (no_user / user_inactive / emp_inactive / not_linked / no_entity / no_role).
- Filters by department / staff type / appointment type / issue type.
- Excel export, single edit, bulk remap, single repair, bulk auto-repair.
- 20/20 backend pytest PASS.

### Iteration 38 (Feb 2026) — Admin-create-user now also creates Employee record + "Promote to Employee" repair
- **Root cause discovered**: HR was creating staff via Admin Panel → Users which only created a `users` doc, NOT an `employees` doc. Result: staff appeared in Admin Panel but were invisible in Employees tab and couldn't access leave/payroll/attendance.
- **`POST /api/admin/create-user` (admin.py)** now accepts `department`, `designation`, `category`, `appointment_type`, `date_of_joining`, `create_employee_record` (default `True`). For faculty roles (employee / hod / principal / hr / finance / finance_head) it **auto-creates a matching Employee record + seeds leave balances + links user_id ↔ employee_id**. Returns `employee_id` and `employee_created` flag.
- **`GET /api/data-integrity/orphan-users`** — lists users without employee records (the hidden "Shivani" scenario).
- **`POST /api/data-integrity/users/{user_id}/promote-to-employee`** — one-click promote: creates Employee record (uses User's department/entity_id, accepts override body), seeds leave balances, links both ways.
- **Frontend `/data-integrity`** shows an orange "Users without Employee records" panel at the top with per-row "Promote to Employee" button — HR can fix all existing orphans in production in one pass.
- Smoke verified end-to-end: creating user "Shivani Sunil Sutar" via the patched endpoint now produces both records; old orphan users are listed and can be promoted.

- **New** `/app/backend/routes/data_integrity.py` exposes 9 HR/super-admin endpoints:
  - `GET /api/data-integrity/employees` returns every employee (NO is_active filter) PLUS an `audit` block with flags: `has_user_account`, `user_is_active`, `user_has_role`, `emp_is_active`, `entity_id_set`, `user_id_linked`, derived `issues:[...]`. Filters: `department`, `category`, `appointment_type`, `issue=any|no_user|user_inactive|emp_inactive|not_linked|no_entity|no_role`.
  - `GET /api/data-integrity/employees-export` — Excel of the same view.
  - `GET /api/data-integrity/lookups` — distinct departments/categories/appointment_types.
  - `PUT /api/data-integrity/employees/{id}/remap` — single edit (department/category/appointment_type/designation/entity_id/is_active). Syncs department+entity_id to linked user record.
  - `PUT /api/data-integrity/bulk-remap` — bulk update for any selected employee_ids.
  - `POST /api/data-integrity/employees/{id}/repair` — one-click repair: activates employee, creates-or-relinks user account (strong `secrets.token_urlsafe(9)` temp password returned when created), sets role/approval. Idempotent.
  - `POST /api/data-integrity/bulk-repair` — repair all issues (or just selected ids).
- **New** `/app/frontend/src/pages/DataIntegrity.js` page at `/data-integrity` (HR/admin/super_admin via RoleGuard). Summary cards (Total / Healthy / With Issues), 5 filter controls, multi-select table with issue badges, Edit dialog, Repair button per row, Bulk Remap + Bulk Repair toolbar, Excel export. Added to Layout menu (ShieldAlert icon).
- Testing: 20/20 backend pytest PASS, frontend visual+interaction smoke PASS. Production user can now self-identify and self-fix broken employee records (the original complaint).

- **Backend** `/app/backend/routes/recruitment.py` adds 7 new endpoints:
  - `GET /api/recruitment/queue/hod` — applications waiting for HOD review (auto-scoped to HOD's dept/assigned jobs).
  - `PUT /api/recruitment/applications/{id}/hod-score` — Teaching: 6×0-10 fields auto-summed to /60 (Performa Sheet). Non-Teaching: 4×0-5 fields + Suitable/Not Suitable/Other → /20. Validates ranges.
  - `PUT /api/recruitment/applications/{id}/forward-to-director` — requires prior HOD score; status → `forwarded_to_director`.
  - `GET /api/recruitment/queue/director` (principal / super_admin).
  - `PUT /api/recruitment/applications/{id}/director-review` — recommendation in {recommend, reject} → status `recommended` or `rejected`.
  - `GET /api/recruitment/queue/hr-approval` (HR / super_admin) — recommended candidates awaiting offer.
  - `PUT /api/recruitment/applications/{id}/offer` — HR captures gross/basic OR consolidated salary, joining_date (validated YYYY-MM-DD), appointment_type, department, designation. Rejects negative numeric values.
  - `PUT /api/recruitment/applications/{id}/hire-approve` (super_admin only) — Atomically creates `Employee` + `User` (with `is_approved=True`, `approval_status="approved"`, `must_change_password=True`) + seeds leave_balances for all LEAVE_TYPES. Returns `temp_password` that the candidate can immediately use to log in. Returns 409 if already hired or if employee email already exists.
- **Frontend** `Recruitment.js` adds 3 role-aware tabs (HOD Queue, Director Queue, Hire Approval) + 4 panels inside the application detail dialog: `HodScoringPanel`, `DirectorReviewPanel`, `OfferPanel`, `HirePanel`. Panels appear conditionally based on `app.status` and the user's role.
- Testing: 16/17 backend pytest pass on first run → 1 critical bug found (auto-user missing `is_approved` → candidate could not log in with temp_password) → FIXED + verified end-to-end (created candidate logs in successfully).

- **Backend** `/app/backend/routes/recruitment.py` adds full Phase-1 endpoints (new namespace, legacy `/ats/*` preserved):
  - `POST/GET/PUT/DELETE /api/recruitment/jobs` (HR/super_admin only) — creates job posting with 8-char alphanumeric code, returns public apply URL.
  - `GET /api/recruitment/public/jobs/{job_code}` — PUBLIC (no auth) — used by application form to render job header.
  - `GET /api/recruitment/public/jobs/{job_code}/qr` — PUBLIC — returns a PNG QR code (370×370) pointing to the apply URL.
  - `POST /api/recruitment/public/jobs/{job_code}/apply` — PUBLIC — accepts biodata JSON, email+phone format validation, email-based duplicate detection (409).
  - `GET /api/recruitment/applications` (HR) — filter by job_code/category/department/status.
  - `GET /api/recruitment/applications-export` (HR) — multi-sheet Excel: Teaching & Non-Teaching sheets with flattened biodata.
  - `PUT /api/recruitment/applications/{id}/status` — stage transitions persist stage_history.
- **Frontend** `Recruitment.js` rewritten — Jobs grid with status badges + QR/Link dialog (download PNG + copy URL) + Applications table with search/filter/Excel export + Application detail dialog with biodata view + status actions.
- **Frontend** new `PublicApplication.js` at `/apply/:jobCode` — rendered OUTSIDE auth (no login required); auto-switches between Teaching biodata (publications, Ph.D., specialization) and Non-Teaching biodata (total experience, remarks); editable Qualifications + Employment History tables; declaration checkbox.
- **Integrations**: Added `qrcode==8.2` to requirements (no API key).
- Testing: 16/16 backend pytest pass + 1 skipped (env bootstrap). Frontend public-apply flow verified end-to-end via testing agent.


- **Payroll per-attribute edit**: `PUT /api/payroll/{payroll_id}` now restricted to `super_admin`, `finance`, `finance_head` only (HR/admin denied). All components editable (basic/da/hra/ta/pf/esi/professional_tax/tds/late_penalty/other_deductions/other_allowances/status). Gross & net auto-recalculate; PF/ESI/PT recompute from new basic UNLESS body explicitly overrides them.
- **Consolidated salary**: `Employee.salary_type` ∈ {breakdown, consolidated} + `consolidated_salary`. When consolidated, payroll generation/edit sets gross=net=consolidated with zero statutory deductions. Toggle exposed in Add-Employee form, Payroll Edit dialog, and bulk-upload template.
- **HR bulk leave update**: New `PUT /api/leaves/bulk-update` (registered BEFORE `/leaves/{leave_id}` to avoid path collision). Frontend Leaves table now has checkbox column for HR/Super Admin; selecting rows reveals a toolbar with Set Status / Set Leave Type / Apply.
- **DOB ingestion fix**: New `parse_excel_date()` helper supports Indian DD-MM-YYYY, DD/MM/YYYY, ISO, pandas Timestamp, and serials (dayfirst=True). Applied to `bulk-upload`. New `POST /api/employees/bulk-correct-dates` endpoint accepts Excel/CSV with `email`/`employee_id` + `date_of_birth`/`date_of_joining` to retroactively fix existing records. HR-accessible from Bulk Upload dialog. **17/17 backend pytest pass.**

## Upcoming Tasks
- (P1) Staff-wise filter on Leaves Analytics tab (from original handoff — still open)
- (P1) Integrate with CBCS for subject and credit hour tracking
- (P2) Salary budget forecasting in Reporting module
- (P2) Add "Policy Comparison" view for HR
- (P3) Optionally remove `routes/essl.py` and User Manual ESSL section if user confirms ESSL is fully deprecated

### Iteration 39 (Feb 2026) — Multi-Branch / Multi-City Hierarchy (Phase 1 + 2)
- **Backend** `/app/backend/routes/branches.py` exposes:
  - `GET /api/branches/tree` — full nested entity tree with `children[]`.
  - `GET /api/branches/descendants/{entity_id}` — root + all descendant entity_ids/entities.
  - `GET /api/branches/consolidated-dashboard?entity_id=<id>` — rolled-up KPIs (employees, present_today, attendance %, pending leaves, monthly payroll) + per-branch breakdown for drill-down.
  - `POST /api/branches/seed-trust-root` (super_admin) — idempotent: creates a single Trust root and re-parents existing top-level entities under it.
  - `POST /api/branches/rebuild-ancestors` (super_admin) — walks parent chain and rebuilds `ancestors[]` + `level` for every entity (drift recovery).
- **Backend** `/app/backend/helpers/entity_tree.py` — shared `get_descendant_entity_ids()` helper used by every list endpoint.
- **Backend** `/app/backend/routes/admin.py`:
  - `POST /api/entities` now auto-computes `ancestors[]` + `level` from `parent_entity_id`.
  - `PUT /api/entities/{id}` auto-computes the same and cascades to all descendants when parent changes; rejects cycles (cannot move under one's own descendant); rejects same-id self-parenting.
- **Backend** roll-up support — added `include_descendants=true` query param to:
  - `GET /api/employees`
  - `GET /api/attendance`
  - `GET /api/leaves`
  - `GET /api/payroll`
  When true, the endpoint expands `entity_id` into the full descendant set so a parent branch returns aggregated rows. `branch_admin` role is auto-scoped to its assigned entity + descendants on every list endpoint.
- **Backend** `branch_admin` system role added to `DEFAULT_ROLES` with read/manage permissions across own subtree.
- **Backend** server.py registers `branches_router`.
- **Frontend** new `/app/frontend/src/pages/Branches.js` at `/branches` route (RoleGuard: super_admin / admin / hr / branch_admin):
  - 4 KPI cards (Total Employees, Present Today, Pending Leaves, Monthly Payroll) auto-scoped to selected node.
  - Iteratively-flattened tree view (avoids React self-recursion that conflicts with our visual-edits Babel plugin) with collapse/expand, per-row Add-Child / Edit buttons.
  - Per-branch breakdown table on the right with drill-down on every entity.
  - Add Branch dialog (parent selector + name/code/type/city/state/contact/address).
  - Seed Trust Root dialog (super_admin only).
  - Rebuild Ancestors button (super_admin only).
- **Frontend** Layout.js menu adds 'Branches' (GitBranch icon) for super_admin/admin/hr/branch_admin.
- Testing: **22/22 backend pytest PASS** (`test_iter39_branches.py` 9 tests + `test_iter39_branches_extra.py` 13 tests covering rollup on employees/attendance/leaves/payroll, regression on existing endpoints, role-based auth). Frontend smoke PASS via testing_agent_v3_fork (iteration_38.json — tree renders, KPI filtering works, dialogs functional, cycle prevention verified, seed idempotency verified).

### Iteration 40 (Feb 2026) — Create-Institute Wizard + Institute Admin role
- **Backend** `POST /api/branches/institute-with-branches` (super_admin only) — atomically creates an Institute entity + N branches under it + one `branch_admin` user (with auto-linked Employee record + seeded leave balances). Returns `temp_password` once. Defaults the institute under the existing Trust root if any (single source of truth).
- **Backend** tree sort updated: Trust roots (`level=0, type contains 'Trust'`) always appear at the top of `GET /api/branches/tree` and the consolidated-dashboard breakdown.
- **Backend** `POST /api/admin/create-user` now also accepts `branch_admin` callers (scoped to their entity + descendants) and an optional `custom_permissions[]` payload so institute admins can grant module-level access when creating an employee. Cross-scope creation returns 403.
- **Frontend** `Branches.js` adds a **Create Institute** primary CTA that opens a 3-step wizard: (1) Institute details with auto-selected Trust parent → (2) Multi-row Branches builder (Add another branch / Remove) → (3) Institute Admin (name/email/optional password). Final screen shows the generated `temp_password` once with a Copy-credentials button.
- **Testing**: 9/9 new pytest in `test_iter40_institute_wizard.py` PASS (incl. duplicate code, duplicate email, non-super-admin 403, scope leakage, tree-sort ordering, branch_admin create-user inside scope, branch_admin create-user outside scope = 403). Combined 31/31 across iter 39+40 branches suites. Frontend wizard e2e smoke verified (institute + branch + admin created in one shot, password displayed).

### Iteration 41 (Feb 2026) — Recruitment enhancements (multi-dept, resume, recommendation PDF)
- **Backend** `routes/recruitment.py`:
  - `POST/PUT /api/recruitment/jobs` accepts `departments: [...]` (multi). Legacy `department: "..."` still works and is auto-mirrored into `departments: [single]`; the singular field is kept as the first element for backward compatibility.
  - `GET /api/recruitment/public/jobs/{code}` now returns `departments[]` so the form can render the picker.
  - `POST /api/recruitment/public/jobs/{code}/apply` accepts `selected_department` (must be in the job's allowed list for multi-dept jobs), plus `resume_base64` / `resume_filename` / `resume_mime`. Resume capped at 5 MB; oversized payload returns 413.
  - HOD queue scope expanded to match the candidate's department against the job's `department` OR `departments[]` array — so HODs see candidates that picked their department from a multi-dept post.
  - New `GET /api/recruitment/applications/{id}/resume` — streams the candidate's resume binary (HR/HOD/Director/SA). HOD restricted to their own dept.
  - New `GET /api/recruitment/applications/{id}/recommendation` — generates a one-page A4 PDF (ReportLab) with candidate snapshot + HOD evaluation table + total/max + Director decision + remark + signature lines. Returns 400 until Director review exists.
- **Frontend**:
  - `Recruitment.js` — Create Job dialog now uses a chip/tag input (`DepartmentTagInput`) accepting comma or Enter to add multiple departments. Job card shows all assigned departments comma-separated. Application detail dialog gets a new toolbar with "View Resume" (disabled if none uploaded) and "Recommendation Sheet (PDF)" (visible after Director review).
  - `PublicApplication.js` — Department field auto-switches to a Select if the job has multiple departments and to a read-only Input if it has exactly one. Post Applied / Department prefilled from the job posting. New "Resume Upload" card (PDF only, 5 MB cap, base64-encoded into the apply payload).
- **Testing**: 9/9 new pytest in `test_iter41_recruitment_enhancements.py` PASS (multi-dept storage, public job exposure, missing-dept 400, invalid-dept 400, valid apply with resume round-trip, no-resume 404, 5 MB cap 413, recommendation pre-director 400 + post-director PDF generation, legacy single-dept backward-compat). Combined 42/42 across iter 35+36+41 recruitment suites. Frontend e2e smoke verified (chips render, public form switches to Select for multi-dept, Resume Upload card visible, prefill works).

### Iteration 43 (Feb 2026) — Department/HOD pickers + skip HR shortlist
- **Backend** `routes/recruitment.py`:
  - New `GET /api/recruitment/meta/departments` — distinct, case-insensitively de-duped, alphabetically sorted department list pulled from employees + previous jobs (scoped to current institute for non-super-admin).
  - New `GET /api/recruitment/meta/hods` — list of users with `role=hod` (scoped to institute subtree) enriched with their `employee_id`, department, and email. Used to populate the Assign HOD dropdown.
  - `GET /api/recruitment/queue/hod` upgraded: department matching is now case-insensitive (so "CSE", "cse", and "Cse" route to the same HOD), AND when a job is pinned to a specific HOD via `assigned_hod_employee_id`, that HOD sees every application on the post regardless of any department-string mismatch (the assignment overrides dept routing).
- **Frontend** `Recruitment.js`:
  - Create Job form: department chip input now fetches and shows existing-departments autocomplete on focus, with a clear "+ Add new department" inline action when HR really needs to introduce a new one.
  - Assign HOD dropdown rebuilt to use the new `/recruitment/meta/hods` endpoint — shows each HOD as "Name · Department · Email" so HR cannot pick the wrong one. Empty state message if no HODs exist.
  - Removed the HR "Shortlist" button (Applications grid + detail dialog). Submitted applications now flow directly to the assigned HOD. Reject remains as the safety valve.
  - HOD Scoring panel now activates from `submitted` status too, so the HOD can score and forward without HR pre-shortlisting.
- **Testing**: 5/5 new pytest in `test_iter43_meta_and_routing.py` PASS (departments meta sorted+unique, hods meta scoped, case-insensitive dept matching, pinned-HOD overrides dept string, HOD can score submitted apps directly). Combined 50/50 across all recruitment iterations (35, 36, 41, 42, 43). Frontend e2e smoke verified (suggestions render on focus, HOD select shows enriched format).

### Iteration 45 (Feb 2026) — Master Employee Directory (Super Admin universal CRUD)
- **Backend** `routes/master_directory.py`:
  - `GET /api/admin/master-directory` — cross-entity list of every employee enriched with linked user (role, custom_permissions, last_login) and entity name. Supports `search`, `entity_id`, `department`, `role`, `status` filters.
  - `GET /api/admin/master-directory/meta` — distinct departments / designations / categories / appointment_types / roles + sorted entities tree for the bulk-edit form.
  - `PUT /api/admin/master-directory/{employee_id}` — single-row update. Mutates the employee doc, mirrors identity to the linked user (role, name, department, entity, email, is_active) and propagates `employee_name` / `department` / `entity_id` denormalised mirrors to attendance, leaves, leave_balances, payroll, and (for hired candidates) recruitment_applications.
  - `POST /api/admin/master-directory/bulk-update` — apply one patch to many employee_ids in one call (department, designation, role, entity, category, appointment_type, is_active) with the same propagation.
  - `DELETE /api/admin/master-directory/{employee_id}?hard=true|false&delete_history=true|false` — soft (default) or hard delete, optionally wiping attendance/leaves/leave_balances/payroll history. Recruitment_applications and audit logs preserved for compliance.
  - `POST /api/admin/master-directory/bulk-delete` — same as above, but for many ids in one call.
  - Every mutation is recorded in the audit trail.
- **Frontend** `components/MasterDirectory.js` mounted at Admin Panel → new **Directory** tab (default tab now):
  - Single table across all institutes/branches with Name + Employee ID, Email, Entity, Dept, Designation, Role badge, Status, Edit + Delete.
  - 5 filters: free-text search, Institute (tree-indented), Department, Role, Status (active/inactive/all).
  - Bulk-select with action bar showing count + Bulk Edit / Bulk Delete buttons.
  - Single-row Edit dialog with role + entity selectors and inline datalist auto-suggest for department/designation.
  - Bulk Edit dialog with `— keep —` sentinel per field so only intentional changes are applied.
  - Delete + Bulk Delete dialogs with checkboxes: "Hard delete" + (nested) "Also delete history".
- **Testing**: 6/6 new pytest in `test_iter45_master_directory.py` PASS (list enrichment, single-update propagates to user, bulk-update across multiple, soft→hard delete chain, meta endpoint, non-super-admin 403). Combined 23/23 across recent suites. Frontend e2e smoke verified (98 rows render, filters/bulk bar/edit dialog all functional).

## Upcoming Tasks (post Iter 55)
- (P1) Integrate with CBCS for subject and credit hour tracking
- (P2) Salary budget forecasting in Reporting module
- (P2) "Policy Comparison" view for HR

### Iteration 55 (Feb 2026) — HOD can reject applications + Dashboard recruitment collection fix
- **Bug fix** `PUT /api/recruitment/applications/{id}/status` previously allowed only `hr` / `super_admin`. HODs hitting Reject got 403 — surfacing as "Server is busy" toast in production. Now permits:
  - HR / Super Admin / Admin → any status transition
  - HOD / Principal / Director → `rejected`, `shortlisted`, `hod_review` only (cannot mark `hired` / `approved` / `recommended`)
  - All other roles → 403
- **Bug fix** `routes/dashboard_executive.py` was reading from the wrong collection `db.applications` (which never had data) — now correctly reads from `db.recruitment_applications` so the Executive Dashboard's Recruitment funnel + monthly-applications KPI populate.
- **Testing**: 3/3 new pytest in `test_iter55_hod_reject.py` PASS (HOD can reject + cannot mark hired/approved/recommended + super_admin retains full control).

### Iteration 54 (Feb 2026) — Executive Dashboard (51 widgets for Super Admin / Chairman / Trustee)
- **Backend** new `routes/dashboard_executive.py` with `GET /api/dashboard/executive` — single consolidated endpoint returning data for all 51 widgets in one round-trip. Respects role scope: super_admin / users without entity_id see ALL institutes; branch_admin / scoped users see their subtree only. Sensitive fields (Top 10 Paid) are role-gated and return `top_10_paid_restricted: true` for non-admin viewers.
  - Sections: `headcount`, `attendance`, `leaves`, `payroll`, `recruitment`, `performance`, `compliance`, `engagement`. Each section returns the chart-ready data shape (label+value pairs for pies/bars, month-series for line/area, top-N lists, etc.).
- **Frontend** new `pages/ExecutiveDashboard.js` — 51-widget grid with:
  - **9 sections, 6 hero KPI gradient cards** at top (headcount / attendance / pending leaves / payroll / open roles / risk alerts) with trend deltas + sub-text.
  - **Group A — People & Headcount** (9 widgets): by institute donut, top departments bar, teaching/non-teaching pie, wing split, appointment types bar, tenure histogram, gender ratio, 12-month joiners-vs-exits area chart.
  - **Group B — Attendance Live** (5 KPIs + 3 charts): present/absent/leave/late/geofence counters, 30-day attendance trend area, punctual top-5, per-institute attendance bar.
  - **Group C — Leaves** (4 widgets): types pie, 6-month stacked-area trend, top 5 takers, avg approval days.
  - **Group D — Payroll & Finance** (4 widgets, admin-gated): payroll by institute, salary band histogram, top 10 paid (admin-only), revisions KPI.
  - **Group E — Recruitment** (5 widgets): hiring funnel (custom), open roles by department, pipeline by wing donut, avg time-to-hire KPI, 6-month applications trend.
  - **Group F — Performance & L&D** (4 widgets): reviews donut, avg score by dept, top 5 performers, trainings KPI.
  - **Group G — Compliance & Risk** (4 KPIs + 2 widgets): docs expiring, orphans, inactive, audit events, 24h audit spark line, compliance status per institute.
  - **Group H — Engagement & Culture** (3 widgets): birthdays this week, work anniversaries, active notices KPI.
- **Vibrant palette** — 10-color rotating palette (Indigo, Pink, Amber, Emerald, Red, Sky, Violet, Teal, Orange, Lime) so every widget pops visually. Each KPI card uses a gradient background with role-appropriate color.
- **Dashboard auto-route** — Dashboard.js detects `role ∈ {super_admin, chairman, trustee}` OR `entity_id` empty AND role NOT in {employee, hod} and renders ExecutiveDashboard instead of the operational dashboard. Honors Rules of Hooks (check happens after all useState calls).
- **Smoke screenshot** confirms 15 KPI cards + 32 chart widgets render correctly at 1920x800. 3 leftover test entities purged.

### Iteration 53 (Feb 2026) — Teaching recruitment with wing-aware designations + mobile submit-button fix
- **Backend** `routes/recruitment.py` — `POST /recruitment/jobs` now requires `wing ∈ {"Diploma (Polytechnic)", "Degree"}` for Teaching category, and strictly enforces designation per wing:
  - `Diploma (Polytechnic)` → only `Lecturer`
  - `Degree` → `Professor` / `Associate Professor` / `Assistant Professor`
  - Optional `designation_custom: true` bypasses the strict list (for "Adjunct Faculty", "Visiting Lecturer", etc.).
  - Non-teaching jobs: wing is never required, never stored.
- **Backend** new `GET /recruitment/teaching-meta` returns the wing → designation catalog for the form to consume dynamically.
- **Backend** `PUT /recruitment/jobs/{id}` also accepts wing / designation_custom updates.
- **Frontend** `Recruitment.js` Create-Job dialog now shows:
  - A **Wing** Select (only when category=Teaching) with helper text describing the designation set
  - A **Designation Select** auto-filtered by wing (changes when wing flips)
  - A **Custom designation** checkbox that swaps the Select for a free-text Input
  - Job list rows now show a purple Wing badge next to the Category badge
- **Frontend** `PublicApplication.js`:
  - **Mobile submit-button bug fixed** — was right-aligned and hidden behind the "Made with Emergent" badge on mobile. Now full-width centered on mobile with `pb-20 sm:pb-4` bottom padding to clear the badge area, larger tap target (`py-6 text-base`).
  - Wing badge shown in the job header so candidates can see whether they're applying to Diploma or Degree wing.
- **Testing**: 7/7 new pytest in `test_iter53_teaching_wings.py` PASS (meta catalog exposes the right wings, Degree accepts Associate Professor, Diploma accepts Lecturer + rejects Professor, unknown wing 400, missing wing 400, custom designation override works, non-teaching jobs don't store wing). Combined regression: still green. Smoke screenshot confirms Create Job dialog renders wing + filtered designation + custom toggle.

### Iteration 51 (Feb 2026) — Sidebar/Tabs reorg + Orphan-user lifecycle (Find/Merge/Delete/Change-Dept)
- **Frontend** `Layout.js`:
  - Sidebar item **renamed** "Branches" → **"Institute & Branches"** and moved to position 2 (right after Dashboard) for super_admin / admin / branch_admin / cross-org viewers.
  - Sidebar items **Reports** and **AI Report** merged into a single **"Reports & AI"** entry (the existing `/reports` page now hosts AI Report as a tab — `AIReport` accepts `embedded` prop).
  - Sidebar items **Audit Trail, Data Integrity, Roles, Approval Flow** removed from the sidebar — they're now Admin Panel and Settings tabs (see below).
  - Entity dropdown header now sorts entities by `level` ascending (Trust L0 first), then alphabetically — Trust appears first in the picker and on Dashboard's institute-wise list.
- **Frontend** `AdminPanel.js` — tabs reshuffled (8 tabs): Directory, New User, **Roles** (new — embeds `RoleManagement`), Face ID, Corrections, Departments, **Data Integrity** (new — embeds `DataIntegrity`), Data Mgmt.
- **Frontend** `Settings.js` — new tabs added: **Approval Flow** (embeds `ApprovalHierarchy`), **Audit Trail** (embeds `AuditTrail`).
- **Backend** `routes/data_integrity.py` — four new endpoints to handle orphan users (login exists but no Employee record):
  - `GET /data-integrity/orphan-users/{user_id}/suggestions` — scored fuzzy match (name / first / last / email-local / phone) against existing Employee records.
  - `POST /data-integrity/orphan-users/{user_id}/merge-into/{employee_id}` — re-points attendance/leaves/documents/notification refs from the orphan to the target user_id then hard-deletes the orphan account.
  - `DELETE /data-integrity/orphan-users/{user_id}` — hard-deletes the login + cascades to password_resets / user_corrections / user_sessions / notifications. Returns 409 if the user is actually linked to an Employee (safety).
  - `PUT /data-integrity/orphan-users/{user_id}/change-department` — updates the orphan's department before promotion.
- **Frontend** `DataIntegrity.js` — orphan-row buttons replaced with a 4-button action group: **Find Match** (opens a scored suggestions dialog), **Promote** (existing), **Change Department** (prompt), **Delete** (hard-delete with confirmation). New `<Dialog>` shows top-10 candidate matches with score badges and a per-row "Merge here" button.
- **Backend** `cleanup-test-data` default patterns extended to also catch `^ModInst_`, `^ModBr_`, `^PI_` accumulated from earlier iterations. 5 leftover test entities purged.
- **Testing**: 6/6 new pytest in `test_iter51_orphan_lifecycle.py` PASS (orphan visible, suggestions endpoint, change-dept, delete works, delete refuses when linked to employee → 409, merge end-to-end finds A as top match and removes B). Combined regression: 29/29 across iter 47+48+49+50+51 suites.

### Iteration 50 (Feb 2026) — Hierarchy reorg, Module toggle per institute, Sidebar/Admin consolidation, Department CRUD
- **Backend** `POST /api/branches/cleanup-test-data` — hard-deletes every entity whose name matches accumulated pytest/E2E patterns (Pytest*, PytestInst_, PI_, TEST_ENT*, WizInst_, BAInst_, InstWalk_, FT[0-9], InhParent_, etc.) **plus** their employees / users / attendance / leaves / payroll / face_registrations / leave_balances / leave_policies / approval_hierarchies / geofence_configs / departments. Supports `dry_run: true` for preview.
- **Backend** `POST /api/branches/seed-real-trust` — idempotent. Creates or renames the single Trust root, merges every other Level-0 trust into it, re-parents orphan entities under the trust, recomputes ancestors + level for every entity downstream.
- **Backend** `enabled_modules: List[str]` is now persisted on entity docs (institutes + branches). The institute-with-branches wizard accepts it and branches inherit the institute's list unless overridden.
- **Backend** `DELETE /api/departments/{id}` (with `?force=true` override) + `POST /api/departments/cleanup-unused` for bulk-deleting zero-staff departments. Both audit-logged.
- **One-shot DB cleanup applied on preview**: 87 + 24 = **111 test entities purged** (95 employees / 131 users / 1045+253 leave balances) and the real Trust "**Sou. Sushila Dhanchand Ghodawat Charitable Trust**" (code: SSDGCT) seeded as the single Level-0 root. Real tree is now: Trust → SGI + SGI Junior College.
- **Frontend** `Branches.js` — Create-Institute wizard Step 1 has a new "Modules to enable" section (11 module checkboxes + "Tick all/Uncheck all" toggle). Choice persists on the institute and cascades to its branches.
- **Frontend** `Layout.js` — sidebar items now filter by the user's institute `enabled_modules` (super_admin and users without an entity_id are never filtered).
- **Frontend** `AdminPanel.js` — tabs reduced from 8 → 6. **Removed**: Users tab (use Directory + New User), Institutes tab (use Branches sidebar item), Records tab (use Audit Trail). **Added**: Departments tab with full CRUD + "Cleanup Unused" button.
- **Frontend** `Layout.js` — sidebar items "Users" and "Institutes" hidden for super_admin (consolidated into Admin Panel / Branches respectively).
- **Frontend** New `components/DepartmentsManager.js` — list every department with active-staff count badge, filter by institute, add new, delete one (force when in use), bulk-cleanup unused.
- **Testing**: 5/5 new pytest in `test_iter50_cleanup_modules_departments.py` PASS (dry-run is non-destructive, seed-real-trust is idempotent, wizard stores enabled_modules + cascades to branches, dept-delete blocks when in use → 409 + ?force=true unblocks, cleanup-unused removes zero-staff depts). Combined regression: 29/29 across iter 45+47+48+49+50 suites.

### Iteration 49 (Feb 2026) — Cross-Institute viewer (Chairman / Trustee / Auditor) provisionable from UI
- **Backend** `routes/branches.py` — `/branches/tree` and `/branches/consolidated-dashboard` no longer hard-block non-system roles; they now also accept any user whose `permissions` set contains `branches.view`. Lets a Chairman / Trustee with the granted permission see the institute tree + roll-up dashboard.
- **Backend** No DB schema change. Any user with `entity_id = ""` and role != `super_admin` already bypasses the per-entity scoping in every list endpoint (employees, attendance, leaves, payroll, recruitment, branches/tree). The wiring was already there — Iter 49 just surfaces it in the UI and removes the role-name hard-block on branches endpoints.
- **Frontend** `components/CreateUser.js` adds:
  - New Role-Select option `"+ Custom role… (e.g. Chairman, Trustee, Auditor)"`. Picking it reveals a free-text role-name input. The role string is normalised (lowercase + underscores) before posting to `/admin/create-user`.
  - New **Cross-Institute Access** toggle (purple-bordered card with explainer text). When ON, `entity_id` is forced to `null` and the Institute/Branch Select is disabled — the resulting user sees data from every institute in the system. Choosing the custom role auto-flips this toggle on (sensible default).
  - New `VIEW_ONLY_PRESET` (Employees / Attendance / Leaves / Payroll / Reports / Branches / Performance / Recruitment / Notices / L&D / Audit + their salary view) pre-checks the read-only permission set when "+ Custom role…" is picked.
  - `create_employee_record` is force-set to `false` when Cross-Institute Access is on (Chairman / Trustee are not staff so no Employee row / leave balances are seeded).
- **Frontend** `components/Layout.js` — sidebar nav items now ALSO appear when the user has the relevant `.view` permission (in addition to the previous role-name allow-lists). Examples: a chairman with `branches.view` sees the Branches item; with `audit.view` sees the Audit Trail item; with `recruitment.view` sees the Recruitment item.
- **Testing**: 6/6 new pytest in `test_iter49_cross_institute_viewer.py` PASS (chairman can log in with custom role, sees ALL employees across all institutes, can view branches tree once `branches.view` is granted, cannot create employees or delete payroll, can view leave analytics globally). Combined regression: 35/35 across iter 39+40+45+47+48+49 suites.

### Iteration 48 (Feb 2026) — Master Directory Add + extra filters + Institute Admin can add branches
- **Backend** `POST /api/admin/master-directory` (super_admin) — creates Employee + linked User atomically, seeds leave balances, returns `temp_password`. 409 on duplicate email, 400 on missing email/name.
- **Backend** `GET /api/admin/master-directory` now accepts `designation`, `category`, `appointment_type` query params in addition to existing `entity_id`, `department`, `role`, `status`, `search`.
- **Backend** `POST /api/entities` now allows `branch_admin` callers to create entities — but only when `parent_entity_id` is inside their assigned subtree. Cross-scope creation returns 403.
- **Frontend** `MasterDirectory.js` — three new filter Selects (Designation, Category, Appointment) + a red "Add Employee" CTA + a new Add dialog with First/Last/Email/Phone/Dept/Designation/Category/Appointment/Institute/Role/Temp-Password fields and a success state that shows credentials with a Copy button.
- **Frontend** `Branches.js` — `canEdit` now includes `branch_admin`. When an Institute Admin clicks "Add Branch", the form auto-prefills `parent_entity_id` with their institute so the new branch is created inside their subtree (no cross-scope leakage).
- **Testing**: 6/6 new pytest in `test_iter48_md_add_and_branch_admin.py` PASS (create + login with temp password, duplicate-email 409, missing-email 400, new filters return 200, branch_admin can create child + cannot escape subtree 403, non-super cannot call MD create 403). Combined regression 29/29 across iter 39+40+45+47+48 suites + smoke screenshot confirms all three filter Selects + Add Employee CTA render at `/admin-panel → Directory`.

### Iteration 47 (Feb 2026) — Settings Inheritance + Staff-wise Leave Analytics filter + Permissions UI cleanup
- **Backend** `/app/backend/helpers/settings_inheritance.py` — new helper. Walks ancestors of a child entity to find the nearest one that has any of `leave_policies`, `approval_hierarchies`, `geofence_configs` and copies a snapshot to the child (idempotent — skips collections the child already has).
- **Backend** `POST /api/branches/institute-with-branches` now invokes the helper for the new institute AND each created branch; the response includes an `inheritance: { institute, branches[] }` summary.
- **Backend** `POST /api/entities` now also invokes the helper and returns `_inheritance` on the created doc.
- **Backend** new `POST /api/branches/{entity_id}/inherit-settings` — manual re-sync endpoint (super_admin / admin / branch_admin within their subtree). Idempotent.
- **Backend** `GET /api/leaves/analytics` now accepts `employee_id` query param to scope analytics to a single staff member. Respects existing role scoping (HOD can only filter to employees in their dept, employee cannot filter to others, etc.).
- **Frontend** Leaves Analytics tab — new **"All Staff"** Select beside the Department filter, populated from the employees list (filtered by the currently-selected department when set). When a staff is picked a blue banner shows "Showing analytics for {name} ({id})" with a Clear button.
- **Frontend** Branches page — new **Wand2** icon on each non-root row that calls `/inherit-settings`. Shown only to super_admin/admin. Confirmation dialog summarises what will be copied; toast reports the count of inherited policies/hierarchies/geofence.
- **Frontend** `CreateUser.js` — fully refactored permissions state from `Set` to array (works around the eslint `react-hooks/set-state-in-effect` false positive that was previously blocking lint).
- **Testing**: 6/6 new pytest in `test_iter47_inheritance_and_analytics.py` PASS (auto-inherit on create-entity, auto-inherit on institute wizard for each branch, manual endpoint idempotency, auth required, employee_id filter narrows to zero on bogus id, employee_id filter isolates to one staff). Combined regression: 22/22 across iter 39+40+46+47 branches suites + 13/13 leave-policy regression.

### Iteration 48 (Feb 2026) — P0 Auth Fix: Bulk Password Overwrite + Reset-Password Case Handling
- **Bug reported**: (1) `bulk-generate-credentials` was overwriting existing user passwords when it should only generate for new employees. (2) Password-reset flow: newly generated password did not actually log the user in.
- **Root cause (Bug 1)**: In `/app/backend/routes/employees.py` the `only_missing=True` branch filtered employees by `employees.user_id` absent, but then did a plain `users.find_one({email: X})` and if a `users` row existed for that email — with a stored user_id that was simply not backfilled on the employee — the code fell through into a password-reset branch and clobbered the existing account.
- **Root cause (Bug 2)**: `/api/auth/reset-password` and `/api/auth/forgot-password` did a case-sensitive `users.find_one({email: X})`, whereas login uses a case-insensitive regex match. Users with mixed-case stored emails had the reset silently no-op the update (`update_one` matched 0 docs), leaving the old password in place.
- **Fix (Backend `employees.py`)**: When `only_missing=True`, if a matching users row exists we now (a) backfill the missing `employees.user_id` link and (b) SKIP without touching the password. New `X-Skipped-Existing` response header + `Skipped (already has account)` metric in the downloaded Excel summary.
- **Fix (Backend `routes/auth.py`)**: Both forgot/reset use case-insensitive regex to locate the user, then update by `user_id` (unique). `reset-password` explicitly checks `matched_count` and raises 500 if the update didn't land. `password_resets` collection also stores the canonical `stored_email` for debugging.
- **Fix (Frontend `Employees.js`)**: `window.confirm` (accidental Cancel = force-reset) replaced with a `window.prompt` that requires typing `RESET ALL` verbatim to force-reset all passwords. Default action is safe (only_missing=true). Toast now shows all four counters (created / reset / skipped-existing / skipped-no-email).
- **Verification**: End-to-end curl regression:
  - forgot-password + reset-password + login with new pw → PASS
  - Mixed-case email in forgot-password still delivers OTP → PASS
  - Bulk-generate with existing user + dangling employee → password preserved, link backfilled, `X-Skipped-Existing=1`, `X-Reset=0` → PASS
  - Newly created user's bulk-generated password logs in successfully → PASS

### Iteration 50 (Feb 2026) — Password Reset moved to Directory tab (per-row + bulk)
- **Backend** `POST /api/employees/reset-passwords` new endpoint. Accepts `{employee_ids: [...]}`, always resets (or creates if user missing), returns an Excel file with new credentials. Enforces `_assert_employee_in_scope` per employee. Response headers: `X-Reset`, `X-Created`, `X-Skipped-No-Email`, `X-Errors`.
- **Frontend** `MasterDirectory.js` — added per-row key icon (`data-testid="md-reset-pwd-{emp_id}"`) and a bulk "Reset Password" button (`data-testid="md-bulk-reset-pwd-btn"`) in the selection bar. Both open a shared confirmation dialog listing target employees before triggering the reset. Downloads Excel + shows summary toast.
- **Frontend** `Employees.js` — removed the old "Generate UID/Password" button and its confirm/prompt flow entirely. Password ops now live only in Admin Panel → Directory.
- **Verification**: curl round-trip: single reset (1 employee) + bulk reset (2 employees) → HTTP 200 with correct `X-Reset` counts; old passwords rejected on next login; new passwords work with `must_change_password=true`. Frontend smoke: 68 per-row reset buttons rendered, bulk dialog opens with target list, Employees page shows only Bulk Upload + Add Employee.

### Iteration 52 (Feb 2026) — Institute Admin capabilities: Geo-Fence + Face ID + Password Reset + Export CSV
Reported by user: "institute admin geo fence setting missing for sanjay ghodawat junior college... also face id verification add to respective institute admin AND HR, also add password reset module in institute admin AND HR for their employee, also export csv option in employee tab for institute admin and hr"

- **Geo-Fence (Backend `attendance.py`)**: `PUT /api/geofence/{entity_id}` now allows `institute_admin` / `branch_admin` (in addition to `super_admin`/`admin`/`hr`), enforced strictly via `get_descendant_entity_ids` — attempts to edit an entity outside the caller's subtree return 403. Verified: Institute Admin (Sanjay Ghodawat Junior College, `entity_a1b1dc51`) can PUT their own geofence but is 403'd on the trust root.
- **Face ID (Backend `face.py`)**: Introduced `HR_ROLES` tuple + helper `_assert_face_target_in_scope`. `POST /api/face/approve`, `GET /api/face/registrations`, `DELETE /api/face/registration/{employee_id}`, `DELETE /api/face/registration/by-id/{registration_id}` now permit institute/branch admins with subtree-scoping (list is filtered, approve/delete raise 403 if target employee is outside subtree).
- **Password Reset in Employees page (Frontend `Employees.js`)**: Added per-row "Reset Password" menu item + a bulk "Reset Password" button when rows are selected. Single reset → inline JSON with password + Copy button. Bulk reset → Excel download. Reuses `POST /api/employees/reset-passwords` (already scope-enforced). Institute Admins/HR no longer need Admin Panel access to reset employee passwords in their subtree.
- **Export CSV (Frontend `Employees.js`)**: New "Export CSV" button next to Bulk Upload. Exports the currently-filtered `filteredEmployees` list as UTF-8 CSV (BOM prepended for Excel compatibility) with 16 columns (ID, name, contact, dept, designation, category, appointment, entity, DOJ, DOB, gender, blood group, active). No backend endpoint needed — exports what user sees.

**Verified**:
- curl: Institute admin PUT own geofence → 200; PUT another institute → 403 ("You can only configure geo-fence for your own institute/branch.")
- curl: Institute admin GET `/api/face/registrations` → returns 4 (scoped to subtree)
- curl: Institute admin `POST /api/employees/reset-passwords` for employee in their subtree → 200, JSON with plaintext password, `must_change_password=true`
- Frontend E2E: logged in as `inst.admin@sginstitute.in` → Employees > 3-dot menu shows "Reset Password" (amber) → confirm dialog → New Credentials screen with password + Copy button; Export CSV button visible; Attendance > Geo-Fence tab shows their institute's config; Attendance > Face ID shows 4 registrations.

### Iteration 53 (Feb 2026) — Payroll SGI-slab compute + Bulk salary field editor
Reported by user: "add all fields/detail from salary template for individual edit as well as bulk edit... in payroll can't display deduction like PF, tax, local mart for June when May calculated correctly. Match the manual salary template attached."

**Analyzed** the attached `TEACHING (ENGINEERING).xlsx` template. It has 30+ columns with these formulas hard-baked in Excel:
- PF: `IF((BASIC+DA) ≤ 15000, (BASIC+DA)×12%, 1800)`
- Profession Tax: 7501-10000 → ₹175, ≥10001 → ₹200
- Local Mart: 15001-50000 → ₹1000, >50000 → ₹1500
- Gross Basic = PAY + AGP; all earnings prorated by PRESENT_DAYS/MONTHLY_DAYS

**Backend changes**:
- `models.py` — added `hod_allowance`, `special_allowance` explicit fields to `Employee` + `EmployeeCreate`. Also `pf_applicable`, `pt_applicable`, `local_mart_applicable` booleans (default True).
- `routes/payroll.py` — added `_compute_pf_slab`, `_compute_profession_tax_slab`, `_compute_local_mart_slab` matching Excel formulas exactly. `_compute_payroll_for_employee` now reads `hod_allowance` explicitly, and if `provident_fund`/`profession_tax`/`localmart` fixed amounts are 0 AND the applicability flag is True, it auto-computes via slab. Fixed amount always wins if > 0. Same fix applied to consolidated flow.
- `routes/employees.py` PUT `/employees/{id}` — extended `salary_fields` permission list to cover all 20+ new salary/deduction fields.

**Frontend changes** (`Employees.js`):
- **Individual edit dialog** — added Salary section with Pay, AGP, DA, HRA, CLA, **HOD Allowance**, **Special Allowance**, Other Allowance. Added Deductions section with PF/PT/Local Mart each having an inline **"auto" toggle** (checkbox) that controls the applicability flag. Bus / Staff Quarters / TDS / Other Deduction included.
- **Individual add dialog** — added HOD Allowance, Special Allowance + auto toggles.
- **Bulk Edit dialog** (renamed from "Update Designation") — now supports 23 fields grouped into Identity / Salary Components (9) / Deductions (10). Each row has a checkbox — only ticked fields are applied. Boolean fields (PF/PT/Local Mart applicable) use a Yes/No dropdown. Input focus preserved via inline JSX (fixed the nested-component focus-loss bug).
- Button label updated: "Update Designation" → "Bulk Edit".

**Verified**:
- **Unit tests on the slab formulas** match the exact numbers in the user's Excel:
  - `PF(46400+9280)` = 1800 ✓
  - `PT(gross=62762)` = 200 ✓
  - `LocalMart(gross=62762)` = 1500 ✓
  - Full end-to-end sim on DR. THIKANE (Excel row 9): gross=62762, PF=1800, PT=200, LM=1500, Total Ded=3500, Net=59262 — matches Excel exactly.
- Frontend E2E: Edit dialog shows all new fields; Bulk Edit dialog shows 23 checkboxes; input focus preserved on typing.

**Note to user**: Existing employees with `provident_fund=0` in DB will now auto-compute PF via slab (was returning 0 before — this was the June bug). If specific employees should NOT have PF at all, toggle "PF applicable" OFF in their Edit dialog.

**Deferred to next session** (per user's TOP 2 pick):
- Per-employee custom check-in time (10:30 late cutoff override)
- Payroll preview with edit access after HR lock
- PDF/Excel print sheet matching the exact 30-column Excel layout with SGI header

### Iteration 54 (Feb 2026) — Persist-to-Employee-Master + Payable-days basis banner
Reported by user: "deduction of staff quarter and other is not concider all deduction should be concider... ones details are saved after changes it will automatically apply for every month only hr will verify ones and locked it and then payroll will generate... payable days locked according salary will generate not according to present days"

**Root cause**: HR was editing per-month payroll records (staff_quarters, other_deductions, etc.) but those edits weren't propagating back to the employee master. Next month's payroll would revert to the master's original zeros — HR had to re-enter every month.

**Fix**:
- **Backend** `PUT /api/payroll/{id}` accepts an optional `persist_to_master: bool`. When true, the following payroll fields are mirrored back to the employee master: `pay→basic_salary`, `agp`, `da`, `hra`, `cla`, `hod_allowance`, `special_allowance`, `allowance→other_allowance`, `consolidated_salary`, `salary_type`, `pf→provident_fund`, `professional_tax→profession_tax`, `bus_charges→bus`, `staff_quarters→accommodation`, `local_mart_deduction→localmart`, `other_deductions→other_deduction`. Per-month one-offs (arrears, advance, tds, electricity, late_penalty, lop_amount) intentionally stay per-month. Audit-logged separately as `salary_master_update`.
- **Frontend** — Payroll edit dialog adds a **"Also save to Employee Master (auto-apply every month)"** checkbox above the Save button. When ticked, success toast reads *"Payroll updated + N field(s) saved to employee master — will auto-apply next month"*.
- **Frontend** — Payroll edit dialog header now shows a **Basis banner**: `Payable Days X / Working Days Y · Present + Approved Leaves` — explicitly confirms salary uses **payable_days** (not just present_days) from HR's locked monthly approval.

**Verified E2E**:
- Employee starts with `accommodation=0, other_deduction=0` → HR edits June payroll (`staff_quarters=5000, other_deductions=500, persist_to_master=true`) → payroll totals correctly (total_ded=9000, net=52200) AND employee master is updated (`accommodation=5000, other_deduction=500`). Next month's `_compute_payroll_for_employee` will pick these up automatically.

**Note to user (Dnyanada Dongare EMP2112AC4C)**: On production redeploy, edit her June payroll one time — tick "Also save to Employee Master" — and enter her Staff Quarters + Other deduction amounts. From July onwards those values will apply automatically without any re-entry.

### Iteration 55 (Feb 2026) — Per-employee timing override + SGI Statement Excel export + Payroll edit access broadened
Requests: (1) Per-employee 10:30 late check-in cutoff; (2) Payroll preview with edit access after HR lock; (3) PDF/Excel print sheet matching manual template exactly.

**Feature 1 — Per-employee late-cutoff (`late_check_in_after`) + half-day cutoff (`morning_half_day_after`)**
- **Backend models.py**: Added two Optional[str] fields to `Employee` and `EmployeeCreate`. Values are "HH:MM" 24-hour; blank/None means inherit institute default.
- **Backend `attendance.py`**: check-in late detection now reads the employee's `late_check_in_after` first — if set, uses it as the strict cutoff (grace=0). Otherwise falls back to entity's `work_start_time` + `grace_period`. Same for `morning_half_day_after` in the leave-days-of-month calc.
- **Backend `face.py`**: face-checkin flow now applies per-employee overrides for `late_mark_after` and `morning_half_day_after`.
- **Frontend Employees.js**: New "Attendance Overrides" section in Edit dialog with two inputs (HH:MM). Bulk Edit dialog also gets both fields under a new "Attendance Overrides" section.

**Feature 2 — Payroll edit access after HR lock**
- Backend `PUT /api/payroll/{id}` never had a status-based lock (only role-based). Frontend `canApprovePayroll` + `canEditPayroll` now also include `institute_admin` + `branch_admin` so institute-scoped admins can view/edit and download salary statements.
- Payroll Edit dialog already shows the **Basis banner** (payable days / working days) from Iter 54 confirming salary uses payable_days after HR lock.

**Feature 3 — SGI Salary Statement Excel export matching manual template exactly**
- New endpoint `GET /api/payroll/statement/download?entity_id=X&month=YYYY-MM&category=Teaching|Non-Teaching|null`.
- Produces an .xlsx file with the same 32-column layout, super-headers (Monthly CTC | Earned This Month | Deductions), and totals row as the manual template. Trust name, institute name, "TEACHING STAFF SALARY STATEMENT - <MONTH> <YEAR>", MONTHLY DAYS note.
- All columns match: SR NO, NAME, DESIGNATION, PAY, AGP, GROSS BASIC, DA, HRA, CLA, H.O.D. ALLOWANCE, SPECIAL ALLOWANCE, GROSS SALARY (CTC), PRESENT DAYS, prorated BASIC/DA/HRA/CLA/HOD/SPECIAL/ARREARS, GROSS SALARY (Earned), PROVIDENT FUND, PROFESSION TAX, BUS CHARGES, TDS, ADVANCE, STAFF QUARTERS, ELECTRICITY, LOCAL MART DEDUCTION, TOTAL DEDUCTION, NET PAYABLE, SIGNATURE.
- Landscape A4 + fit-to-width, freeze panes at row 8, bordered cells, grey-shaded headers.
- 3 download buttons in Payroll tab: "Statement (Teaching)", "Statement (Non-Teaching)", "Statement (All)".

**Verified E2E**:
- Simulated DR. THIKANE (Teaching, breakdown, 45k+9k) → downloaded Excel matches the manual template exactly: PAY=37400, AGP=9000, GROSS_BASIC=46400, DA=9280, HRA=4640, HOD=800, SPECIAL=1642, GROSS_SALARY=62762, PF=1800, PT=200, LM=1500, TOTAL_DED=3500, **NET=59262** — all fields match Excel cell-for-cell.
- Employee PUT with `late_check_in_after=10:30` → persisted correctly.
- Frontend E2E: Edit dialog shows "Attendance Overrides" section with two HH:MM inputs and helpful hints.

### Iteration 56 (Feb 2026) — Hierarchical geofence lookup + Face-match tolerance override + One-click face reset
Reported by user: (1) "distance not matched" for Pragati Chiknis & Ashwini Chougule (CSE Diploma) from a location where other staff attendance works fine; (2) Franky Desouza's face keeps failing to match despite multiple attempts.

**Diagnosis**:
1. Geofence lookup was direct (`db.geofence_configs.find_one({"entity_id": emp.entity_id})`). Staff mapped to sub-entities (CSE Diploma, ECE Diploma etc.) that don't have their own geofence configs got `None` → skipped the geo-check on preview, but on production a stale/wrong config on the sub-entity was in play. Meanwhile staff mapped to the parent institute worked because their entity_id had a correct geofence.
2. Face-match threshold is a strict 0.5 (tightened post-Iter 60 security incident). Some employees register with poor lighting/angle → their descriptor drifts from the live capture → constant mismatch. No per-employee override existed.

**Fixes**:
- **`helpers/entity_tree.py`** — new `get_ancestor_chain(entity_id)` returns `[self, parent, ..., root]`. New `find_effective_geofence(entity_id)` walks the chain and returns the first geofence config found, annotating `_resolved_from_entity_id` for audit clarity.
- **`routes/face.py`** face-checkin + **`routes/attendance.py`** legacy check-in + check-out — all switched to `find_effective_geofence`. Sub-entities now automatically inherit the parent institute's geofence.
- **`routes/face.py`** verification — reads `employee.face_match_tolerance` and applies it if present, clamped to `[0.5, 0.55]` (max 0.55 to prevent HR from weakening security across the board).
- **`models.py`** — new `Employee.face_match_tolerance: Optional[float]` field.
- **Frontend `Employees.js`** — Edit dialog "Attendance Overrides" section now has a **Face-Match Tolerance** number input (min 0.5, max 0.55, step 0.01) with helper text explaining it's rarely needed.
- **Frontend `Attendance.js`** Face ID Management — added a **Reset** button (amber, `RefreshCw` icon) next to Delete on every approved-face row. Uses `DELETE /face/registration/{employee_id}` (deletes ALL pending+approved for that employee + clears `face_registered` flag). Confirmation dialog + success toast prompts HR to ask the employee to re-register from Settings.

**Verified**:
- Synthetic: created a sub-entity with no geofence + parent has geofence → `find_effective_geofence(sub)` correctly resolves to parent's config (`_resolved_from_entity_id=parent`). ✓
- UI: Face-Match Tolerance field visible in Edit dialog; 4 Reset buttons visible in Face ID Management.

**For Pragati / Ashwini**: After redeploy, their check-ins will inherit the parent institute's geofence — the "distance not matched" error will resolve automatically. (Additionally, HR can confirm the sub-entity has no rogue geofence config or set one explicitly if the sub-entity has a different physical location.)

**For Franky**: After redeploy, HR should (a) go to Attendance → Face ID → click **Reset** next to Franky → (b) ask Franky to re-register from Settings in good lighting → (c) approve. If it STILL fails, HR can go to Employees → Edit Franky → set Face-Match Tolerance to `0.53` (slightly relaxed but still secure).

### Iteration 57 (Jun 2026) — Payable-days payroll basis + Auto-refresh from Master + ESIC + Branch move + Category filter
- **Payable-days calculation (FIX)**: Salary now prorated on `payable_days / month_days` (calendar days). Payable Days = month days − unapproved absences; week-offs, paid holidays & approved paid leaves count as payable (matches manual SGI Excel). Snapshot `payable_days` (incl. paid holidays & late-mark deductions) is now consumed by payroll generate/refresh. New `month_days` field on PayrollRecord.
- **Double-deduction FIX**: LOP is no longer a separate deduction (earnings proration already covers absences) — `lop_amount` = 0 and excluded from total in PUT recompute. Auto late-penalty removed (snapshot payable already deducts late marks); late_penalty is manual-only now.
- **Auto-refresh from Master**: GET /api/payroll?month=... (HR/Admin/Finance roles) auto-recomputes stale records from the CURRENT employee master + locked snapshot (`_refresh_stale_payrolls`). Skips finalized/paid and manually-edited (updated_by) records; preserves per-month one-offs (arrears, advance, electricity, esi). Fixes "June doesn't reflect corrected employee details".
- **ESIC**: manual deduction field (`esi`) — editable in payroll edit dialog (breakdown + consolidated), included in total_deductions, new ESIC column in SGI Statement Excel (33 cols, after Profession Tax).
- **Branch move**: individual (Branch select in Employee Edit dialog, `edit-entity`) + bulk (Move to Branch in Bulk Edit, `bulk-en-entity_id`). Backend syncs `users.entity_id` on move.
- **Teaching/Non-Teaching filter**: `POST /api/payroll/generate-bulk?category=Teaching` (case-insensitive) + Staff Category select in Bulk Generate dialog (`bulk-category-select`). Statement download already had category buttons.
- **Removed 'New User' tab** from Super Admin Panel (users are created via Employee Master); 8 tabs remain.
- Tested: testing_agent iteration_67 (9/10 backend; category-filter edit had been lost to a file-write race, re-applied and re-verified via curl: Teaching→1 generated, Non-Teaching→1 generated). Regression tests: /app/backend/tests/test_iter67_payroll_refresh_esic.py

### Iteration 58 (Jun 2026) — ESIC in Employee Master + ALL master deductions for Consolidated staff
- New `esic` field on Employee master (Add form `esic-input`, Edit dialog `edit-esic`, Bulk Edit). Gated by employees.edit_salary.
- Payroll compute reads ESIC from master (override per-month via payroll edit); persist-to-master maps `esi`→`esic` and `tds`→`tds`.
- **Consolidated staff FIX**: Bus, Staff Quarters, TDS, Electricity, ESIC master deductions now apply to consolidated payroll (previously only PT/Advance/LocalMart/Other) — fixes "staff quarters not visible in payroll deductions". PUT recompute + payroll edit dialog (consolidated) now expose all these fields.
- Auto-refresh re-reads ESIC/TDS/Bus/Quarters from master (arrears/advance/electricity remain per-month one-offs).
- Verified E2E via curl (master esic 112 + accommodation 800 → payroll ded 912; master esic→150 auto-refreshed) + UI screenshot.
- LESSON: NEVER apply parallel search_replace edits to the SAME file (routes/payroll.py) — parallel writes clobber each other and can append duplicated corrupt tail lines. Edit large files sequentially and re-verify with grep after batches.

### Iteration 59 (Jun 2026) — Employee selection for bulk payroll & statement + override persistence fix + half-days
- **Bulk Generate Payroll dialog**: Select-All + per-employee checkboxes (filtered by category); backend `generate-bulk` accepts JSON body `{employee_ids:[...]}`.
- **Salary Statement dialog** (replaces 3 buttons): category select (All/Teaching/Non-Teaching) + Select-All + per-employee checkboxes; backend `statement/download` accepts `employee_ids` csv param.
- **BUG FIX — manual present-day edits disappeared after lock & approve**: two root causes fixed: (1) frontend cleared pending overrides on every refresh (e.g. after toggling a holiday) — now only cleared on month/entity change or after locking; (2) `approve` endpoint rebuilt the snapshot from raw attendance on re-lock, dropping previously saved overrides — now carries forward `has_override` employees from the prior lock (new body overrides win).
- **Half-day (0.5) support**: attendance records with half_day count as 0.5 present in the snapshot; override inputs accept 0.5 steps; float casts through approve → snapshot → payroll (`PayrollRecord.present_days` now float).
- Verified E2E via curl: override 24.5 survived unlock→re-approve; selective bulk generated only chosen employee; statement filtered xlsx 200 OK. UI verified via screenshot.

### Iteration 60 (Jun 2026) — PF for consolidated + Bulk Apply-to-Master + Employee sequence
- **PF for consolidated staff** (office boys): fixed amount from master's Provident Fund field (or payroll override); included in totals + consolidated payroll edit dialog. No auto-slab for consolidated.
- **Bulk Apply-to-Master**: new `POST /api/payroll/persist-to-master?entity_id&month` (body employee_ids optional) + "Apply to Master" button/dialog in Payroll (`apply-master-open`, select-all + checkboxes). Copies the month's payroll values to Employee Master; prorated earnings de-prorated (× month_days/payable) before saving.
- **Employee sequence**: `display_order` field + `PUT /api/employees/reorder`; GET /employees, monthly-approval snapshot AND salary statement rows all sort by display_order (fallback first_name). "Rearrange" dialog in Employees page (`reorder-btn`, up/down arrows, `save-order-btn`).
- Verified E2E via curl (pf 600 in consolidated ded; bus 450 persisted to master; reorder sorts list; statement 200 ordered) + UI screenshots.

### Iteration 61 (Jun 2026) — Leave Policy: bulk leave assign + All Balances view + blank-name fix
- **Bulk leave assignment**: Employee Leaves tab — select employees (checkbox/select-all) → "Assign Leave (n)" → pick category (dynamic from /leaves/types) + count textbox + reason → `POST /api/leaves/balance/bulk-assign` upserts balances (preserves used days) + logs (action bulk_assignment). RBAC hr/admin/super_admin/branch_admin.
- **All Balances tab** (comprehensive view): `GET /api/leaves/balances/all` (entity/department/designation filters, display_order sorting) → matrix table (balance/total per leave type), search + dept + designation filters, per-row Edit (PUT leave-balance), row checkboxes + bulk Delete → `POST /api/leaves/balances/bulk-delete` (optional leave_type; RBAC incl. branch_admin).
- **Blank employee-name fix**: POST /api/leaves backfills employee_name from master when client sends blank; GET /api/leaves backfills + persists names for old blank records.
- Tested: testing_agent iteration_68 — 11/11 backend pytest passed, all frontend flows verified. Regression file: /app/backend/tests/test_iter68_leave_bulk_balances.py

### Iteration 62 (Jun 2026) — iPhone GPS fix + HOD multi-dept/acting + leave delete + profile ribbon
- **iPhone geofence fix**: face-geo-checkin accepts GPS `accuracy`; backend subtracts min(accuracy,150m) from distance before radius check (iOS Safari reports 50-150m uncertainty vs Android ~15m); FaceAttendance uses watchPosition (8s best-fix, early-exit ≤25m) and sends accuracy; clearer 403 message.
- **HOD multi-department**: `_hod_department_names()` in leaves.py — HOD whose hod_id spans multiple departments (Degree+Diploma) sees/approves leaves for all of them; DepartmentMapping HOD picker now lists staff from other departments too.
- **Acting HOD for a period**: PUT/DELETE `/api/departments/{id}/acting-hod` (from/to dates, stores original_hod_id + acting_original_role); GET /departments lazily applies/reverts by date; acting user's role elevated to hod and RESTORED after period (unless HOD elsewhere). UI: per-dept "Acting HOD for a period" dialog + amber active chip with End-now.
- **Leave record deletion**: POST `/api/leaves/bulk-delete` + branch_admin allowed on single DELETE; BOTH restore used balance for approved leaves; Leaves page bulk toolbar has "Delete Selected" (individual trash already existed — user's production predates it).
- **Profile black-ribbon fix**: EmployeeDetail header — negative margin on Avatar only; name no longer overlaps dark banner.
- Tested: testing_agent iteration_69 — 9/9 backend + all frontend flows passed; role-restore fix verified by curl afterwards. Regression: /app/backend/tests/test_iter69_iter_features.py

### Iteration 63 (Jun 2026) — HR partial leave approval + half-day CL + month-end Director signoff
- **HR Partial Approval**: `PUT /api/leaves/{id}/action` accepts `paid_days`; approve dialog (Leaves.js, testids approve-mode-full/approve-mode-partial/paid-days-input/confirm-approve-btn) lets HR approve all days paid OR split paid vs Without-Pay (LOP). Stores `paid_days`/`unpaid_days`/`partial_approval`; only PAID days deducted from leave balance. HR/admin/branch_admin approval is now FINAL for individual leaves (no L3 routing).
- **Half-day Casual Leave**: Apply dialog checkbox → session (morning/afternoon), single date, days=0.5. Model `LeaveRequestCreate.half_day/half_day_session` with validator.
- **Month-End Director Signoff**: locking monthly attendance (monthly_approval.py ~L311) upserts ONE `monthly_leave_signoffs` doc per entity+month (totals: leaves/days/paid/unpaid). `GET /api/leaves/monthly-signoffs` + `PUT /api/leaves/monthly-signoffs/{id}/action` (principal/dean/director/super_admin/admin approve/reject the whole set). Pending signoff cards render at top of Leaves page (testid signoff-approve-{id}).
- **Bug fixes**: missing `import asyncio` in leaves.py (emails silently failed); missing `DialogDescription` import in Leaves.js (crashed whole Leaves page — found by tester iter 70); `employee_id` min_length=1 on LeaveRequestCreate (422 on blank); Apply Leave submit disabled until employee chosen.
- Tested: backend E2E via curl (half-day apply, partial approve 2/3 paid → paid 2.0/unpaid 1.0, lock created signoff, director approved set, cleanup) + testing_agent iteration_70 (frontend 3/3 flows pass).

### Iteration 64 (Jul 2026) — Blank names fix + employee leave visibility + duplicate-leave guard
- **Blank names in HR view**: `getEmployeeName(id, storedName)` in Leaves.js now falls back to the leave's stored `employee_name`, then the id, then 'Unknown Employee' (legacy prod records with empty employee_id no longer render blank rows); null-safe search filter.
- **Employee leave visibility**: GET /api/leaves employee branch matches ALL employee records for the user (case-insensitive email across entities) PLUS the user-doc `employee_id` link — leaves visible even when employee-record email differs from login email.
- **Duplicate leave guard**: POST /api/leaves rejects (400) any overlapping non-rejected request for the same employee/dates; exception: morning + afternoon half-days on the same date allowed.
- Verified via curl (dup 400, overlap 400, AM+PM pass, same-session 400, mismatch-email employee sees leave) + screenshot ('Unknown Employee' and stored-name fallback render correctly). Test data cleaned.

### Iteration 65 (Jul 2026) — Payroll rules overhaul per HR PDF
- **DA % regime**: new master field `da_percentage` — when set, DA = Gross Basic × DA% and HRA = 10% of Gross Basic (auto, inputs disabled); when 0, legacy stored da/hra amounts used.
- **CLA fixed by category**: Teaching ₹800 / Non-Teaching ₹400 (breakdown staff; category containing 'non' → 400).
- **PF**: 12% of (Gross Basic + DA) capped at ₹15,000 wage ceiling with standard rounding (.49↓/.50↑); employer 13% stored as `pf_employer` (hidden from UI/slips). Full-month base (user choice, not prorated).
- **ESIC auto**: new `esic_applicable` flag — 0.75% of gross rounded UP when gross ≤ ₹21,000 (manual esic amount wins); employer 3.25% stored as `esi_employer` (hidden).
- **PT gender-based (Maharashtra)**: Male ≤7500→0 / 7501-10000→175 / >10000→200 (Feb→300); Female ≤25000→0 / >25000→200 (Feb→300); new `is_handicapped` / `is_senior_citizen` master fields → PT NIL.
- **Local Mart now MANUAL only** — auto-slab removed (user choice 1a).
- UI: Add/Edit employee dialogs + Bulk Update get DA %, ESIC auto toggle, Handicap/Senior Citizen checkboxes; Local Mart auto checkbox removed.
- Also fixed: stray duplicated tail lines in payroll.py & Employees.js (file corruption causing IndentationError/webpack error).
- Tested: 15/15 pytest (tests/test_iter65_payroll_pdf_rules.py + test_iter71_payroll_e2e.py) + testing_agent iteration_71 (backend 100%, frontend verified; missing edit-dialog exemption toggles re-added + screenshot verified).

### Iteration 66 (Jul 2026) — Pending Attendance Approvals (early-out / late-in / half-day)
- **Gap fixed**: face check-in/out outside the timing window created `status: pending_approval` records the employee saw as "pending" but NO HR screen/API existed to decide them.
- **Backend** (attendance.py): `GET /api/attendance/pending-approvals` (entity-scoped, employee names + flag reasons) and `POST /api/attendance/{id}/decision` — roles: hr/admin/super_admin/branch_admin/institute_admin. Fully customizable per user spec: Approve → mark as Full Present or Half Day + reason (Movement Allowed / On Duty / custom); Disapprove → LOP (absent) OR deduct Half/Full day from a chosen leave balance (creates an approved regularization leave_request so payroll counts the day paid; balance $inc'd). `hr_decision` audit stored on the record. Also fixed latent missing `log_audit` import in attendance.py.
- **Frontend**: new `components/AttendancePendingApprovals.js` + "Approvals" tab in Attendance page (tab-pending-approvals) with decide dialog (att-decision-approve/reject, mark-as-select, approve-reason-select, deduction-select, leave-type-select, confirm-decision-btn).
- Tested: all 5 decision paths via curl (present, half-day, LOP, 0.5 CL deduct, 1.0 CL deduct — balances & leave docs verified) + UI screenshot. Test data cleaned.

### Iteration 67 (Jul 2026) — Payroll Review Sheet + Lock-before-Download
- **Review Sheet view** (default for staff on Payroll page, toggle Sheet/Records): full salary-statement table on screen — Employee | Monthly CTC (master, DA%-aware) | Earned this month | all Deductions | Net, with TOTAL row, Department & Designation filters. Backend `GET /api/payroll/review-sheet?entity_id&month&department&designation` (rows sorted by display_order + totals + filter option lists + lock status).
- **Sheet Lock**: `GET/POST /api/payroll/sheet-lock` (collection payroll_sheet_locks). HR reviews → Lock Sheet → only THEN the Bank Export & Salary Statement download buttons appear (gated on lock in Payroll.js). Unlock allowed for super_admin/admin/hr/branch_admin.
- **Consistency fix**: statement Excel download CTC block now uses shared `_ctc_components()` (DA% auto DA/HRA, fixed CLA ₹800/₹400, consolidated handling) — matches the on-screen sheet.
- New component: `components/PayrollReviewSheet.js`. Testids: view-mode-sheet/records, sheet-dept-filter, sheet-desig-filter, lock-sheet-btn, unlock-sheet-btn, sheet-locked-badge, sheet-totals-row.
- Tested: curl (review-sheet data/totals/filters, lock/unlock cycle) + interactive screenshot (statement & bank buttons hidden before lock, visible after; locked badge shows).

### Iteration 68 (Jul 2026) — Notifications, Comp-Off validity, Birthday, Approve-dialog balances
- **Leave balance in Approve dialog** (Leaves.js): `approve-balance-panel` shows all balances as chips, highlights applied type, red `insufficient-balance-warning` when balance < requested days. (Tester fixed missing safeJson import.)
- **Comp-Off 1-month validity**: crediting Compensatory Off (single `PUT /employees/{id}/leave-balance` or bulk-assign) records a `comp_off_credits` doc (expires_at = +30d) + notifies employee. Daily job expires overdue credits (deducts balance & total, notifies) and reminds employees 3 days before expiry.
- **Private notification center** (`routes/notifications.py`, `components/NotificationBell.js`): collection `notifications` (employee_id/user_id targeted). Endpoints: GET /notifications, /notifications/unread-count, PUT /notifications/read-all, /{id}/read. Bell in top bar: red unread badge, dropdown, mark-all-read, browser Notification popup, 45s polling. Notices (POST /api/notices) fan out to targeted employees/roles bells. Leave approve/reject pushes '✅ Leave Approved'/'❌ Leave Rejected' notification to the employee.
- **Birthday**: daily job (startup asyncio loop, hourly check, once/day via db.system_jobs) sends 🎂 celebration notification to birthday employees + today's-birthdays reminder to HR/admin/principal/dean users (entity-scoped). Existing popup dialog retained.
- Tested: direct job scripts (expiry deduction 2→1, reminder flags, birthday fan-out) + testing_agent iteration_72 (backend 5/5, frontend 100%: bell badge/dropdown/mark-read, balance panel, notice fan-out, approve notification). Note for tests: Radix DropdownMenu needs element.click() via evaluate in Playwright.

### Iteration 69 (Jul 2026) — Decimal balances, Comp-Off worked-date, Sequence lock
- **Decimal leave balances**: `PUT /employees/{id}/leave-balance` new_total int→float; LeavePolicy.js accepts 0.5 steps everywhere (policy quotas, modify dialog, all-balances edit).
- **Comp-Off worked-on date**: HR crediting Comp-Off gets "Worked on holiday date" field (modify + edit dialogs, `comp_off_date` param) — expiry = worked date + 30 days; credit stores `worked_on`; notification mentions it. New `GET /api/comp-off/credits` (self; HR may pass employee_id). Employee Dashboard leave-balance card shows "Comp-Off Validity" panel (worked date → expiry, red ≤3d, strikethrough expired), testid comp-off-validity-panel.
- **Employee sequence lock + dept/category tools**: saving reorder AUTO-LOCKS (`employee_sequence_locks` per entity); locked reorder returns 409; `GET/POST /api/employee-sequence-lock` (hr/admin/super_admin/branch_admin can lock/unlock — user choice c). Rearrange dialog: lock banner + Unlock button, disabled controls when locked, "Save & Lock Order" label; new quick-sort "Department + Category (Teaching first)"; multi-select "Move to Dept" (drops selection at end of chosen department block).
- LEARNING: parallel search_replace batches on the SAME file can race → tail duplication + lost edits (hit 3x: payroll.py, Employees.js twice). Edit one file sequentially.
- Tested: curl (10.5 accepted, worked-date expiry 07-15→08-14, lock 409, unlock→save→auto-relock) + screenshots (locked dialog UI, unlock flow, employee dashboard CO panel). Test data cleaned.

### Iteration 70 (Jul 2026) — Permission fallback for misconfigured accounts
- Prod report: one employee (Makarand Kulkarni) got 403 "Permission denied: leaves.apply" — root cause class: user account with role not in DEFAULT_ROLES (typo/casing/custom role inactive) resolves to EMPTY permission set.
- Hardened auth.py `get_user_permissions`: role lookup normalized (strip/lower); if the resolved permission set is EMPTY → fall back to baseline "employee" permissions (revoked_permissions still subtracted). 403 message now includes the account's role for self-diagnosis.
- Reproduced with bogus role "Staff Member" (403 before, 200 after fix). Immediate prod workaround (no deploy needed): Admin Panel → fix that user's role to "employee".

### Iteration 71 (Jul 2026) — Access control, additive comp-off, fractional values, self-profile
- **HOD payroll = self-only**: Payroll.js isEmployee now includes hod/principal/dean (My Salary view); backend review-sheet + sheet-lock GET now require payroll.view_all (HOD 403).
- **Employee data isolation**: GET /api/attendance forces self-only for role employee (was leaking entity-wide records); leaves/payroll already self-scoped.
- **Fractional values**: experience_years int→float in models (both), Employees.js inputs step 0.5 parseFloat.
- **Comp-Off ADDITIVE**: `PUT /employees/{id}/leave-balance` now accepts `add_days` (new_total = old + add). LeavePolicy modify dialog shows "Days to ADD (added to current X)" for Compensatory Off instead of replace. Expiry visible to employee on Dashboard (already live).
- **Self-service profile** (`components/MyEmployeeProfile.js` in Settings→Profile): shows full employee record — Official Details READ-ONLY with lock icons (employee_id, department, designation, category, DOJ, etc. → hint to use Request Correction) + editable Personal Details (phone, address, emergency_contact, blood_group, highest_qualification) saved via new `PUT /api/me/employee-profile` (server-side whitelist — dept/desig/category silently ignored). Settings account Department input disabled.
- Tested: curl (comp-off 1.0→1.5 additive, HOD 403 on review-sheet, employee attendance no leak, profile whitelist blocks department) + screenshots (HOD "My Salary" view, employee My Employee Record card).

### Iteration 73 (Jun 2026) — Final verification of additive comp-off + live statutory preview
- **Additive Comp-Off verified**: `PUT /employees/{id}/leave-balance?add_days=` sums with existing total (2+1=3, not overwrite); legacy `new_total=` replace-mode intact for other leave types.
- **Comp-off expiry**: credits carry `expires_at` (worked_on + 30d), retrievable via `GET /api/comp-off/credits`; CompOffValidity renders per-credit expiry (hides gracefully when user has no comp-off).
- **Live statutory preview** (`StatutoryPreview` in Employees.js, testid `statutory-preview`): DA/HRA/CLA/GROSS/PF/PT/ESIC auto-compute live in both Add & Edit dialogs; formulas match backend (PF ceiling 15000×12%, gender PT slabs, ESIC 0.75% ≤21k).
- Tested: testing_agent iteration_73 — backend 6/6, frontend 100% (login, dashboard, live preview DA=15k/GROSS=70800/PF=1800/PT=200/ESIC=0 at Basic=50000, DA%=30). No defects.

### Iteration 74 (Jun 2026) — Recalculate Leave Balances tool (HR data-recovery)
- Prod incident: HR accidentally wiped Casual Leave records for ALL employees while editing one record.
- **New endpoint** `POST /api/leaves/balances/recalculate` (hr/admin/super_admin): body `{leave_type, year, entity_id?, default_total?, employee_ids?, apply}`. Total source priority: employee's leave-policy quota > default_total > existing total (skips + flags if none). Used = Σ approved paid_days (falls back to days; pending/rejected ignored) for the year. Balance = max(total − used, 0). apply=false → preview rows only; apply=true → upserts leave_balances {total, balance, used} + audit log + leave_policy_logs bulk entry.
- **UI** (`components/RecalculateBalances.js`, wired into LeavePolicy → All Balances toolbar, testid `recalc-balances-btn`): dialog with leave-type/year/default-total inputs, Preview table (current bal/total, used, new bal/total, source, amber=changed, red=skipped) and "Apply to N employees" — nothing writes until Apply.
- Tested: curl (preview 74 emps; seeded approved leaves paid_days=2 + days=1 → used=3, balance 9/12; pending ignored; apply wrote correct doc; test data cleaned) + screenshots (dialog preview with 49 employees, 46 will change). Fix must be DEPLOYED for HR to use on production data.
- **Per-employee editable totals** (user follow-up: CL total differs per staff): preview table "New total" is now an inline editable input for EVERY row; edits send `overrides {employee_id: total}` on apply (source shown as "manual", priority: manual > policy > default > existing). Skipped rows (no policy/default) also accept an inline total, un-skipping them; Apply count = non-skipped + overridden-skipped. Tested via curl (override 15 → applied, manual source; skipped row without override stays skipped) + screenshot (inline edit 12→8 shows 8/8 manual, skipped rows show "No policy — enter a total →").
- LEARNING (again): parallel search_replace on the same file dropped one edit — edit a single file sequentially.

### Iteration 75 (Jun 2026) — Comp-off expiry visibility for ALL staff
- User: "employee unable to see expiry date of each comp-off". Reproduced in preview: worked for role=employee but (1) Leaves-page `CompOffValidity` card was gated `isEmployee` only — HOD/principal/dean/teaching roles never saw it; (2) Dashboard panel hid entirely when comp-off balance existed WITHOUT credit docs (comp-offs credited before worked-date tracking).
- Fixes: Leaves.js renders `<CompOffValidity />` unconditionally (component self-hides when user has no comp-off); Dashboard leave-balance card now shows amber note (`comp-off-no-expiry-note`) "X comp-off day(s) but no worked-date on record — ask HR to re-credit with the holiday date" when balance>0 but credits empty.
- Where staff see expiry: Dashboard → Leave Balance card → "Comp-Off Validity" panel; Leaves page → top card "Your Comp-Off Leaves — Expiry Dates".
- Tested: screenshots as employee (dashboard panel + expiry rows + amber fallback note) and as HOD (Leaves card now visible: Worked on 2026-07-26, Expires 2026-08-25). Seed data cleaned. NOTE: production comp-offs credited before this feature have no worked-date → staff see the "ask HR to re-credit" note; HR must re-credit those with the worked date.

### Iteration 76 (Jun 2026) — Per-employee leave delete now cleans comp-off credits
- User asked how to delete/reset a specific leave type for one employee. Existing flow confirmed: Leave Policy → All Balances → tick employee → Delete → pick category. Gap found: deleting a Compensatory Off balance left `comp_off_credits` behind → stale expiry card. `POST /leaves/balances/bulk-delete` now also deletes comp_off_credits when leave_type is comp-off or all-types (both selected and ALL branches).
- Tested via curl: delete Comp-Off only → balance doc gone, credits gone, Casual Leave untouched.

### Iteration 77 (Jun 2026) — Comp-Off Register + Monthly Attendance Report + Salary Visibility
- **Comp-Off Register** (`GET /api/comp-off/register`, LeavePolicy → new "Comp-Off Register" tab, `components/CompOffRegister.js`): HR/Admin see EVERY employee's comp-off credits — worked date, days, credited on, expires on, days left, current balance, status badge (active/expiring_soon≤3d/expired), search + status filter, entity-scoped.
- **Monthly Attendance Report** (`GET /api/attendance/monthly-report?month=YYYY-MM&employee_id=&format=json|excel`, Attendance → new "Monthly Report" tab, `components/MonthlyAttendanceReport.js`): one row per calendar date with in/out/hours + reason when punch missed — "Late Come (X min late)" (vs geofence late_after w/ per-emp override), "Early Out (X min early)" (vs checkout_start), "Punch-Out missed", "On Leave (type — approved)", "Holiday", "Week Off" (Sunday), "Absent", "Upcoming" for future dates. Summary counts + openpyxl Excel download. Employee role force-scoped to self (selector hidden); HR/HOD pick anyone. Attendance tabCount now 10/5/3.
- **Salary Visibility control** (`GET/POST /api/payroll/visibility`, Payroll → new "Visibility" tab for hr/admin/super_admin, `components/PayrollVisibility.js`): per-employee `payroll_visible` flag on employees collection, DEFAULT FALSE (hidden). Enforced in GET /payroll self-view branch (returns []), GET /payroll/history (empty + message), GET /me/payslip-summary (null). UI: per-row Switch + Show All / Hide All + search + visible/hidden counts. IMPORTANT: after deploy, staff see NO salary until HR toggles them ON.
- Tested: testing_agent iteration_74 — backend 9/9, frontend 100% (all flows + role enforcement + Excel + regressions). Seeded test attendance for EMPE294D70E July 2026 kept (att_test_*, lv_test_mar1).
- Minor backlog note from tester: force-password-change dialog re-opens on each route for employees; consider sessionStorage dismissed flag.

### Iteration 78 (Jun 2026) — Present-days 31.5 bug fix + Approved leaves tab
- **Present days > days-in-month (user saw 31.5 for July)**: root cause = duplicate attendance records for the SAME date each counted toward present_days. Fixed with date-dedupe in: `monthly_approval.py _build_snapshot` (per_date max: full day beats half; late_marks/half_days now distinct dates; to_list 40→200), `payroll.py` comprehensive-report att_summary (distinct dates), `attendance.py` analytics (distinct dates). ALSO fixed the SOURCE: `POST /api/attendance` now updates the existing employee+date record instead of inserting a duplicate. No data migration needed — computations dedupe existing prod duplicates automatically.
- **Approved leaves tab** (Leaves.js): new "Approved (N)" tab for non-employee roles — table of all approved leaves (employee, type, dates, days, paid/LOP split, reason) with **Edit** (opens existing Edit Leave Record dialog — HR can fix mistakenly applied/approved leaves, incl. setting status back to pending) and Delete (restores balance). testids: tab-approved-leaves, edit-approved-{id}, delete-approved-{id}.
- Tested: curl (3 dup records on one date → present_days 4.0 not 6; POST /attendance on existing date updates, count stays 3) + screenshots (Approved tab row with 1.5 paid/0.5 LOP, Edit dialog opens). NOTE: GET /leaves?entity_id= does NOT include descendant entities (pre-existing behavior) — leaves show under their own institute in the picker.

### Iteration 79 (Jun 2026) — 31.5 persistence fix, per-staff Comp-Off Register, Decided approvals tab
- **31.5 root cause (deep)**: dedupe fix (iter 78) fixed live computation, but LOCKED monthly snapshots + carried-forward manual overrides still stored 31.5. Fixes: (a) clamp `emp_present = min(emp_present, working_days)` in `_build_snapshot` (kills bad overrides at approve time); (b) NEW `POST /attendance/monthly-approval/{entity}/{month}/recalculate` — rebuilds saved snapshot from live attendance CLEARING all overrides, 409-blocked when payroll exists for the month ("delete payroll first"); (c) "Recalculate" button (ma-recalc-btn) in Monthly Approval UI, disabled when no entity or payroll exists. PRODUCTION STEPS for Sagar's 31.5: deploy → delete July payroll (if any) → Monthly Approval → Recalculate → re-approve → regenerate payroll.
- **Comp-Off Register per-staff** (user spec): register now one row per staff — name, available balance, each credit "Worked date (Xd) → expires date" with status coloring, Total Credited, Taken (approved Compensatory Off leaves, paid_days-aware), Remaining balance/total. Backend groups credits+balances+taken; zero rows filtered out.
- **Decided tab in Attendance Approvals** (user asked for approved tab in ATTENDANCE approvals, not leaves): AttendancePendingApprovals now has Pending(N)/Decided(N) toggle. NEW `GET /attendance/decided-approvals` (records w/ hr_decision, enriched, 300 latest) + `POST /attendance/{id}/revert-decision` (undoes decision: restores deducted leave balance, deletes auto-created leave, record → pending_approval). UI "Re-decide" button reverts then reopens decision dialog.
- Tested: testing_agent iteration_75 — backend 7/7 pytest, frontend 95% (all flows verified; the one minor UX gap — recalc button enabled with All Institutes — fixed post-test by disabling when !entityId).
- Playwright notes for future agents: entity picker options need `[role="option"]` filter; decision modal has 2 'Approve' controls (target last); window.confirm used on Recalculate/Re-decide.

### Iteration 80 (Jun 2026) — Same-day present + half-day-leave double count (the REAL 31.5 cause)
- User clarified: 30/07 Sagar reported 12:55, applied+approved HALF-DAY leave; the day counted 1.0 present AND 0.5 leave = 1.5 → 31.5 payable.
- Fix: new `_leave_fraction_by_date()` in monthly_approval.py — per-date approved PAID-leave fraction (0.5 half/1.0 full); in `_build_snapshot` the attendance contribution per date is capped at `1.0 − leave_fraction` (worked half + half-day leave = exactly 1.0; full leave + present record = leave only). Applies to preview/approve/recalculate.
- Monthly report (attendance.py): a day with both now shows status "Present + Half Day Leave" + reason "counts 0.5 worked + 0.5 leave".
- Tested: curl reproduction (present record 12:55 + approved 0.5 CL on 07-30 → present 4.5 not 5.0, day totals 1.0) + pytest iter75 suite 7/7 passed. PRODUCTION: after deploy, use Monthly Approval → Recalculate (delete July payroll first if generated) — Sagar becomes correct.
- Test data retained on EMPE294D70E: attendance 2026-07-06..09,13(pending),14(pending),30 + leaves lv_test_mar1 (CL 07-10), lv_co_taken1 (CO 07-15), lv_hd_0730 (0.5 CL 07-30), comp-off credits cok_seed_*.

### Iteration 81 (Jun 2026) — Leave Records report + Salary Revision module
- **Leave Records report** (Leaves → "Leave Records" tab replaces plain Approved table, `components/LeaveRecordsReport.js`, `GET /api/leaves/records-report`): columns Employee/Department/Category/Type/Dates/Days/Reason/Status; filters status (default approved)+dept+category+type+month+search; **Print** via `lib/printReport.js` (landscape window.print); Edit/Delete kept for HR.
- **Salary Revision module** (rewrote `pages/SalaryRevision.js` + extended `routes/salary_revision.py`): sidebar page, 3 tabs.
  - Breakdown Staff: per-row Basic increase **%** + AGP increase **₹** (new values preview live), bulk-fill to selected, effective-month, Save → pending_verification.
  - Consolidated Staff: per-row revised salary ₹, bulk % fill, same flow.
  - Verify & Finalize: status filter, bulk checkbox → **Verify** → **Finalize & Lock** (immutable, delete blocked); Print.
  - Endpoints: GET /salary-revisions/staff, POST /bulk, POST /verify, POST /finalize, DELETE /{id} (non-finalized only), all before GET /{revision_id} (route order). Duplicate-guard: one active revision per employee.
  - Effective month: ≤ current → applied to employee master on finalize; future → `apply_due_revisions(month)` hooks in /payroll/generate + /payroll/generate-bulk apply it when that month's payroll runs.
- Tested: testing_agent iteration_76 — backend 12/12 pytest, frontend 90% (all flows; one scoping issue found → FIXED post-test: GET /salary-revisions now uses descendant entity tree like /staff, verified via curl parent-scope query).
- Old individual propose/approve endpoints kept for backward compat (unused by new UI).

### Iteration 82 (Jun 2026) — Excel + sort on 3 reports, Department Sequence in Rearrange
- **Excel download + sort dropdown** added to Leave Records (lr-sort/lr-excel-btn), Comp-Off Register (co-register-sort/co-register-excel-btn) and Salary Revisions list (rev-sort/rev-excel-btn). Backend: `helpers/excel.py` (rows_to_xlsx + apply_sort) with `format=excel&sort=` on /leaves/records-report, /comp-off/register, /salary-revisions. Sorts: name asc/desc, department (+date for leave records & revisions). Client sort mirrors via sortRows in lib/printReport.js (also exports downloadFile).
- **Department Sequence** (Employees → Rearrange dialog): "Dept Sequence" toggle (dept-seq-toggle) opens a panel listing departments with up/down; "Apply Department Sequence" regroups reorderList by that order keeping in-dept relative order; then existing per-row fine-tuning + Save & Lock persists display_order → applies system-wide (lists, payroll sheets, reports). No backend change (reuses /employees/reorder).
- Tested: curl (all 3 xlsx download & parse: 5/6/14 rows, headers correct) + screenshots (Leave Records with sort/Excel/data rows; dept-seq panel renders — dept list empty only when entity has no employees).

### Iteration 83 (Jun 2026) — Super Admin role protection + self-heal
- User accidentally changed the super admin's role to principal ON PRODUCTION. Two fixes:
  1. `PUT /api/users/{id}` (admin.py update_user): 403 "Super Admin role cannot be changed" for any role change away from super_admin.
  2. Startup self-heal (server.py startup_db): if zero users with role super_admin exist, restore owner `sagar.chavan@sginstitute.in` to super_admin + active (logged as SELF-HEAL warning). Production auto-repairs on redeploy (pod restart).
- Tested: simulated demotion → backend restart → role restored (log confirmed); guard returns 403 via curl.

### Iteration 84 (Jun 2026) — Super Admin role change relaxed to last-admin protection
- User feedback: sagar chavan is an employee and shouldn't stay super admin forever. Guard changed: a super_admin CAN demote another super_admin, but demoting the LAST active super_admin is blocked (403 "assign Super Admin to another user first"). Startup self-heal (restores owner when zero supers) kept as disaster recovery.
- Tested via curl: last-super demote blocked; promote inst.admin → demote sagar allowed; reverted to original roles.
- Transfer procedure for user: promote new person to Super Admin → then change sagar's role.

### Iteration 85 (Aug 2026) — SGI Faculty Performance Appraisal (4-part paper form digitised) + multi-institute HR
User uploaded 4 docs (Teaching Form 2024-25, HOD Part, HOD Evaluation Guidelines, Director Part). Digitised as a new module inside Performance → first tab "Faculty Appraisal (SGI)".
- **Backend** `routes/faculty_appraisal.py` (new): collections `fa_cycles`, `fa_forms`.
  - `HOD_PARAMS` = the 24 Part-II parameters with multiplying factors (sum 140 → max 700), each carrying the verbatim HOD Evaluation Guidelines rows/items/notes; `ELIGIBLE_CUTOFF = 420`.
  - Endpoints: GET /api/faculty-appraisal/meta (params + guidelines); cycles CRUD; GET /cycles/{id}/eligible-employees (DOJ cutoff + min-service-months rule → `eligible` flag + reason, descendant-entity aware); POST /cycles/{id}/assign (HR ticks/unticks then assigns); GET /forms (role-scoped: employee=own, hod=dept + own, hr/director=entity subtree); PUT /forms/{id}/save, /submit, /hr-absence, /evaluate, /director-approve, /return; GET /forms/{id}/report.
  - Workflow statuses: pending → submitted → hod_evaluated → approved (plus `returned`).
  - Guards: HOD cannot evaluate own form; a form flagged `is_hod` can be evaluated ONLY by Director (super_admin/principal/director); evaluation rejected unless all 24 parameters are scored; Director must give reasons when differing; staff cannot edit after submit.
- **Frontend** `components/appraisal/`: FacultyAppraisalTab.js (role-aware table + Needs My Action / My Appraisal / All views), CycleManager.js (create cycle + "Set Who Can Fill" eligibility dialog), StaffAppraisalForm.js (Part I A/B — profile, theory/lab course tables, narrative blocks, faculty guardian, books/papers, feedback, strengths/weaknesses, admissions + revenue), EvaluationDialog.js (24 params, live total/700, inline guidelines per parameter, eligibility badge at 420), DirectorApprovalDialog.js (Part III agree/differ + Recommended/Not Recommended), printAppraisal.js (single consolidated A4 print: Part I A, Part I B, Records of Absence, Part II table, Part III, Director final remarks), faConstants.js.
- **Multi-institute HR** ("HR for both institutes is the same"): users can carry `extra_entity_ids`; `helpers/entity_tree.get_user_entity_scope()`; `auth._apply_acting_entity()` honours an `X-Entity-Id` request header when inside the user's scope; GET /api/entities returns the whole scope; global fetch interceptor `lib/entityContext.js` sends the header; Layout institute switcher persists the choice + reloads; UserManagement Edit User dialog gained "Additional Institutes" checkboxes. Also fixed the pre-existing Radix crash in that dialog (`<SelectItem value="">` → `__none__` sentinel).
- Tested: `backend/scripts/test_faculty_appraisal_e2e.py` (full chain + all permission guards) and `test_multi_institute_hr.py` both PASS; testing_agent iterations 77 & 78 (frontend E2E of assign → staff fill/submit → HOD evaluate → Director approve → Print, plus multi-institute switch) — all review items green after 2 fixes (descendant scoping on eligible-employees, UserManagement Select crash).
- Director = existing super_admin / principal roles (user's choice); Records of Absence typed manually by HR.

### Iteration 86 (Aug 2026) — Face register / attendance "camera opens but nothing happens" (PRODUCTION) + Comp-Off Register filters
Reported on PRODUCTION: several staff could not register a face or mark attendance — only the camera box + oval circle, no message (Android Chrome & iPhone Safari).
**Root causes found (all fixed in `components/FaceAttendance.js`):**
1. **TensorFlow.js backend never initialised** — model loading died with "Backend 'undefined' has not yet been initialized" on devices where WebGL is unavailable/blacklisted (older Android, iOS Low-Power/Lockdown). Reproduced in the headless browser. Fix: `initTfBackend()` explicitly selects `webgl` → falls back to `cpu` (the wasm tier was removed: those binaries are not hosted, it only wasted seconds and logged errors), and the active backend is surfaced in the diagnostics line.
2. **The scan loop could die permanently** — `detectLoop` returned early (without rescheduling) whenever the video reported `paused`, which mobile browsers do routinely. Replaced with a self-healing `schedule()`/`tick()` pair driven by `tickRef`: it re-plays a paused video, waits for `videoWidth`, always reschedules, and escalates to a high-sensitivity pass (320 @ 0.25) after ~3s without a face. Verified: counter resumed 4s after `video.pause()`.
3. **Dead end with no manual option** — the register button was disabled until a face was detected and check-in mode had NO manual button at all. Now a manual capture button is always rendered and enables ~3s after the camera starts ("Capture Anyway" / "Try Anyway" → "Mark Attendance Now"), and `handleCapture` runs progressive passes (320@0.4 → 416@0.25 → 512@0.15) so a weak camera still yields a descriptor. Verified end-to-end: a face the live scan missed was still captured and registered.
4. **Mobile layout clipped the messages** — `/attendance` and `/settings` overflowed to 744/751px inside a 390px viewport, pushing the status text, diagnostics and half of the action button off-screen (this alone reproduced "only camera and circle, no message"). Fix: `min-w-0` + `overflow-x-hidden` on the Layout main/content wrappers and `w-max` TabsList inside a `max-w-full overflow-x-auto` wrapper on both pages. Verified scrollWidth === clientWidth at 360/390/412px, desktop unchanged.
5. Model failure now shows an explicit error panel with a **Try Again** button (`face-model-error` / `face-model-retry`) instead of an endless spinner; trouble-overlay buttons made legible (white bg / dark text); `sw.js` bumped to v3 and hardened so an HTML fallback can never be cached or served as a `/models/*` file; a diagnostics line + **Copy details** button lets a stuck staff member send HR the exact reason; readiness GPS pill no longer contradicts the acquired-location badge.
**Comp-Off Register**: new **Department filter** and a **sort dropdown defaulting to "Employee list order"** (uses the saved `display_order` from Employees → Rearrange, then department, then name). Backend `GET /api/comp-off/register` gained a `department` param, returns `display_order`, defaults to `sort=employee_list`; `helpers/excel.apply_sort()` and `lib/printReport.sortRows()` both learned the `employee_list` key; Excel export honours the department + sort.
- Tested: testing_agent iteration_79 (5/6 items PASS, model-error branch not triggerable because the service worker serves `/models/*` and bypasses Playwright routing) + manual verification of the fixes above. Requires a **redeploy** to reach production.

**Iteration 86b (Aug 2026) — follow-up from the user's production screenshots.** The phone showed a clear, well-lit, close-up face with a live camera yet a permanent "Face Not Found", and the old build's "Capture & Register" stayed disabled with no manual option in check-in mode. Two further recovery layers were added to `FaceAttendance.js`:
- **Automatic CPU fallback while scanning**: some mobile GPUs return a working WebGL context but garbage from float-texture readback, so detection silently never succeeds. After ~8s of scanning with zero detections the component disposes the nets, switches TF.js to the `cpu` backend, reloads the models and continues ("Switched the face scanner to compatibility mode for your device"). The same fallback runs as a last resort inside `handleCapture`.
- **Zoom-out (letterbox) pass**: a face held very close fills the frame and can be missed by the tiny detector. After ~5s the live scan switches to a zoomed-out copy of the frame, and two of the four capture passes use it (416@0.25 and 512@0.15). Verified in a 390px mobile viewport with a deliberately close-up face: detected at 0.98 confidence and registered successfully.

### Iteration 87 (Aug 2026) — Comp-off numbers not matching + HR seeing "0 / 2 INSUFFICIENT" (PRODUCTION)
Reported: only for **Compensatory Off**, the register's Total / Taken / Balance disagreed (3 credits, taken 2, balance 0 of 2) and HR could not approve a comp-off request even though live credits existed.
**Root cause:** two independent stores. `comp_off_credits` recorded credits but never recorded consumption, while the visible balance lived in `leave_balances` and was maintained by blind arithmetic (`$inc used/balance` on approval) — and the nightly expiry job decremented BOTH `balance` and `total`, so an expiring credit could eat days that had already been taken. The two drifted permanently and no screen agreed with another.
**Fix — `comp_off_credits` is now a ledger and `leave_balances` is only a projection** (`helpers/comp_off.py`):
- each credit carries `days` + `consumed`; approval consumes FIFO by earliest expiry (`consume`), rejection/deletion/day-edits give days back (`release`), and only the UNCONSUMED part of a credit can lapse.
- `sync_balance()` rewrites the projection: `total = credited - lapsed`, `used = consumed`, `balance = available`, so `credited == taken + lapsed + balance` always closes.
- **Self-healing**: if the ledger records fewer consumed days than the approved comp-off leaves show, `rebuild_from_leaves()` re-derives consumption (preferring the credit whose validity window covers the leave date). This runs on the first read of `GET /api/leaves/balance/{id}` and `GET /api/me/leave-balance`, so production repairs itself without any manual step.
- **Bootstrap guard**: comp-off balances granted by older paths with no backing credit are adopted into the ledger as a single non-expiring credit carrying `baseline_consumed` (found by the testing agent — without it the projection wiped 10-day balances for 22 staff). `scripts/migrate_comp_off_ledger.py` adopted them and restored the one row that had been zeroed.
- New `POST /api/comp-off/resync` (HR/Admin, whole entity or one employee) behind a **Recalculate** button; the register now returns `lapsed_days`, `ledger_taken`, `in_sync` and per-credit `used_days` / `remaining_days` / `status` (active | expiring_soon | used | expired), shows a drift warning banner, a new **Lapsed** column, and marks each credit "taken 1d · 1d left · Fully used / Lapsed / No expiry set". Employee-side comp-off cards (Dashboard + Leaves) use the same numbers.
- Tested: `scripts/test_comp_off_ledger.py` (repro of the exact reported shape → credited 3 / taken 2 / lapsed 0 / **balance 1**, HR balance endpoint 1 of 3, expiry no longer double-penalises, release works), auto-heal-on-read and migrated-balance-stability checks, plus testing_agent iteration_80 (13/13 pytest cases). Needs a **redeploy**.

## 3rd Party Integrations
- ReportLab (PDF), Resend (Email/OTP), face-api.js (TensorFlow.js, client-side), ESSL/ZKTeco (pyzk - legacy, no UI)


### Iteration 81 (Aug 20, 2026) — Face-verification exemption (GPS-only attendance) + Danger-Zone confirmation
**User request**: staff whose phones never detect a face (Pankaj Jadhav, Pratik Koli) were fully blocked from attendance. User's chosen fix: "no face verification compulsory".
1. **HR manual face registration override finalised** (`Attendance` -> Face ID tab): search staff (`hr-face-staff-search`) -> pick (`hr-face-pick-{id}`) -> `FaceRegistrationPanel isHR` captures + auto-approves from the office device. Was code-complete but untested from the previous fork; now verified.
2. **NEW — per-employee face exemption** (`backend/routes/face.py`):
   - `PUT /api/face/exemption/{employee_id}` `{exempt, reason}` (HR roles, subtree-scoped via `_assert_face_target_in_scope`) sets `employees.face_exempt`, audit-logged.
   - `GET /api/face/exemptions` — list of exempt staff (entity-scoped for institute/branch admin).
   - `GET /api/face/my-exemption` — the logged-in employee's flag.
   - `GET /api/face/status/{id}` now returns `face_exempt` + `face_exempt_reason`.
   - `FaceVerifyRequest.descriptor` is now Optional. `face_geo_check_in` skips ALL face checks for exempt employees and delegates to the new shared helper `_finalize_geo_attendance(...)`. Records are written with `attendance_type='geo_only'`, `face_verified=false`, `face_exempt=true`. Non-exempt callers without a descriptor get **400 "Face data missing"** (security boundary preserved).
3. **Frontend**: `FaceGeoCheckIn` fetches `/api/face/my-exemption` on mount; exempt users see `face-exempt-notice` and their check-in goes straight from GPS to submit — the camera step is never mounted. HR toggles the flag from the Face ID tab (`hr-face-exempt-btn`, list card `face-exemption-list`, `hr-face-unexempt-{id}`) behind an AlertDialog (`face-exempt-confirm-dialog`).
4. **Bug fixes from testing (iter 81 report)**: falsy-zero distance (`if distance is not None`) so 0m is no longer dropped; `fetchStatus(silent)` keeps the "Attendance Marked!" success screen mounted after check-in; `window.confirm` replaced with AlertDialog (native confirm froze the renderer while face-api models were initialising); FaceGeoCheckIn warms up a GPS reading on mount so readiness chips are accurate.
5. **NEW — Danger-Zone confirmation** (`frontend/src/components/ConfirmByTyping.js`): `/users` now requires typing the user's exact name before a **role change** or a **deactivation**. Test ids: `confirm-by-typing-dialog` / `-input` / `-submit` / `-cancel`.
6. **Data fix**: `inst.admin@sginstitute.in` role had drifted to `admin` (bypassing subtree scope checks); restored to `branch_admin`.
7. **Testing**: 31/31 pytest in `/app/backend/tests/test_iter81_face_exemption.py`; frontend flows verified via Playwright (HR exempt toggle, exempt employee GPS-only check-in with no camera step, danger-zone dialogs for both deactivate and role change).

## Backlog (post Iter 81)
- (P1) Backup-before-wipe: force an Excel download before "Clear All Leaves" / bulk delete
- (P1) Refactor Leaves.js (~1500 lines), Employees.js (~2000), payroll.py (~2200)
- (P1) Integrate with CBCS for subject and credit-hour tracking
- (P2) Multi-angle (3 capture) face registration to relax match strictness
- (P2) Salary budget forecasting; Policy Comparison view for HR

### Iteration 82 (Aug 21, 2026) — Full employee master export
- **NEW `GET /api/employees/full-export`** (`routes/employees.py`, registered before `/employees/{employee_id}`): one Excel sheet, one row per employee, containing EVERY stored field — personal, contact, IDs, address, entity/branch (+ resolved entity name), employment, salary/CTC breakup, all deductions, bank, leave policy (+ resolved name), face/biometric flags, status, timestamps — plus linked **user-account** columns (account exists, role, active, last login, must-change-password, custom-permission count). Columns are a curated order followed by any extra keys found on the documents, so newly added fields appear automatically. Nested lists/dicts (qualifications, employment history, documents) are flattened to readable text. Secrets/blobs (`password_hash`, `profile_picture`, face descriptors) are excluded. Filters: `entity_id` + `include_descendants`, `department`, `category`, `appointment_type`, `status=active|inactive|all`. Audit-logged as `employee_full_export`. **HR / Admin / Super Admin only** (403 for HOD, employee, others).
- **Frontend**: "Download All Data" button on `/employees` (`data-testid="export-full-btn"`, HR/Admin/Super-Admin only) — honours the selected institute and the category filter, includes inactive staff.
- **Bug fix** `helpers/excel.py` — `rows_to_xlsx` built column letters with `chr(65+i)` and crashed ("'A[' is not a valid column name") beyond 52 columns; now uses `openpyxl.utils.get_column_letter`. This also hardens every other Excel export in the app.
- **Testing**: verified via curl + a real browser download — 116 employees × 85 columns as super admin, 116 × 84 as HR, 403 for HOD and employee roles.

### Aug 21, 2026 — SaaS conversion blueprint written (NO code changes)
- User wants a multi-tenant SaaS version of this HRMS as a **separate app**, keeping this production
  app and its sensitive data untouched. Chosen isolation model: **separate database per tenant**.
- Platform route (confirmed with support): "Save to GitHub" from this app → create a NEW Emergent app →
  pull from that GitHub repo. New app gets its own DB, preview and deployment; 50 credits/month for the
  second deployment; secrets must be re-entered; can use a different custom domain.
- Deliverable added: **`/app/memory/SAAS_PLAN.md`** — full blueprint for the new app's agent
  (control-plane DB, `TenantDB` contextvar proxy so the 38 `from database import db` files need no
  changes, tenant resolution + tenant-bound JWT, provisioning/seeding/teardown, platform console,
  plans/limits/billing, onboarding wizard, de-SGI-ification checklist, cross-tenant test suite,
  7-phase plan, SGI migration path).
- **No application code was modified for this request** (explicit user instruction: "do not make any
  modification in this system, create new one").

### Aug 22, 2026 — Staff Appraisal form: full-window + repeatable entries everywhere
- **Full-window form** (`components/appraisal/StaffAppraisalForm.js`): the dialog was `max-w-5xl`; it is now
  a true full-screen sheet (`w-screen h-[100dvh]`, rounded-none) with a **sticky header** and a **sticky
  footer** (Close / Save Draft / Submit always visible) and only the body scrolling. Faculty details grid
  widened to 3 columns to use the space.
- **"Add multiple" everywhere**:
  - **Performance as Faculty Guardian** was a single set of 8 fields → now a multi-row table (one row per
    batch/class). Legacy object data auto-converts to a single row (`asRows`).
  - **All 20 narrative blocks** (`TEXT_BLOCKS`) were a single textarea each → new `MultiText` component
    with numbered entries + "Add another entry" + per-entry delete. Legacy string auto-converts (`asList`).
  - **Strengths / Weaknesses** were hard-capped at 3 inputs → new `MultiLine` component, unlimited
    entries with add/delete.
  - Existing tables (theory/lab courses, books, papers, feedback, admissions, revenue) already had Add Row.
- **Print report** (`printAppraisal.js`) updated for the new shapes: `block()` renders arrays as a numbered
  list; faculty guardian renders as a table when it is an array (falls back to the old key/value layout for
  legacy records). Strengths/weaknesses use the same array-aware block.
- Data shape change is stored inside the free-form `part_a` dict — no backend change needed; verified
  save → reload round-trip keeps arrays intact.
- **Test data left in preview**: appraisal cycle "Test Cycle UI" (A.Y. 2025-26) assigned to employee
  `EMPE294D70E` so the new form can be opened without setup.
- **Testing**: browser-verified — dialog measures 1920×1080, all Add buttons present and functional
  (guardian rows, narrative entries, strengths), values persist after save + reopen, per-entry delete works.

### Aug 22, 2026 — Leave "taken vs balance" mismatch: root-caused and fixed + Balance Health Check tool
User report (PRODUCTION): Pranali Nikam / Vandana Shaha show taken ≠ balance; "when a leave is approved it
must deduct automatically — check for everyone". Those staff do not exist in preview, so the fix was made by
auditing every code path that writes `leave_balances` and by adding a reconciliation tool for all staff.

**Root causes found (all fixed in `routes/leaves.py`)**
1. Approval wrote the balance with a bare `update_one` (no upsert) → if the employee had **no balance row**
   for that leave type (i.e. **no leave policy assigned** — 50 such staff exist in preview, likely the real
   production cause), the deduction was **silently lost**.
2. Approval read the day count as `leave["days"]` — records that store the count only in `total_days`
   (bulk/imported leaves) approved with **0 days deducted**. (Found by testing agent iter 82, fixed.)
3. `PUT /leaves/{leave_id}` (HR edit) only adjusted the **comp-off** ledger — for every normal leave type an
   HR edit (approve/un-approve, day change, type change) never touched the balance.
4. `PUT /leaves/bulk-update` re-deducted days for records that were **already approved** (double counting)
   and never restored days when moving out of approved.
5. Delete/bulk-delete restore used `days`, ignoring `paid_days` → over-restored partially approved leaves.
6. Exact-string leave-type matching → 'casual leave' vs 'Casual Leave' missed the row.

**New single source of truth**: `leave_paid_days()`, `norm_type()`, `_find_balance_doc()`, `_policy_quota()`,
`adjust_leave_balance()` — upserts, case/space-insensitive type match, comp-off delegated to
`helpers/comp_off.py`, flags rows it had to auto-create. All four mutation paths now go through it.

**New HR tool — Leave Balance Health Check** (`GET /api/leaves/balances/audit`,
`POST /api/leaves/balances/audit/fix`, UI `components/BalanceAudit.js`, button "Check Mismatches" in
Leave Policy → All Balances): compares every employee × leave type against the sum of approved paid days,
lists the mismatches with recorded vs actual, one-click "Fix All" behind a scope-confirming dialog, skips
comp-off (resync tool) and quota-less rows, audit-logged. Also lists **staff with no leave policy** — the
root cause list HR needs to act on.

**Frontend fix**: `Dashboard.js` leave widget computed `total - used`, showing e.g. "-1.5 of 0" for staff with
no policy — the exact "mismatch" the user saw. Now renders the server's clamped `balance`.

**Also fixed**: `plugins/visual-edits/babel-metadata-plugin.js` line ~937 crashed preview compilation
("Cannot read properties of null (reading 'traverse')") because `ImportDeclaration.parentPath.parentPath` is
null at Program level; now falls back to the Program path.

**Testing**: `/app/backend/tests/test_iter82_leave_balance_audit.py` — 30/30 pass; full UI flow verified
(detect → confirm → fix → re-check clean). Testing agent iteration 82 report: `/app/test_reports/iteration_82.json`.

### Aug 22, 2026 — Comp-off: new validity rule (same date next month) + HR special provision for lapsed comp-off
User request: staff apply for comp-off in time but approval happens after the credit lapses, so it cannot be
counted; add (a) a special provision for HR/Super Admin to approve such a request as it is, and (b) extend the
validity to "actual worked date → same date next month".

1. **Validity rule** (`helpers/comp_off.py::expiry_from`) — expiry = worked date, same date next month,
   INCLUSIVE (15 Jan → 15 Feb; 31 Jan → 28/29 Feb; 20 Dec → 20 Jan). Used by both credit-creation paths in
   `routes/leaves.py` (HR grant + attendance-driven auto credit).
2. **One-time migration** `POST /api/comp-off/redate-expiries` (HR/Super Admin, audit-logged) — re-derives
   every credit's `expires_at` from `worked_on`, stamps `expiry_rule='next_month_same_date'`, **revives**
   credits that lapsed only under the old 30-day window, re-expires the genuinely lapsed and resyncs balances.
   UI: "Fix Validity Dates" button in the Comp-Off Register (`co-register-redate-btn`).
3. **Special provision** — `PUT /api/leaves/{id}/action` accepts `special_provision` + `special_remark`
   (new fields on `LeaveApprovalAction`). Validated **up front**: comp-off only (400 otherwise), HR/Super Admin
   only (403 otherwise), approve action only. `comp_off.consume(..., allow_expired=True)` spends live credits
   first, then EXPIRED ones (marking the credit and the consumption entry `special_provision: True`), and books
   a special-provision credit for any shortfall so the ledger always balances. The leave record stores
   `special_provision`/`_by`/`_at`/`_remark`, the approval history carries "[SPECIAL PROVISION: …]", an
   audit entry `special_provision` is written and the employee is notified.
4. **Drift guard** — a NORMAL comp-off approval with insufficient LIVE credits is now **blocked with 400**
   ("Only X live comp-off day(s) available…use the special provision") instead of approving with a 0-day
   allocation, which used to leave the register permanently out of sync.
5. `adjust_leave_balance()` now takes `leave_id` and passes the real leave id (not the reason string) into the
   comp-off ledger, so consumption entries stay traceable.
6. **UI** (`pages/Leaves.js`): the approve dialog shows an amber "Validity lapsed" panel
   (`comp-off-expired-panel`) with live vs requested vs expired days and the worked/expired date of each
   credit; HR/Super Admin get `special-provision-checkbox` + a **mandatory** `special-provision-remark`;
   comp-off requests now open the dialog even for a HOD so they see the lapsed warning before forwarding; the
   balance panel shows a 0/0 chip for the applied leave type instead of "No leave balances found".

**Testing**: `/app/backend/tests/test_iter83_comp_off_special_provision.py` 24/24 pass (updated for the two
intentional behaviour changes), iter 81+82 suites still 61/61, comp-off register fully in sync, and the
approve-dialog flows verified in the browser. Testing agent report: `/app/test_reports/iteration_83.json`.

### Iteration 85 (Aug 25, 2026) — Multi-angle face registration + camera-freeze fix
1. **Multi-angle enrolment (3 captures).** `FaceCapture` in `register` mode now runs a guided
   3-step flow (Front → Left → Right) with a progress bar and per-step instructions; the camera
   stays open between captures. `POST /api/face/register` accepts `descriptors: [[128], ...]`
   (max 5) + `face_snapshots[]`; legacy single `descriptor` still works. Registration doc stores
   `descriptors[]`, `angles_captured`, and keeps `descriptor` = first vector for backward compat.
2. **Matching accepts the closest angle.** `_face_geo_check_in` computes `min(euclidean)` over all
   stored angles, so a haircut / head tilt / lighting change no longer causes false mismatch.
   Impersonation guard unchanged (random face still 403). Descriptor cache now holds one matrix
   ROW per angle (`ids` maps row → employee_id); diagnostics report `descriptor_cache_vectors`.
3. **Camera freeze fix (reported on phones: "preview freezes, outline never turns green").**
   - Detection now runs on a single REUSED offscreen canvas pre-scaled to ≤320-360px instead of the
     raw `<video>` element (no per-frame canvas allocation, far smaller tensors).
   - Adaptive scheduling: next scan is delayed by at least the previous scan duration
     (180-900ms) so the browser can repaint — main-thread starvation was the freeze cause.
   - Frozen-track watchdog: if `video.currentTime` stops advancing, `play()` is retried and then
     the stream is torn down and re-acquired (`restartCamera`). New "Camera preview stopped
     responding" overlay + a persistent "Restart camera" button and one in the trouble overlay.
4. **Testing**: backend verified via live API — 3-angle register (200, `angles: 3`), check-in with
   the 3rd angle succeeds (200), random descriptor rejected (403), legacy single descriptor still
   accepted. Frontend verified: register panel renders the 3-step guide, camera opens, compiles clean.
   NOT verifiable headlessly: completing all 3 real face captures (no real face in a headless camera).

## Upcoming Tasks (post Iter 85)
- (P2) Data-wipe guard: force an Excel backup download before "Clear All Leaves" / bulk delete
- (P1) Refactor `Leaves.js` (~1500), `Employees.js` (~2000), `payroll.py` (~2200)
- (P1) CBCS integration for subject / credit-hour tracking
- (P2) Salary budget forecasting; Policy Comparison view for HR

### Iteration 86 (Aug 25, 2026) — Principal/Director leave visibility restored (production bug)
Reported: `director@sginstitute.in` (role `principal`, SGI) suddenly saw NO leaves — neither the
All-Leaves list nor anything to approve. Three root causes, all fixed in `routes/leaves.py`:
1. **HR approval was hard-coded as FINAL** (`ORG POLICY` block) — HOD → HR closed the request, so
   nothing ever reached L3 and the Principal's queue was permanently empty. Now HR approval forwards
   to the next configured level **when an active approver exists** for it (`_entity_has_active_approver`
   checks the entity + its ancestors); if no Principal/Dean/Director exists, HR stays final (regression-safe).
2. **Exact entity match hid everything.** Principal/dean/director are now scoped with
   `_institute_scope()` = entity subtree (institute + all branches) matched on
   `entity_id IN subtree OR employee_id IN subtree-employees`, so leave rows whose denormalised
   `entity_id` drifted (staff moved between branches) still appear. Applied to `GET /leaves`,
   `GET /leaves/analytics` and `GET /leaves/my-approvals`.
3. **Approval level resolution ignored the entity's configured flow.** `_resolve_user_approval_level()`
   now reads the entity's `approval_hierarchies` doc (fallback = campus default) for both
   `/leaves?pending_approval=true` and `/leaves/my-approvals`. `director` added to
   `DEFAULT_LEAVE_APPROVAL_HIERARCHY["L3"]` and to `ROLE_CAN_APPROVE` in `Leaves.js`;
   `principal` role gained `leaves.approve_l3` + `leaves.reject` in config.
**Testing (live API, preview)**: seeded a principal + HOD→HR→Principal hierarchy →
principal sees both test leaves incl. the drifted-entity row; HR approve → `pending_l3`;
principal appears in `my-approvals` and gives final approval → `approved` (history: hr, principal).
Regression: with no active principal, HR approve → `approved` directly. Test data cleaned up.
NOTE: leaves already closed by HR before this fix stay `approved` — only new ones route upward.

### Iteration 87 (Sep 3, 2026) — Principal/Director: only Approve or Reject
Requirement: HR already verifies everything, so the final authority must get exactly two
choices for EVERY leave type — no eligibility panel, no partial-pay split, no comp-off
validity/special-provision prompt.
- **Backend (`process_leave_action`)**: when the actor is `principal`/`dean`/`director`,
  `paid_days` and `special_provision` are forced off (always full-day approval), and a
  compensatory-off approval consumes credits with `allow_expired=True` — a lapsed comp-off is
  granted as-is and deducted from that leave type. Rejection now REQUIRES a reason (400 otherwise).
- **Rejection fan-out**: the staff member gets a bell notification with the reason + "you may apply
  again", and every active HR/admin of that entity gets one too, so HR can re-apply on their behalf.
  (Rejected rows never block a fresh application — the overlap guard ignores `rejected`.)
- **Frontend (`Leaves.js`)**: `isFinalAuthority` renders a minimal approve dialog (summary +
  Approve/Cancel only). New reject dialog (`reject-remark-input`, `confirm-reject-btn`) collects the
  reason — mandatory for the final authority, optional for HOD/HR. Toast wording fixed ("rejected").
- **Testing (live API + UI, preview)**: principal approving a LAPSED comp-off → 200 and the expired
  credit consumed 1.0 day (partial `paid_days` ignored); reject with empty reason → 400; with reason
  → 200, reason stored, 1 staff + 2 HR notifications; HR re-apply for the same date → 200.
  UI verified: approve dialog shows only Approve/Cancel (no balance panel, no partial option, no
  comp-off panel); reject dialog blocks an empty reason. Test data cleaned up.

### Iteration 87b (Sep 3, 2026) — Deployment hardening (pre-completion lint blockers)
- **Profile photos moved to Emergent object storage** (`backend/helpers/objstore.py`).
  `POST /api/employees/{id}/photo` and `POST /api/users/me/photo` now upload to
  `sgi-hrms/photos/...` and store `photo_storage_path` + `photo_content_type` on the record;
  the GET routes stream from object storage with a legacy pod-disk fallback for older files.
  Pod-local writes are gone — photos survive a redeploy now (they did NOT before).
  `EMERGENT_LLM_KEY` added to `backend/.env` (used to mint the storage key).
- **Star imports removed** from all 16 route modules (`from config import *` / `from models import *`
  replaced with explicit imports). This surfaced a REAL latent bug: `routes/payroll.py` used
  `SimpleDocTemplate / A4 / colors / Paragraph / Table / TableStyle / getSampleStyleSheet` without
  importing them — the two salary-slip PDF builders would have raised NameError. Now imported.
- **Route shadowing fixed**: `GET /api/employees/exits` and `GET /api/notices/unread-count` were
  defined AFTER `/{employee_id}` / `/{notice_id}` and were being swallowed by them. Both literal
  routes are now registered first.
- **Smoke tested**: 16 endpoints across employees / leaves / payroll / attendance / notices /
  documents / performance / reports / recruitment / data-integrity / dashboard all 200, plus a
  photo upload → download round-trip through object storage (200, image/png).

### Iteration 88 (Sep 3, 2026) — HOD appraisal evaluation locks on submit
Requirement: once the HOD submits the Part II evaluation it must be locked and cannot be
changed or reverted without the Principal's / Super Admin's consent.
- `PUT /faculty-appraisal/forms/{id}/evaluate` now stamps `evaluation_locked / _at / _by` and
  refuses any re-scoring while locked (403 with the unlock instruction). Previously a HOD could
  re-score a form in `hod_evaluated` state freely.
- `PUT /faculty-appraisal/forms/{id}/return` (revert to staff) is blocked for HOD/HR while the
  form is locked; the Principal/Director/Super Admin can still return it (which clears the lock).
- NEW `PUT /faculty-appraisal/forms/{id}/unlock-evaluation` — Principal / Director / Super Admin
  only, requires a written reason, sets status back to `submitted`, clears the lock and appends to
  `unlock_history` (reason, who, role, timestamp, previous total) for audit.
- Frontend `FacultyAppraisalTab.js`: "Locked" chip in the Stage column, "Reopened by X" chip after
  an unlock, Unlock button (`btn-unlock-{form_id}`) + reason dialog (`unlock-dialog`,
  `unlock-reason-input`, `unlock-confirm`) for the Principal, and the Return button is hidden from
  HOD/HR on locked forms. `EvaluationDialog.js` shows a locked banner (`eval-locked-note`).
- **Testing (live API + UI)**: HOD submit → 200 + locked; HOD re-score → 403; HOD return → 403;
  HOD unlock → 403; Principal unlock without reason → 400; with reason → 200 (status back to
  submitted, unlock_history=1); HOD re-scores → 200 and locks again; Principal return → 200 and
  lock cleared. UI: locked chip + Unlock button visible to the Principal, empty reason blocked.

### Iteration 89 (Sep 7, 2026) — 5-item batch (payroll names, bulk approvals, status report, payroll filter, diploma appraisal)
1. **Full staff name everywhere in payroll.** New `backend/helpers/names.py::full_name()` (first +
   middle + last) replaces every `first_name + last_name` construction in `routes/payroll.py`,
   `routes/salary_revision.py` and `helpers/pdf.py` (slip PDF, Form 16, statements, review sheet,
   bank export, custom reports); projections now include `middle_name`. Frontend twin:
   `frontend/src/lib/fullName.js`, applied in `Payroll.js`, `Leaves.js`, `MonthlyAttendanceReport.js`,
   `ComprehensiveAttendanceReport.js`. Middle names were silently dropped before.
2. **Bulk approve / reject in the Approvals tab.** NEW `POST /api/leaves/bulk-action`
   `{leave_ids[], action, comment}` — loops through the normal single-leave logic (hierarchy,
   balance deduction, notifications untouched), max 200 per call, rejection reason mandatory,
   returns `processed` + per-leave `failed[]`. UI: per-leave-type "select all" chips
   (`bulk-type-{type}`), checkboxes (`bulk-check-{id}`), `bulk-approve-btn`, `bulk-reject-btn`
   with a common-reason dialog (`bulk-reject-dialog`).
3. **Monthly Status Report (Basic Work Duration)** — NEW `GET /api/attendance/status-report`
   (`month`, `entity_id`, `department`, `category`, `format=json|excel`). Department-wise matrix:
   per employee 4 rows (Status / InTime / OutTime / Total) across days 1-31 + Company / date range /
   Printed On header, exactly like the biometric machine printout. Codes: P, A, WO, HO, L, HD;
   Total as H:MM from `work_hours`. HODs are auto-scoped to the departments they head.
   Frontend: `components/MonthlyStatusReport.js` (on-screen bordered grid + landscape print window
   + Excel download), new "Status Report" tab in Attendance (HOD and above).
4. **Post-finalize payroll download filter** — `GET /api/payroll/statement/download` accepts
   `departments=` (comma separated) alongside the existing `category` (Teaching / Non-Teaching) and
   `employee_ids`. The download dialog (visible once the sheet is locked/finalised) now has a
   Department picker (`stmt-department-select`) and the filename records the department.
5. **Diploma appraisal forms invisible to CSE / Electrical / Electronics HODs — FIXED.**
   `fa_list_forms` matched only the HOD's single `department` string, exactly, within their own
   institute. New `_hod_scope()` collects every department mapped to them in `db.departments`
   (`hod_id` = user_id / employee_id / email — this is how Department Mapping stores it) plus those
   departments' institutes, and matches names case- and whitespace-insensitively.
**Testing (live API)**: review sheet shows "Kiran Mahadev Patil"; status report JSON returns
P/A/WO with InTime 10:08, OutTime 17:35, Total 7:27 and a 26KB Excel; HOD call returns both of their
departments; bulk approve 2 → 200, reject without reason → 400, with reason → 200; statement
download with `departments=CSE` → 200, unknown dept → 404, Teaching+CSE → 200; a diploma form
named " computer science engineering (diploma) " in another institute is now visible to the CSE HOD.
**UI verified**: status report renders in the attached layout; bulk bar selects 2 Casual Leaves,
approves them and blocks an empty rejection reason.

### Iteration 90 (Sep 7, 2026) — Bulk decide in the Attendance Approvals tab
- Refactored the single-record logic into `_apply_attendance_decision(attendance_id, body, user)`;
  `POST /api/attendance/{id}/decision` is now a thin wrapper over it.
- NEW `POST /api/attendance/bulk-decision` `{attendance_ids[], decision, mark_as | deduction,
  leave_type, reason}` — max 300 per call, reason mandatory when disapproving, returns
  `processed` + per-record `failed[]` (e.g. "This record is not pending approval"). Leave creation,
  balance deduction and audit logging behave exactly as the single decision.
- Frontend `AttendancePendingApprovals.js`: checkbox column (`att-bulk-check-{id}`), "select all
  flagged as <flag>" chips (`att-bulk-flag-*`), Select all, live count (`att-bulk-count`),
  Approve/Disapprove Selected buttons and a shared decision dialog (`att-bulk-dialog`:
  mark-as / deduction / leave type / reason).
- Also switched attendance employee names to `full_name()` (middle names were dropped here too).
- **Testing**: bulk approve 2 → 200; disapprove without reason → 400; disapprove 2 with half-day
  leave → 200 (records set to present + hr_half_day, 2 regularization leaves created); re-deciding
  an already decided record returns it in `failed[]`. UI: select-all → "5 selected" → Approve
  Selected → dialog → all rows cleared from Pending.

### Iteration 91 (Sep 22, 2026) — Correct "Used" leave days (allotted stays locked)
Reported: Pratik Swami took 4 Casual Leaves but the system showed 4.5 used.
- NEW `GET /api/leaves/balance/{employee_id}/used-breakdown?leave_type=&year=all` — returns
  allotted, stored used, the system-computed used (sum of `leave_paid_days` over approved records),
  the difference and every contributing record (dates, days, paid_days, half-day flag). In the test
  case the 0.5 came from one half-day record, which is now visible to HR.
- NEW `PUT /api/leaves/balance/{employee_id}/used` `{leave_type, used, reason}` — HR/Admin/Super
  Admin. Sets ONLY `used`; `total` (allotted) is never touched; `balance = max(total - used, 0)`.
  Validations: reason mandatory, used >= 0, used <= allotted. Writes a `leave_balance_logs` entry
  (`action: used_correction`, old/new used, total, new balance, reason, who) + audit log. Comp-off
  is allowed per user's instruction but returns a warning that a ledger resync will overwrite it.
- Frontend `components/UsedDaysDialog.js`: Leave Policy select, Allotted (locked), Used (editable,
  0.5 steps), live Balance, "System counted X from N records" box with a one-tap **Use this** and an
  expandable record list, mandatory reason. Mounted in BOTH places as requested:
  new **Leave Policy → Correct Used Days** tab (`tab-used-days`: columns Leave Policy | Staff Name |
  Allotted | Used | Balance | Actions, with search + policy filter) and an inline **Used** button on
  every row of the All Balances table (`bal-used-{employee_id}`).
- Also switched the remaining leave-module name constructions to `full_name()` (middle names).
- **Testing**: breakdown returned 4 full + 1 half = 4.5 with all 5 records; setting used=4 →
  balance 8 of 12 with allotted unchanged; missing reason → 400; used > allotted → 400; negative →
  400; audit log written. UI verified end to end (12 locked / 4.5 → 4 / balance 8, reason enforced,
  record list showing the half-day). Regression: balances/all, audit, leaves, my-approvals,
  analytics all 200 and names now include middle names.

### Iteration 92 (Sep 25, 2026) — "Leave Without Pay (LWP)" approval option
Requirement: while approving a leave, allow marking it LWP — deduct the day from the monthly
attendance / payable days only, never from the leave balance, and show it as LWP so net payable
days reduce accordingly.
- `LeaveApprovalAction` gained `lwp: bool = False`. In `process_leave_action`, when `lwp` is set the
  approval stores `paid_days = 0`, `unpaid_days = total`, `lwp = True`, appends
  "[LEAVE WITHOUT PAY — … leave balance NOT deducted]" to the approval history and **skips all
  balance / comp-off deduction**. Works for HR/HOD and for the Principal (whose `paid_days` and
  `special_provision` are still forced off).
- `payroll._count_approved_leave_days` now skips `lwp` records and caps every other record by its
  `paid_days`, so unpaid days no longer inflate payable days. New `payroll._count_lwp_days()`.
- `monthly_approval._build_snapshot` adds `lwp_days` per employee (display only — already excluded
  from `payable_days = present + paid_leave + paid_holidays − late_deduction`).
- Monthly Status Report: new **LWP** day code + legend entry + per-employee LWP count (screen,
  print and Excel).
- Frontend: third radio "Mark as Leave Without Pay (LWP)" in the standard approve dialog
  (`approve-mode-lwp`), an LWP checkbox in the Principal's simple dialog (`final-lwp-checkbox`,
  button becomes "Approve as LWP"), red **LWP** chip on leave rows, and an **LWP** column in the
  Monthly Attendance Approval table (`lwp-days-{employee_id}`).
- **Testing (live API)**: employee with CL 12/used 2, two 1-day leaves in May 2026, present all
  other days. LWP approval → balance untouched (used stays 2.0), record `lwp: True, paid_days 0,
  unpaid_days 1`; normal approval → used 3.0. Payroll counters: 1 paid leave day, 1 LWP day.
  Monthly snapshot: working 31, present 29, paid leave 1, **LWP 1, payable 30** (salary prorated
  30/31). Status report row shows `['P','LWP','L','P']` with `summary.lwp = 1` and the legend entry.
  Principal approving with `lwp: true` → 200 and no balance deduction. UI verified: the LWP radio
  renders in the approve dialog with the explanatory note.

### Iteration 93 (Oct 7, 2026) — 0.5-day mismatch explained, monthly-approval decomposition, leave-allotment table
Reported: "Avinash Patil (ITI) — Monthly Report tab shows 23 days present but Monthly Approval shows
22.5, so 0.5 day missing" + decomposition/week-off/holiday separation + mismatch notification +
"leave policy edits are not reflecting".
1. **Root cause of 23 vs 22.5**: when a staff member works a day that ALSO has an approved HALF-DAY
   leave, `_leave_fraction_by_date` caps attendance to 0.5 and the other 0.5 is counted as approved
   leave — payable days stay correct (23) but the Present column reads 22.5 and nothing explained it.
   A real inconsistency was also fixed: `payroll._count_approved_leave_days` detected half-days only
   via the `half_day` flag while the capping helper also treated `days == 0.5` as half — now aligned
   (flag OR days == 0.5, still capped by `paid_days`).
2. **Snapshot decomposition** (`monthly_approval._build_snapshot`): new per-employee fields
   `attendance_present_raw` (what the Monthly Report shows), `week_off_days` (Sundays not already
   holidays), `leave_by_type` (new `_leave_days_by_type`, includes a "Leave Without Pay" bucket),
   `absent_days`, `adjustments[{date, note}]`, `calc_note` and `report_match`.
3. **Monthly Approval UI**: separate **LWP** and **Week Off** columns next to Holidays, an amber
   notice above the table when any split day exists (`split-day-notice`), a `?` badge on affected
   rows (`mismatch-badge-{id}`) and a click-to-expand breakdown on the payable number
   (`why-btn-{id}` → `why-panel-{id}`) showing the full arithmetic, the leave-type split and the
   exact date-wise reason.
4. **Leave Policy → new "Leave Allotment" tab** (`components/PolicyQuotaTable.js`): one simple table
   of every leave type with an Applicable switch + allotted days; **Save & Apply to All Staff** sends
   `PUT /leave-policies/{id}` with `leave_quotas_replace` + `propagate: true`, which now updates
   `leave_balances` for every employee on that policy (`total` changed, `used` preserved,
   `balance` recomputed, removed types set to total 0 / `is_applicable: false`) and writes a
   `leave_policy_logs` entry. `GET /leave-policies` now also returns `staff_count`.
5. **Testing — testing_agent iteration_85.json: 12/12 backend pytest PASS + all 5 frontend flows
   verified.** Snapshot for the seeded case returned present 22.5 / raw 23.0 / paid leave 0.5 /
   payable 23.0 / report_match false / adjustment on 2026-09-15; policy propagation preserved `used`
   and switched off removed types; regression smoke on leaves, balances, audit, payroll,
   status-report, monthly-approval all 200. One LOW UI issue (nested `<p>` hydration warning in the
   why-panel) was reported and **fixed** (changed to a flex `div`), plus singular/plural wording in
   the notice. Seeded test employee EMP_TESTMIS removed afterwards.

### Iteration 87 (Oct 7, 2026) — Full month day tally: every day accounted for + net payable days
**User report**: "still some days count not matches… when I click on payable days count the 'why this
number' message appears always, I need that ONLY when the count does not match, with the reason or a
link to match it with total working days. Also in weekly off Sunday AND Saturday should count, and
holidays marked by HR for a particular month. Finally I want total stats of month days, tally of all
days and net payable days (total month days = working days + approved leaves with category + weekly
off + holidays, minus LWP) and if it does not match, the reason why + the steps to fix."

**Root cause of the never-matching counts**: `payable_days` was `present + approved_leave + declared
holidays − late` — weekly offs were NOT part of the sum at all, so unless HR manually marked every
Sunday as a "holiday" the month was permanently short by 4-5 days, and the Monthly Status Report
(hard-coded Sunday + a *different* `db.holidays` collection) disagreed with the Monthly Approval tab.

1. **NEW `backend/helpers/calendar_policy.py`** — single source of truth. `month_calendar(entity, month)`
   resolves a month into `week_off_dates` / `holiday_dates` / `working_days` from the per-entity
   weekly-off policy + HR's `month_holidays` calendar. Dates marked `holiday_type='weekly_off'` fold
   into weekly offs so they can never be double-counted.
2. **Configurable weekly off per institute/branch** — `entity_payroll_policy.weekly_off_days`
   (0=Mon…6=Sun) + `saturday_rule` ∈ none | all | 2_4 | 1_3.
   `GET/PUT /api/attendance/weekly-off-policy/{entity_id}` (HR roles; 400 on all-7-days-off or an
   unknown rule; 403 for HOD). New `WeeklyOffPolicyCard.js` in the Monthly Approval tab.
3. **Exact day bucketing** (`monthly_approval._build_snapshot` rewritten with `_leave_map` + `_day_code`):
   every date lands in exactly ONE bucket → `month_days = present + paid leave + LWP + holidays +
   weekly offs + absent`, and `net payable = month_days − LWP − absent − late deduction`.
   A day shared between work and a half-day leave splits 0.5/0.5 (code `HP+HL`) so no half day is ever
   lost. Partially-paid approvals allocate their paid quota first, the rest to LWP. Work on a weekly
   off/holiday is reported as `worked_on_off_days` (comp-off candidate) instead of inflating present.
   New row fields: `month_days, accounted_days, absent_days, week_off_days, leave_by_type, tally_ok,
   tally_equation, payable_equation, mismatch_reasons[], fix_steps[], unexplained_dates[], day_codes`.
   GET response adds `month_days, week_off_count, week_off_dates, holiday_count, weekly_off_policy,
   totals{}`. Overrides extended with `lwp_days` + `week_off_days`; **absent is now the balancing
   figure**, so any HR edit instantly rebalances the tally.
4. **NEW `MonthTallySummary.js`** — month-level tiles (Days in month / Weekly offs / Holidays /
   Working days / Present / Paid leaves / LWP / Absent) + a green "All N days tally" or red
   "X staff have days that do not tally" badge + the plain-English formula.
5. **NEW `PayableTallyPanel.js`** — clicking a Net Payable number always opens the full tally (both
   equations, all buckets, leave split by category, day-by-day 30/31-cell grid). The red
   **"Days do not match — why" + numbered "Steps to make it match"** block renders ONLY when the days
   do not tally (otherwise a green "Tally OK — nothing to fix"), with the exact unaccounted dates as
   selectable chips and one-click fixes: **Mark Holiday / Mark Weekly Off** (institute-wide) and
   **Mark LWP** (this employee only) via `POST /attendance/monthly-approval/{entity}/{month}/mark-lwp`
   (idempotent, 400 outside the month, 409 when locked, 403 cross-entity, never touches leave balance).
6. **Holiday source unified** — `attendance.monthly_attendance_report` and `attendance.monthly_status_report`
   now use `month_calendar` instead of `db.holidays` + hard-coded Sunday, so the Status Report shows
   the same Weekly Off / Holiday / LWP / Absent counts as the Monthly Approval tally.
7. **Salary slip** (`helpers/pdf.py`) now prints Days in Month / Payable Days / Unpaid (LWP+Absent)
   instead of the misleading "Working Days vs Present Days".
8. **Testing**: 22/22 pytest (`tests/test_iter86_day_tally.py` 19 + `tests/test_iter86_supplemental.py` 3),
   testing-agent iteration_86.json 100% backend + 100% of 11 frontend flows, desktop 1920x800 and
   mobile 390x844 verified. Obsolete Iter-85 assertions (attendance_present_raw / report_match /
   adjustments) skipped; Iter-60 and Iter-62 expectations updated to the new formula.
   Demo seeder: `python /app/backend/tests/seed_tally86.py seed|wipe` (wiped after the run).

### Iteration 88 (Oct 8, 2026) — All leave types paid · separate Weekly-Off calendar · HR decides any day
**User report**: "to mark weekly off give option same as holiday calendar, both should be separate …
you are not considering duty leave, medical leave — for Virat Giri you marked LWP for 26/09 but his
leave was approved as Duty Leave, for Shubhangi Patil you did not consider her Medical leaves … some
staff miss marking attendance, went half day; HR must decide: consider full day present, consider
half day, or disapprove and mark LWP — half day deducts from the leave balance, full-day present
deducts nothing, disapprove = absent … day-by-day view is the best place to select a date and apply
these options … final output: total month days = tally of all days (30=30 / 31=31) and total payable
days must be correct because it is very important for salary."

1. **ROOT CAUSE of the missing leaves** — `payroll.PAID_LEAVE_TYPES` was a hard-coded whitelist
   (CL/SL/EL/CompOff/Half Day/Maternity/Paternity/Bereavement). The campus actually uses **Medical
   Leave, On-Duty, Academic Leave, Study Leave, Vacation Leave**, none of which were on it — so those
   approved leaves were silently bucketed as unpaid/LWP and cut the staff member's payable days.
   **NEW `backend/helpers/leave_pay.py`** inverts the rule: EVERY approved leave is paid unless
   (a) HR ticked Leave Without Pay at approval, (b) the type name itself is without-pay
   (LWP / LOP / Unpaid / Loss of Pay / No pay), or (c) the approver set `paid_days` (partially paid).
   Used by `monthly_approval._leave_map` and `payroll._count_approved_leave_days`.
2. **Separate Weekly Off calendar** (`frontend/src/components/WeeklyOffCalendar.js`) beside the Holiday
   calendar; the old "Mark all Sundays" shortcut is gone. Policy days (Sun + Saturday rule) are
   pre-filled light blue, HR-added offs are solid blue, and clicking a policy day creates a
   **working-day exception** for that month only (dashed amber) — stored as
   `month_holidays.holiday_type='working_day'` and subtracted in `month_calendar`, which now also
   returns `policy_week_off_dates`, `marked_week_off_dates` and `working_day_dates`.
   The Holiday calendar now lists declared holidays only.
3. **NEW `POST /api/attendance/monthly-approval/{entity}/{month}/day-action`** — HR's authority over
   the cases the system cannot judge. Actions: `present` (full day, nothing deducted), `half_day`
   (0.5 present + 0.5 approved paid leave deducted from the leave type HR picks), `lwp`,
   `absent`, `clear` (undo a manual decision and **give the leave balance back**), plus the
   institute-wide `holiday` / `weekly_off` / `working_day`. Everything it creates is tagged
   (`leave_requests.manual_day_action`, `attendance.hr_day_action` with the previous status for a
   clean undo), audit-logged, blocked on a locked month (409), outside-the-month dates (400),
   cross-entity staff (403) and on dates that already carry a normally-approved leave (reported back
   per date so HR knows to fix the leave instead).
4. **Day-by-day grid is now interactive** (`PayableTallyPanel.js`): tap ANY day (or the unaccounted
   chips, or "select all"), then apply one action to the whole selection, with a leave-type picker
   showing live balances and an optional reason. Days HR decided by hand are flagged with a dot.
   The snapshot returns `manual_dates` for this.
5. **Invariant held everywhere**: after every action the row still satisfies
   `month_days = present + paid leave + LWP + holidays + weekly offs + absent` and
   `net payable = month_days − LWP − absent − late deduction` — asserted after EVERY mutation in
   `tests/test_iter88_day_actions.py`.
6. **Testing**: 14/14 new pytest (`test_iter88_day_actions.py`), 72 passed across iter-60/62/71/86/88,
   testing-agent `iteration_87.json` **100% backend + 100% frontend** (8 interactive scenarios,
   desktop + 390px mobile). Demo seeder `tests/seed_tally86.py` now includes the On-Duty and Medical
   demo leaves.

### Iteration 89 (Oct 8, 2026) — Editable Employee Master grid (spreadsheet mode)
**User ask**: "want all employee master data table editable mode in employee tab to edit each and
every field if required and save and lock, also in that all calculation set automatically which is
also implemented in that table, allow individual as well as bulk edit … add all available master
data to edit like category, designation, appointment type — all master data."

1. **NEW `backend/helpers/salary_master.py`** — `compute_master_salary()` returns the full-month
   (un-prorated) figures: Gross Basic (Basic+AGP), DA (Basic×DA% or the stored amount), HRA (10% of
   Gross Basic in the DA% regime), CLA (₹800 Teaching / ₹400 Non-Teaching), GROSS, PF (12% of
   Basic+DA capped at the ₹15,000 ceiling → max ₹1,800), PF Employer (13%), Prof. Tax (gender slab,
   ₹300 in February, NIL for handicapped / senior citizen), ESIC (0.75% of gross when applicable and
   gross ≤ ₹21,000), Total Deductions and NET. `routes/payroll.py` now imports `round_half`,
   `compute_pf_slab` and `compute_profession_tax_slab` from here, so there is exactly ONE definition
   of every rule and the grid can never drift from payroll.
2. **New endpoints in `routes/employees.py`**
   - `GET /api/employees/master-grid?entity_id=&include_inactive=` — every master field of every
     employee + a live `calc` block + the lock state + the master option lists (categories,
     departments, designations, appointment types, pay scales, qualifications, banks).
   - `POST /api/employees/master-grid/save` — saves every edited cell of every row in ONE request
     (`{changes:[{employee_id, fields}], lock_after}`), coerces types, refuses non-editable fields
     (employee_id / entity_id / photos), refuses duplicate emails, keeps the linked user account's
     email in sync, recomputes and stores `gross_salary`, audit-logs an old → new diff per employee
     and reports per-row failures instead of failing the whole batch.
   - `GET/POST /api/employees/master-lock` — whole-table lock per institute (HR/Admin only).
   - `POST /api/employees/{id}/row-lock` — per-employee padlock.
   - `update_employee` (the normal PUT) now enforces both locks (409) and recomputes `gross_salary`.
3. **NEW `frontend/src/components/master/EmployeeMasterGrid.js`** (+ `masterFields.js`,
   `lib/salaryCalc.js`) — reached from a new **“Master Data (Editable)”** button in the Employees
   header. ~55 fields in 8 group tabs (Identity · Job & Pay Scale · Salary (auto-calc) · Statutory &
   Flags · Bank · Qualification · Attendance Settings · All Fields), frozen employee column, amber
   dirty-cell highlighting with an unsaved counter, Discard, Save, **Save & Lock**, a per-row padlock
   and a table-lock banner. The 11 ƒ columns recalculate live as HR types (JS mirror of the Python).
   Master lists (category / designation / appointment type / pay scale / bank / qualification /
   specialization / reports-to) are **combo** inputs: pick a known value from the datalist OR type a
   brand-new one. Salary columns are hidden behind the `employees.edit_salary` permission.
4. **Bulk editing inside the grid** — tick rows → “Apply to N selected”: choose any field + value to
   fill every ticked row, or **Copy down from first row** (one field, or every field of the active
   tab). Nothing is written until Save.
5. The Add/Edit employee dialog's live “Auto-Calculation Preview” now uses the same `computeMaster()`
   helper and additionally shows Total Deductions and NET.
6. **Testing**: 12/12 new pytest (`tests/test_iter89_master_grid.py`), 48 passed across
   iter-86/88/89, testing-agent `iteration_88.json` **100% backend + 100% frontend** (calc values,
   live recalc, bulk fill, copy-down, discard, both locks, Save & Lock, group tabs; desktop + mobile).
   Demo seeder: `python /app/backend/tests/seed_master89.py seed|wipe` (wiped after the run).

### Iteration 90 (Oct 8, 2026) — Monthly Approval fixes + Master Data module (6 requests)
1. **(Req 1) Late-mark policy uncapped** — `PUT /api/attendance/late-mark-policy/{entity}` now accepts any ratio ≥ 1 (was 1–10); frontend `ma-late-ratio` input lost its `max=10`.
2. **(Req 2) New day action `half_day_lwp`** — "Half Work + Half LWP" (0.5 present paid + 0.5 Leave Without Pay unpaid, no balance touched). Added to `DAY_ACTIONS`, the `decide_unaccounted_days` handler and `PayableTallyPanel` (`day-action-half_day_lwp-<emp>`). Existing "Half Day (paid leave)" kept.
3. **(Req 3) Kept current Lock & Approve flow** (user chose this) — Save+finalize in one step; Unlock already reverts a mistaken finalize.
4. **(Req 4) BUG FIX — pending check-ins no longer shown Absent.** `_build_snapshot` now counts a day as worked when the record has a real check-in OR status ∈ (present, pending_approval, half_day); only explicit absent/on-leave is skipped. (Akshay Chinchnekar 21/09 case.) Verified `/app/backend/tests/test_pending_and_hlwp.py`.
5. **(Req 5) Employee Master grid scroll** — grid now scrolls both axes: single `overflow-auto max-h-[70vh]` container (`master-grid-scroll`) wrapping a native `<table class="w-max">` (replaced the shadcn `Table` whose inner `overflow-auto` broke sticky header/columns). Verified clientW 1572 / scrollW 10738, clientH 754 / scrollH 2140 with sticky thead + first column.
6. **(Req 6) Master Data Management module** — new `routes/master_data.py` (GET/POST/PUT/DELETE `/api/master-data`, `POST /master-data/import-existing`) + `helpers/master_data.py`. Per-institute lists for 8 types; 4 enforced (department/designation/category/appointment_type) strictly BLOCK employee create / bulk-upload / master-grid save when a value isn't on a non-empty list (case-insensitive match + casing normalisation). Rename cascades to staff; in-use delete blocked without force. UI `components/master/MasterDataManager.js` (Employees → "Manage Master Data", `open-master-data-btn`). Grid dropdowns + Add-Employee dialog (Category/Department/Designation/Appointment Type) now driven by these lists.
7. **BUG FIX (found by testing agent)** — Employees Add/upload handlers crashed the page ("Objects are not valid as a React child") when the backend returned a 422; new `lib/errorMessage.js` coerces FastAPI `detail` arrays to strings; wired into 5 `toast.error` calls. Also fixed breakdown-mode create 422 (`consolidated_salary: ''` → coerced to 0).
8. **Testing**: backend curl-verified (import, strict block, case-normalise, dup 409, rename cascade, delete-in-use 409, ratio 15/40 ok + 0→400, half_day_lwp → HP+HLWP 0.5/0.5, pending→Present). Frontend testing agent iteration_89 (5/6) + iteration_90 (3/3 retest) 100%.


### Iteration 91 (Jun 2026) — P0 Statutory Salary Excel Reports (SGI template match)
- **NEW module** `backend/routes/salary_reports.py` (`/api/salary-reports/*`) + pure openpyxl
  builders `backend/helpers/salary_sheets.py`. All figures read from the GENERATED monthly
  payroll (`db.payroll`) — never recomputed — so output matches what HR finalised.
- **5 report types**:
  1. **Detailed Salary Statement** — `GET /salary-reports/salary-statement` — **A3 landscape,
     exactly 12 employees per page** (manual `Break`s every 12 data rows), repeating title+header
     block on every page (`print_title_rows="1:7"`), 33-col Fixed-vs-Actual + deductions layout,
     TOTAL row, and signatory print-footer `Prepared By / Checked By / Chief Accountant /
     Registrar / Director / Trustee` + `Page &P of &N`.
  2. **Consolidated Summary** — `GET /salary-reports/summary` — A4, grouped by Institute ×
     Category with FIXED/ACTUAL gross, deductions, net, Bank-Transfer vs Cheque split + GRAND TOTAL.
  3. **PF listing** — `GET /salary-reports/pf` — Basic+DA, PF employee/employer, total.
  4. **PT listing** — `GET /salary-reports/pt` — Gross, PT amount, gender (matches PT Sheet).
  5. **Net Pay / Bank Transfer** — `GET /salary-reports/net-pay` — Bank A/C, name, net, narration.
- **Full Monthly Pack** — `GET /salary-reports/workbook` — ONE workbook: SUMMARY sheet + a
  detailed statement sheet per (Institute × Category) + PF + PT + Net Pay sheets.
- **Helper** `GET /salary-reports/available` returns downloadable groups + per-entity counts for a
  month (drives the UI dialog).
- **Category grouping** (`_category_group`): Contract (appointment_type/category contains
  contract/chb) > Non-Teaching > Teaching. **Degree vs Diploma is taken from the selected
  institute entity** (no per-employee wing field exists) — note for future refinement.
- **Frontend** `pages/Payroll.js`: existing "Salary Statement" download now hits the new A3
  endpoint; new **"Monthly Reports"** button + dialog (`dl-reports-open`) with
  `dl-full-pack-btn / dl-summary-btn / dl-netpay-btn / dl-pf-btn / dl-pt-btn`. Both buttons gated by
  `(canApprovePayroll||canEditPayroll) && sheetLocked`.
- **Auth**: every endpoint guarded to super_admin/admin/hr/institute_admin/branch_admin/finance/
  finance_head/principal; others 403.
- **Testing**: 12/12 backend pytest (`backend/tests/test_salary_reports.py`) + testing-agent
  iteration_91 at 100% (3/3 frontend download flows). Builder unit test confirmed A3 (paperSize 8),
  12/page breaks, repeating headers, footer. 404 on PT/Contract when no matching staff is correct.


### Iteration 92-93 (Jun 2026) — Attendance/Payroll fixes (5 user-reported items)
Reported against the LIVE site (hrms.sginstitute.in) — redeploy required to see them live.
1. **All approved leaves = PAID** (`helpers/leave_pay.py`): `paid_quota` simplified — every
   approved leave is fully paid unless HR ticked *Without Pay* or the type is an unpaid type.
   Fixes approved **Compensatory-Off** (stored with `paid_days:0` from the credit ledger) being
   mis-counted as LWP. Removes the old partial `paid_days` split.
2. **Present never shows as Unaccounted** (`routes/monthly_approval._build_snapshot`): the day
   calc now projects `check_in`/`check_out` (the old is_worked branch referenced an unprojected
   field = dead code), normalises stored dates via `_norm_iso`, and treats any status other than
   explicit absent/on-leave (with a punch) as worked.
3. **Mid-month join / leave** (`_build_snapshot` + `_service_window`): days before
   `date_of_joining` / after `date_of_leaving` are now a neutral **not-in-service** bucket
   (`na_days`, day-code `—`), never "absent". Tally & payable use `served = month_days - na_days`;
   salary prorates to served days (payroll still divides by full calendar days → correct). Snapshot
   rows gained `served_days` & `na_days`. Employee query now also includes mid-month leavers.
4. **Bulk delete payroll** (`routes/payroll.py DELETE /payroll/bulk/clear`): wipes all generated
   payroll for an entity+month, **blocked (409) while the salary sheet is locked**, HR-only. UI:
   red **Delete All** button in Payroll → Records (`bulk-delete-payroll-btn`) with a confirm prompt,
   gated by `canEditPayroll && !sheetLocked && records>0`. `PayrollRecordsTab` now fetches
   `/api/payroll/sheet-lock` directly so the gate is correct in the Records view too.
5. **Day-by-day Revert/Modify** (`PayableTallyPanel.js`): already supported; made clearer — grid
   open by default, `clear` relabelled **Revert to system**, added **Working Day** action, and a
   `—` *Not in service* legend/style. `MonthlyAttendanceApproval` edit/preview tally uses
   `served_days`.
- **Testing**: backend 8/8 pytest (`backend/tests/test_iter92_leave_pay_bulk_delete.py`) + main-agent
  seeded logic test (joiner na_days, odd-status present, comp-off paid) + frontend iter93 100%
  (Delete-All locked/unlocked/re-locked states, day-grid Revert wiring).
- **Known pre-existing (not fixed)**: React hydration warning — `<span>` wrapping `<th>/<tr>/<td>`
  in `PayrollReviewSheet.js` (ve-dynamic markers). Non-blocking, out of scope.


### Iteration 94 (Jun 2026) — Mid-month LEAVER now appears in salary
Follow-up to iter92 #3: joiners worked, but a deactivated leaver (e.g. Muzmil Bepari, left
18/09/2026) was dropped from the month's salary. Causes & fixes:
- Exit flow stores the last day in **`exit_date`**, the plain edit uses **`date_of_leaving`** —
  the window logic only read `date_of_leaving`. Added `_leaving_date(emp)` =
  `date_of_leaving or exit_date`; `_service_window` + `_norm_iso` now also parse DD/MM/YYYY.
- `_build_snapshot` employee query and `payroll.generate-bulk` employee query now both include
  inactive staff whose `date_of_leaving` OR `exit_date` is `>= month_start`, so a mid-month
  leaver stays in the approved snapshot and gets payroll prorated to their served days.
- Verified via seed test (`/tmp/test_leaver.py`): leaver included via BOTH fields — served=18,
  na_days=12, payable=18 for an 18th-of-month leaver; post-leave days are `—`, never absent.
- OPERATIONAL (live site): after redeploy, HR must **re-lock September attendance** (rebuilds the
  snapshot to include the leaver) and **regenerate payroll** for the leaver to appear in the sheet.


### Iteration 95 (Jun 2026) — Comp-off is ALWAYS paid (Namrata Sasane 12/09 still LWP)
iter92 made every approved non-LWP leave paid, but Namrata's comp-off still showed LWP because
the record itself carried `lwp: true` (ticked at approval or via a day-action). Comp-off is time
the employee EARNED, so it can never be without pay. Fix in `helpers/leave_pay.py`:
- New `is_comp_off_type()`; `is_unpaid_leave()` and `is_unpaid_leave_type()` now return False for
  any compensatory-off type, overriding a stray `lwp` flag. This propagates through `_leave_map`
  → `_build_snapshot` → payroll (single source of truth).
- Verified (`/tmp/test_compoff_paid.py`): comp-off with `lwp:true` → counts as PAID (code L,
  lwp_days 0); a genuine "Leave Without Pay" type still stays LWP (control preserved).
- OPERATIONAL (live): after redeploy, re-open September's monthly attendance (recomputes live so
  12/09 shows L); if Sept payroll was already locked/generated with the old LWP, re-lock the month
  and regenerate payroll so the corrected paid day flows into salary.


### Iteration 96 (Jun 2026) — Missing staff in payroll + download not visible
Komal Jadhav / Utkarsha Patil / Muzmil Bepari had days counted in monthly attendance but no
payroll record. Root cause: `generate-bulk` only pays employees present in the STORED locked
snapshot; staff added (or exit-dated) AFTER the lock were skipped, and the `errors` were hidden.
`unlock`/`re-approve` are blocked once payroll exists, so HR was stuck.
Fixes:
- `routes/payroll.generate-bulk`: when an employee is in the entity but NOT in the locked
  snapshot, it now computes a FRESH `_build_snapshot` row on the fly and still generates their
  payroll (leavers prorate to served days). Response gained `auto_added` (names) alongside
  `errors`. Existing records are still skipped (no duplicates). Verified end-to-end: a staff
  member added after lock ("Utkarsha Patil") auto-generates; leaver prorates to 18 days.
- `pages/Payroll.js handleBulkGenerate`: now surfaces `auto_added` count and any `errors` in toasts
  so HR sees exactly who was/wasn't generated and why.
- Download visibility: the **Salary Statement** and **Monthly Reports** buttons now show whenever
  the selected institute+month has generated payroll records (`sheetLocked || payrollRecords>0`) —
  previously they only appeared after separately locking the salary sheet, so HR "couldn't see"
  the download option.
- OPERATIONAL (live): after redeploy, just click **Generate Payroll** again for September — the
  missing staff are added without touching existing records, then the download buttons appear in
  the Payroll → Records toolbar.


### Iteration 95 (Jun 2026) — Mid-month leavers vanishing from generated payroll (production bug) + Staff status filter
- **Root cause** Leaving dates in production are stored in Indian `DD-MM-YYYY` (and other) formats. The
  employee-scope query in `_build_snapshot`, payroll `generate-bulk`, and `/payroll/coverage` used a raw
  Mongo string comparison `{"date_of_leaving": {"$gte": "2026-09-01"}}`, which a `"15-09-2026"` value
  fails — so exited staff (Bepari · Mechanical/Degree, Utkarsha Patil · CSE Diploma) dropped out of the
  Sept-2026 payroll run even though they appeared in the locked Monthly Approval snapshot.
- **Fix** New `routes/monthly_approval.fetch_month_employees(entity_ids, month)` normalises every leaving
  date in Python (`_norm_iso`) before deciding inclusion. Wired into `_build_snapshot`, `generate-bulk`,
  and `coverage`. `generate-bulk` also unions in anyone present in the locked approval snapshot.
  `GET /api/employees` gained a `status=active|inactive|all` param and the `?month=` view uses the same
  robust leaver filter.
- **Frontend** Employees directory now has a Status filter (Active / Exited-Deactivated / All) so HR can
  see and manage exited staff. Deactivate + Permanent Delete (super_admin) already confirm before acting.
- **Testing** Direct unit test proved the old raw query drops a `15-09-2026` leaver while the new helper
  includes them (and correctly excludes an August leaver from September). Full API test: `/payroll/coverage`,
  `GET /employees?month`, `status=inactive`, and `generate-bulk` all include the leaver, who generates a
  payroll record with prorated `payable_days=13` (half month). Frontend smoke: status-filter renders.
- **NOTE** Fix is in PREVIEW. The reported failure is in PRODUCTION — user must redeploy for it to take effect.

### Iteration 96 (Jun 2026) — Salary Statement download: master-data filters + multi-select
- **Problem** The Download Salary Statement dialog hard-coded only Teaching/Non-Teaching/Contract, so real
  master categories (e.g. "Degree-Teaching", "Degree-Non Teaching") never appeared, and single-select
  dropdowns couldn't mix categories/departments. No appointment-type filter existed.
- **Fix (frontend, Payroll.js)** Category, Department and new Appointment Type filters are now built LIVE
  from the loaded master-data staff list (distinct values, includes child wings). All three are MULTI-SELECT
  with a "Select All" row (new reusable `components/MultiSelect.jsx` on Popover+Checkbox). The employee list
  re-filters across all three; the download sends the explicit checked `employee_ids` + `include_descendants`.
- **Sequence** Output is always in master-data employee order — backend `_load_rows` sorts by `display_order`.
- **Fix (backend, salary_reports.py)** `/salary-reports/salary-statement` gained an optional `title` param so
  the sheet header reflects the chosen categories (e.g. "DEGREE-TEACHING, DEGREE-NON TEACHING SALARY STATEMENT").
- **Testing** Dialog verified in preview (category dropdown lists all live master categories; appointment filter
  present; Select All works). Download API returns a valid xlsx (HTTP 200) with the custom title header, filtered
  by employee_ids and honouring descendants + display_order sequence.

### Iteration 97 (Jun 2026) — Editable built-in roles + per-role module hiding (RBAC)
- **Request** See/set/reset permissions for roles (Principal, HR, Finance Head, …) and hide specific
  modules per role; hidden modules must be removed from the menu AND block direct-URL access.
- **Backend** New `HIDEABLE_MODULES` (14 modules) + `permissions_for_hidden_modules()` in config.py.
  `auth.get_user_permissions()` now (a) applies admin overrides to built-in role permissions and
  (b) STRIPS the permissions of any hidden module — so the existing `require_permission` checks reject
  those APIs (403). `get_current_user` injects `user['hidden_modules']`. Overrides persist in a new
  `role_overrides` collection keyed by role_code; config defaults stay intact for reset.
  New endpoints: `GET /api/role-modules`, `PUT /api/roles/builtin/{code}` (edit perms + hidden_modules),
  `POST /api/roles/builtin/{code}/reset`. `/api/roles` now returns hidden_modules + default_permissions
  + is_customized for system roles. super_admin role cannot be restricted.
- **Frontend** Role Management (/roles): built-in roles are now editable (Edit button on every system
  role except super_admin). Edit dialog has a 'Modules this role can see' on/off panel + permission
  checklist + 'Reset to Default'. Layout sidebar filters out hidden modules (PATH_TO_HIDEABLE_KEY) and a
  route guard redirects to /dashboard with a toast on direct URL access to a hidden module.
- **Testing** testing_agent iter_95: 6/6 backend pytest + full e2e (hide Payroll for HOD → sidebar hides
  it, /payroll redirects, GET /api/payroll 403, Reset restores everything). 100% pass; HOD role reset so
  the live account is unaffected. Persistent tests: /app/backend/tests/test_role_module_hide.py.
- **How to use** Admin Panel/Role Management → Edit a role → toggle modules + permissions → Save; or Reset
  to Default. Built-in role permission edits are stored as overrides (never destroy the shipped defaults).

### Iteration 98 (Jun 2026) — Partial-approval LWP fix + per-type employee visibility in Leave Policy
- **Bug (A/B)** When HR approved a leave PARTIALLY (pay some days, mark the rest Without Pay), the unpaid
  portion never reached Monthly Approval / payroll: `helpers/leave_pay.paid_quota()` treated every non-LWP
  leave as FULLY paid, ignoring the `paid_days` split its own docstring promised (rule #3). So "0.5 to LWP"
  was lost and payable days were overstated.
  - Fix: `paid_quota` now short-circuits on `partial_approval` OR `unpaid_days > 0` and returns the explicit
    `paid_days` (clamped). `_leave_map` projection now includes `partial_approval`. The paid portion is still
    deducted from the leave balance (approval endpoint), the unpaid portion now counts as LWP and reduces
    `payable_days = served − lwp − absent − late` in the Monthly Approval snapshot (the single source payroll reads).
- **Feature (C)** Leave Policy → **Leave Allotment** tab: each leave type now has a **"Show to Employees"**
  on/off toggle beside its always-editable allotted-days input. Turning it OFF hides that type from the
  EMPLOYEE's own Apply-Leave screen only — HR can still apply it on their behalf.
  - Backend: policy stores `employee_hidden_types`; `update_leave_policy` propagate stamps `employee_visible`
    on each staff `leave_balances` row; `GET /api/me/leave-balance` skips rows with `employee_visible==False`;
    `GET /api/leaves/balance/{emp}` (HR view) still returns all types.
- **Testing** testing_agent iter_96: 6/6 backend pass (partial 1-day CL → balance −0.5, snapshot 0.5 paid +
  0.5 LWP, payable −0.5; half-day full LWP → no balance change, 0.5 LWP; full approval unaffected; visibility
  hide/show round-trip employee vs HR). UI verified: Leave Allotment shows Show-to-Employees toggles + days.
  Persistent tests: /app/backend/tests/test_iter96_partial_approval_and_visibility.py.

### Iteration 110 (Nov 2, 2026) — Status Report: 4 attendance-accuracy fixes
All changes in `backend/routes/attendance.py` (`monthly_status_report` + `_status_report_excel`)
and `frontend/src/components/MonthlyStatusReport.js`. Verified via authoritative status-report API
across seeded Oct-2026 scenarios + Excel export + UI render.
1. **Half-day On-Duty (and any half-day leave) now shows ½P½L.** Present was computed from the
   attendance punch FIRST, so a full punch on a day that also had an approved half-day leave squeezed
   the leave to 0 and hid it (e.g. Prashant Karpe 16 Oct morning On-Duty + afternoon work showed only
   "P"). Fixed: approved leave claims its fraction first, then the worked portion is capped to the
   remaining room → `½P½DL`. New helper `_leave_abbr()` maps leave types to short codes
   (Casual→CL, Medical→ML, On-Duty→DL, Comp-Off→CO, else initials).
2. **Check-in without check-out = half-day present.** A punch-in with no punch-out now counts as ½P
   (was full P). Both punches → full P; status "half"/half_day flag → ½P (e.g. Mayur Nipanikar 28 Oct → `½P`).
3. **Work on a weekly-off / holiday counts as present.** If a staff member has a worked/leave record on
   a WO/holiday, the day is counted present (or leave) and the WO/holiday tally is NOT incremented
   (e.g. Kishor Patil worked 3 Oct Saturday → WO 5→4, that day shows `P`). Empty WO/holiday stays WO/HO.
4. **Summary simplified + leave shown by type.** Removed `HD` (half-day) and `A` (absent) counts from
   the summary line and Excel. Leave is now broken out per type: `L(CL) 1.5 · L(ML) 1 · L(DL) 0.5`.
   `total_days` = calendar days of the month; **`payable_days = total_days − LWP`** (per user: Payable =
   Total month days − LWP; absent/un-worked leftover is left for HR to decide and is NOT deducted —
   shown as `–` = Pending). Summary now also prints `TOT` beside `PAY`.
- Legend updated (P/WO/HO/CL/ML/DL/CO/LWP/–/PAY/Dur). Frontend `cellColor()` colours combined cells
  (½P½CL amber, LWP red, pending `–` grey). Excel summary row rebuilt to match.

---
## 2026-06 — Excel Salary Template ↔ Payroll full parity (Iter 113)
Custom locked Excel templates (e.g. Gurumauli/Fixture2) now behave like Default Payroll but scoped to their own staff & using their own template format.

**Backend**
- `helpers/excel_payroll.py`: added `template_mapped_by_emp(month, emps, payroll_by_emp)` returning `{emp_id: mapped figures}` (role-based + HR field/cell overrides) via the same `build_template_rows` path the on-screen sheet uses.
- `routes/salary_reports.py`: `_load_rows(..., employee_ids=...)` now overlays each template-covered row's payroll with the template's mapped figures (gross_salary/net_salary/basic_salary/da/hra/total_deductions/payable_days). Derives `total_deductions = gross − net` when the template has no deductions-role column. Added `employee_ids` to `pf` & `pt` reports (net-pay/summary/workbook already had it). → Bank file / summary / workbook now MATCH the template sheet (verified: Fix27 net 29619, Fix31 32933, TOTAL 62552).
- Formula editing is workbook-aware: PUT rewrites workbook cells (`_rewrite_workbook_cells`); `preview-draft` endpoint gives a live single-employee example with proposed formulas before saving.
- Template `payroll-edit` makes EVERY column editable for the month (manual value wins; input fields feed formulas, calculated cells can be pinned).

**Frontend**
- `ExcelSalaryTemplates.js`: editor now has editable formula inputs (`col-formula-*`), a per-column role "Maps to" select (`col-role-*`), and a Live-example employee picker (`live-preview-emp`) showing per-column computed values (`col-live-*`). `saveEditor` does seamless unlock→PUT→re-lock for locked templates and now PRESERVES `entity_ids` (was wiping scope) and sends `role`. Dialog widened to max-w-5xl + wrapping col rows (overflow fixed).
- `Payroll.js`: template Records table + stat cards use each row's `mapped` template figures; deductions derived as gross−net when no deductions column; Edit Payroll Attribute dialog all-columns-editable with "pinnable" badge; Monthly Reports/Salary Statement/Delete All scoped to the selected template's staff.

**KNOWN FOLLOW-UP (deferred, not blocking):** saving a template month-edit does NOT write back to the raw payroll record, so an individual payslip / Salary History / Form-16 for a template staff still shows the Default-engine numbers (not the template figures). All template-mode surfaces (Records, sheet, edit dialog, reports, statement, bank file) are consistent.

**Test fixtures:** template `Fixture2` (id `tmpl_fixture_test2`, appointment_type `FixtureExcelType`, entity `entity_a1b1dc51`), staff EMP_FIX27 (27 days, gen 2026-05), EMP_FIX31 (31 days, gen 2026-05), EMP_FIX_NOPAY (not generated). Month with data: 2026-05.

---
## 2026-06 — Template-mode payroll respects the selected institute (scope fix)
- `routes/salary_excel_templates.py`: added `_resolve_scope(current_user, entity_id)` = user's allowed entity set, narrowed to the UI-selected institute (and descendants). `payroll-view` now takes an optional `entity_id`; `generate` (GenerateIn) now carries `entity_id`. A restricted user can never widen past their own scope; super_admin with no institute selected still sees all institutes.
- `frontend/src/pages/Payroll.js`: template `payroll-view` fetch and template download (`/generate`) now pass `selectedEntity.entity_id`, and the view re-fetches when the institute changes (added `selectedEntity` to the effect deps).
- Verified via curl: super_admin all-institutes vs one-institute; branch_admin own vs foreign institute → foreign returns 0 staff (strict). Only manage roles (super_admin/admin/hr/institute_admin/branch_admin/finance) can reach this view; principal/director are not salary-template manage roles.

---
## 2026-06 — MAJOR: name-based salary-template formula engine (Iter 114)
User approved a major revision of how template salaries are calculated and edited.

**New built-in formula engine** (`helpers/formula_engine.py`): safe tokenizer + recursive-descent AST (no eval). Formulas reference columns BY NAME via [Column Name] tokens; supports + - * / %, parentheses, comparisons, and SUM / MIN / MAX / ABS / ROUND / ROUNDUP / ROUNDDOWN / IF / AND / OR / NOT. Round-half-up (2500.50->2501). `extract_refs()` validates without evaluating.

**Calculation moved off the embedded-Excel/pycel path** → `helpers/excel_salary.py:compute_template_row(columns, fv_num, fv_text)` resolves field/constant/formula columns in dependency order (cycle-safe) and returns (row, errors). This fixes the old "static value / wrong number" problem. `normalize_formula()` auto-converts old cell-letter formulas (=D2+E2+F2, SUM(D2:F2)) to [Header] form; a one-time migration (`scripts/migrate_formula_names.py`) persisted this for stored templates. pycel `TemplateEngine` is no longer used for calculation.

**Uploaded Excel = download format only**: `routes/salary_excel_templates.py:_render_formatted_workbook()` writes computed staff rows into the UPLOADED workbook, cloning the sample row's styling (font/fill/border/alignment/number-format) and reflecting header renames → the download keeps the template's look with correct numbers. `generate` endpoint now uses it (was building a plain sheet).

**Editor UX** (`frontend/src/pages/ExcelSalaryTemplates.js`): per-formula builder (`formula-builder-<i>`) with clickable column chips (`fx-col-*`), operator buttons (`fx-op-*`) and function buttons (`fx-fn-*`) that insert at the caret; live example employee (`live-preview-emp`) with a search box (`live-preview-search`) + inline per-column errors (`fx-error-*`); debounced auto-recompute on formula change. Renaming a header auto-rewrites [Old]->[New] in all formulas. Formulas validated server-side on save (`_validate_formulas`) — unknown columns / syntax errors are rejected (400) instead of silently producing blank payroll.

**Testing**: iteration_114 = 15/15 backend pytest (engine units, preview-draft values/errors, payroll-view numbers, formatted download, migration) + iter113 regression, and 100% of requested frontend flows. Plus curl-verified save-rejection of a bad formula. Fixtures restored (Fixture2 locked, G=[Basic]+[DA]+[HRA], H=[Gross]).

---
## 2026-06 — Template editor upgrades + PF/PT/ESIC master rule + no-preview-before-generate
Addresses user feedback after creating the live Gurumauli template.

1. **Records tab shows template's own figures** — the Records tab/stat cards read each money column via its "Maps to" role; when a custom template's Gross/Net columns aren't mapped it was falling back to the standard-payroll numbers (the "incorrect" values). Added an amber **mapping warning** in the editor (`role-mapping-warning`) listing which of Gross/Net/Deductions still need a "Maps to", so HR maps them and the Records/reports match the sheet.
2. **Serial-number column** — new column kind `serial` (`helpers/excel_salary.py compute_template_row` takes a `serial` arg; callers pass the running 1..N index). Editor has a "Serial number (auto)" kind.
3. **Delete a column** — trash button per column in the editor (`col-delete-<i>`); the formatted download now clears any physical column not in the template so deleted columns don't leak the sample value.
4. **PF / PT / ESIC follow the employee MASTER** — `excel_payroll.stat_rules_for(emp)` + `compute_template_row(stat_rules=...)`: for a column whose role is pf/pt/esic → not applicable = 0 (formula ignored); applicable + fixed amount in master = that amount; applicable + 0 = the template formula. New "Maps to" options PF / Professional Tax / ESIC. Verified all three branches via preview-draft (fixed 1800 wins; 0→formula 200; not-applicable→0).
5. **No preview before generation** — `build_template_rows` now lists ONLY staff with a generated payroll record (un-generated staff are not shown; they appear after generating and disappear if the record is deleted). The template download (`generate`) also requires generated payroll and errors clearly otherwise.

Backend: 15/15 pytest (iter113+iter114, updated to expect generated-only rows) + manual curl for every new branch. Frontend: editor controls verified by screenshot (serial note, 8 delete buttons, mapping warning, PF/PT/ESIC roles). Fixture2 preserved (8 cols, locked, G=gross/H=net).

---
## 2026-06 — Fix: can't regenerate template payroll after deleting it (regression)
The "no preview before generation" change made `templateEmpIds`/`coveredIds` derive from the generated rows, so once a template's payroll was deleted the template vanished from the selector, its staff couldn't be found to regenerate, and they leaked into Default.
Fix: `payroll-view` now returns `member_ids` (all staff the template CLAIMS for the month, regardless of payroll) per template; the Payroll page uses `member_ids` for the selector, Default-exclusion and the Single/Bulk generate lists, while `rows` (generated only) still drives the sheet/records display. Verified: Oct 2026 with no payroll → Fixture2 still listed, Bulk Generate shows all 3 claimed staff, sheet shows 0 rows until generated.

## 2026-06 — Fix: "Invalid permissions: ['payroll.edit','payroll.delete','payroll.bulk']" when editing roles
Root cause: these three permissions were used by the `finance_head` default role, the payroll HIDEABLE_MODULES map, and the payroll routes (`require_permission("payroll.edit")` etc.), but were never added to `ALL_PERMISSIONS` in `config.py`. The role save/create endpoints in `admin.py` validate every submitted permission against `ALL_PERMISSIONS`, so any save of a role carrying those perms (e.g. editing finance_head to add leaves.apply/leaves.view) returned HTTP 400.
Fix: added `payroll.edit`, `payroll.delete`, `payroll.bulk` to `ALL_PERMISSIONS` (config.py). They now also surface in `GET /api/permissions` under "Payroll Management" so super admin can toggle them in Role Management. Verified: PUT /api/roles/builtin/finance_head with leaves added → 200; /api/permissions lists all three.

## 2026-11 — Salary template: institute scoping, dynamic month days, PT check, PF ₹15k rule
Four requested changes (all verified; production takes effect on next deploy):
1. **Institute-scoped template list** — `GET /api/salary-excel-templates` (`list_templates`) was `find({})` (every institute's sheet showed to everyone). Now non-super-admins see only templates whose `entity_ids` overlap their institute scope (`get_user_entity_scope`); all-institute templates (empty `entity_ids`) are super-admin-only. Verified via API: super_admin=1 (Fixture2), branch_admin=0.
2. **Dynamic month days** — formulas hardcoded `/31`. Added a built-in `[DAYS IN MONTH]` formula token (resolves to the real month length 28–31 via `monthly_days`) in `compute_template_row`'s resolver + a token button in the editor formula builder. Added idempotent startup migration `helpers/migrate_month_days.py` (guarded by `app_migrations: migrate_month_days_divisor_v1`) that rewrites `/30` and `/31` divisors → `/[DAYS IN MONTH]` in all excel-template formulas (leaves /300, /31.5, /28 untouched). Preview: 0 templates changed (none had the literal); production will migrate on deploy.
3. **PT across all templates** — confirmed the Maharashtra PT slab already applies to any column detected as PT (role or header) and wins over any typed/fixed amount; covered by unit checks.
4. **PF ₹15,000 rule** — when a fixed PF employee's EARNED (prorated) Basic+DA drops below ₹15,000, PF = 12% of earned Basic+DA; at/above ₹15,000 the fixed amount stays; not applicable → 0. Applied in all three engines: template (`excel_salary.compute_template_row`), standard payroll (`routes/payroll.py` breakdown), and master (`salary_master.compute_master_salary`). Consolidated-salary staff unaffected (no Basic+DA). Editor PF note updated to explain it.
Regression: 15 passed (iter113 + iter114). The 8 failures in iter67/iter99 are PRE-EXISTING (reproduced on pre-change code via git stash) — stale preview seed data / known report sheet-name issue, unrelated to these changes.

## 2026-11 — Fix: uploaded salary sheet "cannot detect formula" (TEACHING ENGINEERING)
Root cause (reproduced on the user's file): `parse_workbook` picked the FIRST row with ≥2 non-empty cells as the header — which was the "MONTHLY DAYS : 31" label row (row 5), not the real header (row 7). So it read the real header row as the "sample data row", found text instead of formulas → formulas_detected = 0.
Fixes in `helpers/excel_salary.py`:
1. Header detection now picks the row (first 25) with the MOST text cells across ≥3 columns (beats stray label rows), with the old heuristic as fallback.
2. Detects the monthly-days label cell (e.g. S5) and normalizes uploaded formulas fully at parse time: same-row cell refs → [Header], the month-days cell → [DAYS IN MONTH] (dynamic), other off-row fixed cells → their literal value. Single left-to-right pass (`_REF_RE` + `_normalize_uploaded`).
3. Duplicate headers (sheets reuse "D. A.", "H. R. A.", "GROSS SALARY" for the monthly-rate block and the earned block) get a (2)/(3) suffix so name refs stay unambiguous — avoids self/circular references. Refs are mapped by exact source column, so they point correctly. Header whitespace/newlines are collapsed.
Verified: upload now detects 14 formulas (header_row 7, pattern_row 8, month_days_cell S5); end-to-end compute has no circular refs and correct math (earned BASIC=ROUND(gross_basic/31*present), PF via its ₹15k IF formula, PT slab, TOTAL DEDUCTION, NET). Regression: iter113+iter114 (15) pass; iter99 26/27 (the 1 failure is the pre-existing salary-statement sheet-name issue).
NOTE: templates uploaded earlier in PRODUCTION under the old parser stored no formulas — after deploy they must be RE-UPLOADED to pick up the fix.

## 2026-11 — Fix: "Column 'BASIC' uses unknown column(s): DAYS IN MONTH"
The `[DAYS IN MONTH]` built-in token (added for dynamic month days) is resolved at compute time, but `_validate_formulas` (salary_excel_templates.py) built its allowed-names set only from column headers + letters, so saving/validating a template that used `[DAYS IN MONTH]` was rejected as an unknown column. Fix: whitelist `_MONTH_DAYS_TOKENS` in the validator's `names` set. Verified: formula using `[DAYS IN MONTH]` now validates; a genuinely unknown ref is still rejected.

## 2026-11 — Fix: HR-uploaded salary template not visible to uploader / finance head
Two problems with the institute-scoped template list:
1. Upload set entity_ids=[] (all-institute), which the scoping then hid from non-super-admins — so the HR who uploaded it couldn't see it. Fix: non-super-admin uploads are now tagged with the uploader's institute(s) (`_uploader_entities` = primary + extra entities); super_admin still defaults to all-institute.
2. Visibility used descendants-only scope, so a branch finance head couldn't see an institute-level template. Fix: `_viewer_lineage` now spans the viewer's full vertical path (entity + ancestors + descendants). A template tagged to an institute is visible to that institute's HR/finance head AND its branch finance heads (and trust-level overseers), but NOT to sibling institutes.
Verified against the real entity tree + the actual list_templates endpoint: HR(JC) ✓, Finance(JC) ✓, FinanceHead(sibling SGI) ✗ (isolated), SuperAdmin ✓. Regression iter113+iter114 (15) pass.
NOTE: a template uploaded earlier (old code) still has entity_ids=[] and stays hidden — RE-UPLOAD it after deploy (also required for the formula-detection fix) and it will be tagged + visible.

## 2026-11 — Feature: Revert leave approval (undo mistaken approvals)
Prompted by a super_admin mistakenly approving some leaves in production. Added a safe reversal:
- Backend `PUT /api/leaves/{leave_id}/revert` (super_admin only): restores the leave balance the approval consumed (reuses `adjust_leave_balance(-paid_days)`; comp-off refunded via the ledger), sends the leave back to Pending at the first approval level, clears approved_by/paid_days/unpaid_days/lwp/partial_approval/special_provision, appends a 'revert' entry to approval_history, logs an audit, and notifies the employee. Guards: 403 for non-super-admin, 404 missing, 400 if not in approved/partly-approved state.
- Frontend `Leaves.js`: amber Revert (RotateCcw) button on approved rows, visible only to super_admin → `handleRevertLeave` (confirm → PUT revert → refetch), data-testid `revert-leave-{leave_id}`.
Verified end-to-end: approved→pending, level reset to L1, balance restored (used 3→0, balance 9→12), history logged; 403/404 guards confirmed.
CAVEAT: if that month's payroll was already generated using the leave (e.g. LWP days), reverting does not retroactively change already-generated payroll — regenerate the month if needed.

## 2026-11 — Review recent approvals (find+revert) + payroll generate for finance manager
1. Find & revert mistaken approvals:
   - Backend GET /api/leaves/recent-approvals?date_from&date_to (super_admin only): lists leaves whose approval timestamp (final approve entry in approval_history) falls in the date range, with approver name/role + approved_at. 403 for non-super-admin. Verified: date filter correct, approver info shown.
   - Frontend Leaves.js: super_admin-only "Review Approvals" button in header → dialog with Approved-from/to date pickers (default yesterday→today), Find, and a table (Employee/Leave/Dates/Approved by/Approved at) with a per-row Revert button reusing PUT /leaves/{id}/revert. Screenshot-verified the dialog renders.
2. Payroll generate buttons for finance manager:
   - Root cause: Payroll.js gated Single/Bulk generate on canGeneratePayroll = role in [hr,admin,super_admin] — excluded finance/finance_head even though both have the payroll.generate permission (backend endpoints already require only that permission).
   - Fix: canGeneratePayroll now also true for finance/finance_head AND for ANY role whose user.permissions includes 'payroll.generate' (future-proof for custom roles). Also added finance_head to isFinance. Added userPerms = user.permissions.

## 2026-11 — Review Approvals: live filter + "Revert all shown"
Follow-up to the Review Approvals dialog:
- List now auto-refreshes on open AND whenever the Approved-from/to dates change (350ms debounce) — no longer "static"/needing a manual Find. (Find button relabeled "Refresh".)
- Added "Revert all shown (N)" button (super_admin) that reverts every approval matching the current date filter in one go (loops the verified PUT /leaves/{id}/revert), with a confirm + success/fail toast, then refreshes.
- Table wrapped in overflow-x-auto so the "Approved at" column isn't clipped.
Verified by screenshot + click-through: dialog auto-loaded 2 seeded approvals, "Revert all shown (2)" reverted both (toast "Reverted 2 approval(s)"), list emptied, leaves returned to pending.

### 2026-12-01 — Review Approvals: scroll fix + single/bulk selection + filters
- Fixed clipped last columns: review table now has min-w-[920px] inside an overflow-x-auto wrapper (dialog widened to max-w-5xl, overflow-x contained) so Approved by / Approved at / Action are reachable by scrolling right.
- Added single + bulk SELECTION: per-row checkboxes + select-all header checkbox, with a "Revert selected (N)" button next to "Revert all shown (N)".
- Added client-side filters on the loaded range: "Approved by" and "Leave type" dropdowns (populated from results) + "Showing X of Y" counter; Revert-all-shown respects the active filter.
- Files: /app/frontend/src/pages/Leaves.js (new recentApprover/recentType/recentSel state; revertMany(ids) helper replacing handleRevertAllShown; rebuilt dialog body via IIFE computing filtered rows + selection helpers).
- Verified on preview with 2 seeded approvals (distinct approvers/types): select-all + single select update "Revert selected", filters render, horizontal scroll reveals all columns incl. Revert action. Preview only — redeploy to production required.

### 2026-12-01 — HR / Finance Head / Finance Manager: full (scoped) salary-template + payroll rights
- User request: HR/Finance couldn't see the "Apply this template to" dropdowns; grant them Super-Admin-level salary-template + payroll rights. User confirmed scope = OWN institute & branches only (keep per-institute isolation), applied to ALL users of these roles.
- config.py DEFAULT_ROLES: gave `hr` and `finance` the full payroll permission set (added payroll.approve/edit/delete/bulk to hr; payroll.edit/delete/bulk to finance). `finance_head` already had all 7. Built-in roles with no role_overrides pick this up live at next login.
- Salary-template management was already open to these roles via MANAGE_ROLES (no change). The /meta dropdowns (appointment_type/category/department) are scoped to the user's entity subtree and DO populate within scope — verified via API for hr, finance, finance_head (all returned populated values for entity_a1b1dc51).
- Verified: hr.multi/finance.test/finhead.test all get all 7 payroll perms + populated dropdowns (API); finance login shows Payroll Single + Bulk + Apply to Master + Delete All, and can open Salary Templates (screenshot).
- NOTE: if production dropdowns are still empty after deploy, root cause is data — employees under that institute aren't tagged to it, or the HR/finance account is linked to an institute with no employees. Pre-this-deploy, finance/finance_head may also have hit 403 on /meta if MANAGE_ROLES wasn't yet deployed there.

### 2026-12-01 — Fix: reverted leaves not showing in HOD approval queue
- Report: after reverting approvals, leaves go back to Pending at HOD/L1 but the HOD login shows none for approval (checked November).
- Reproduced: revert itself is correct (status=pending, current_approval_level=L1). Bug is in GET /leaves/my-approvals — for a HOD **with an entity_id set**, the query applied strict `leave.entity_id == hod.entity_id`. A fully-approved leave that is then reverted (or whose denormalised entity_id drifted when staff moved branches) carries a different entity_id, so the strict match returned 0 even though the employee is in the HOD's department. This is the same "drifted entity_id hides requests" issue already fixed for HR/central roles, never fixed for HODs.
- Fix (routes/leaves.py get_my_pending_approvals): HODs are now scoped purely by DEPARTMENT via the employee master (reliable entity_id), not by the leave's drift-prone entity_id. Dept employees are still constrained to the HOD's institute subtree (_institute_scope) so a same-named department in another institute stays hidden.
- Verified via API with hod.cse@sginstitute.in: (1) drifted-entity reverted leave now appears, (2) HOD can approve it end-to-end → advances to L2/HR, (3) a CSE employee in a different institute (outside subtree) is still correctly excluded. Test data cleaned; HOD entity_id restored.
- Production fix → redeploy required.
