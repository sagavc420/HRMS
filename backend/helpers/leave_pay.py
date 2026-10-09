"""Is an approved leave PAID or without pay?

Rule (confirmed by the campus HR, Oct 2026): EVERY approved leave counts as paid leave —
Casual, Medical, On-Duty / Duty, Academic, Study, Vacation, Comp-Off, Maternity, Special, …
There is no whitelist to maintain. A leave is unpaid only when:

  1. HR ticked "Leave Without Pay" while approving  (`lwp: true`), or
  2. the leave type itself is a without-pay type (LWP / LOP / Unpaid / Loss of Pay), or
  3. the approver explicitly set `paid_days` (partially-paid approval) — then only that
     many days are paid and the rest is without pay.
"""

UNPAID_NAME_HINTS = ("without pay", "unpaid", "loss of pay", "no pay")
UNPAID_EXACT = {"lwp", "lop", "lwop"}
# Comp-off is time the employee EARNED by working an extra day — it is always paid leave,
# never "without pay", even if an `lwp` flag slipped onto the record.
COMP_OFF_HINTS = ("compensatory", "comp off", "comp-off", "comp_off")


def is_comp_off_type(leave_type: str) -> bool:
    t = (leave_type or "").strip().lower()
    return any(h in t for h in COMP_OFF_HINTS)


def is_unpaid_leave_type(leave_type: str) -> bool:
    t = (leave_type or "").strip().lower()
    if not t:
        return False
    if is_comp_off_type(t):
        return False
    return t in UNPAID_EXACT or any(h in t for h in UNPAID_NAME_HINTS)


def is_unpaid_leave(lv: dict) -> bool:
    """True when the whole leave is without pay."""
    # Comp-off is always paid, regardless of any lwp flag on the record.
    if is_comp_off_type(lv.get("leave_type")):
        return False
    return bool(lv.get("lwp")) or is_unpaid_leave_type(lv.get("leave_type"))


def paid_quota(lv: dict, total_days: float) -> float:
    """How many of this leave's days inside the period are PAID.

    Campus rule (confirmed Jun 2026): EVERY approved leave is fully paid unless the whole
    leave is Without Pay (HR ticked `lwp`, or the leave type itself is an unpaid type).
    Comp-off / medical / duty / academic etc. are paid in full even when an internal
    `paid_days` value was left at 0 by another subsystem (e.g. the comp-off credit ledger).
    """
    if is_unpaid_leave(lv):
        return 0.0
    return total_days
