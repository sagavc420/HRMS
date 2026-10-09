# SGI HRMS — Roadmap / Open Backlog
_Last reviewed: 8 Oct 2026 (after Iter 89 — editable Employee Master grid)._

## Done (Iter 91) — P0 Statutory Salary Excel reports
- Detailed salary statement (A3, 12/page, repeating header + signatory footer), consolidated
  summary, PF listing, PT listing, Net Pay/Bank sheet, and a full-pack workbook — all in
  `/api/salary-reports/*`. Figures read from generated payroll. UI: Payroll → "Monthly Reports".
- Follow-ups if the user wants finer splits: add an employee-level **wing (Degree/Diploma)** field
  so the detailed statement/summary can split Degree vs Diploma within one institute (currently the
  Degree/Diploma distinction is driven by which institute entity is picked).


## P1
- **Data-wipe guard** — force an Excel backup download before "Clear All Leaves" / bulk delete
  (both frontend trigger + backend export). Prevents irrecoverable loss by HR/Admin.
- **Refactor oversized files** — `frontend/src/pages/Leaves.js` (~1760), `pages/Payroll.js` (~1600),
  `pages/Employees.js` (~2000), `backend/routes/payroll.py` (~2270), `routes/leaves.py` (~2470).
- **CBCS integration** — subject and credit-hour tracking.
- **Split `routes/monthly_approval.py`** (~1180 lines) — move the day-action helpers
  (`_restore_manual_day`, `_normal_approved_leave`, `_set_day_attendance`, `_create_manual_leave`,
  `_upsert_calendar_date`) into `helpers/day_actions.py`.

## P2
- Salary budget forecasting in the Reporting module.
- "Policy Comparison" view for HR (compare two leave policies side by side).
- Monthly Approval Excel export of the new day tally (month days / present / leaves by category /
  LWP / week offs / holidays / absent / net payable per employee).
- Comp-off auto-suggestion from `worked_on_off_days` (staff who worked on a weekly off/holiday).

## P3
- Optionally remove `routes/essl.py` + the ESSL section of the user manual if ESSL is fully retired.

## P2 (new)
- Export the Employee Master grid to Excel and allow an Excel round-trip (edit offline → re-upload).
- Change history per employee (the master grid already audit-logs an old → new diff; surface it in
  the UI as a per-row “history” popover).

## Verification pending by the user
- Iter 87 + 88: full month day tally, configurable weekly-off policy, separate Weekly Off and Holiday
  calendars with working-day exceptions, ALL approved leave types counted as paid, and HR day actions
  (present / half day / LWP / absent / reset) from the day-by-day grid. Tested by the agent
  (72 pytest + testing-agent iteration_86 & 87 at 100%), **awaiting the user's own check — and a
  redeploy to `hrms.sginstitute.in`, since all of this is currently in PREVIEW only.**
- Iter 89: the editable Employee Master grid (every field, live salary calculations, individual +
  bulk edit, per-row padlock and whole-table Save & Lock). Tested by the agent (12/12 pytest +
  testing-agent iteration_88 at 100%), awaiting the user's own check and a redeploy.
- Iter 90: Monthly Approval — late-mark ratio uncapped, new "Half Work + Half LWP" day action,
  and the fix for staff who punched in/out but showed as Absent (pending_approval now counts as
  Present). Employee Master grid now scrolls both axes. NEW Master Data module (Employees →
  "Manage Master Data") with per-institute lists for 8 types; the 4 core types strictly block
  Add/Upload of staff whose value isn't on the list. Tested by the agent (curl + testing-agent
  iteration_89 & 90 at 100%), **awaiting the user's own check — and a redeploy to
  `hrms.sginstitute.in`, since all of this is currently in PREVIEW only.**
