# SGI HRMS — Roadmap / Open Backlog
_Last reviewed: 8 Oct 2026 (after Iter 88 — all leave types paid, weekly-off calendar, HR day actions)._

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

## Verification pending by the user
- Iter 87 + 88: full month day tally, configurable weekly-off policy, separate Weekly Off and Holiday
  calendars with working-day exceptions, ALL approved leave types counted as paid, and HR day actions
  (present / half day / LWP / absent / reset) from the day-by-day grid. Tested by the agent
  (72 pytest + testing-agent iteration_86 & 87 at 100%), **awaiting the user's own check — and a
  redeploy to `hrms.sginstitute.in`, since all of this is currently in PREVIEW only.**
