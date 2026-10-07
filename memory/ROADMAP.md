# SGI HRMS — Roadmap / Open Backlog
_Last reviewed: 7 Oct 2026 (after Iter 87 — full month day tally)._

## P1
- **Data-wipe guard** — force an Excel backup download before "Clear All Leaves" / bulk delete
  (both frontend trigger + backend export). Prevents irrecoverable loss by HR/Admin.
- **Refactor oversized files** — `frontend/src/pages/Leaves.js` (~1760), `pages/Payroll.js` (~1600),
  `pages/Employees.js` (~2000), `backend/routes/payroll.py` (~2270), `routes/leaves.py` (~2470).
- **CBCS integration** — subject and credit-hour tracking.

## P2
- Salary budget forecasting in the Reporting module.
- "Policy Comparison" view for HR (compare two leave policies side by side).
- Monthly Approval Excel export of the new day tally (month days / present / leaves by category /
  LWP / week offs / holidays / absent / net payable per employee).
- Comp-off auto-suggestion from `worked_on_off_days` (staff who worked on a weekly off/holiday).

## P3
- Optionally remove `routes/essl.py` + the ESSL section of the user manual if ESSL is fully retired.

## Verification pending by the user
- Iter 87 full month day tally (weekly-off policy, month tally card, payable-day tally panel with
  conditional mismatch reasons + one-click fixes, holiday-source unification). Tested by the agent
  (22/22 pytest + testing-agent 100%), **awaiting the user's own check — and a redeploy to
  `hrms.sginstitute.in`, since all of this is currently in PREVIEW only.**
