"""
Monthly Attendance Approval — HR locks the month's attendance before payroll runs.

Flow:
  1. HR GETs /monthly-approval/{entity_id}/{month} to preview each employee's working_days /
     present_days / approved_leave_days / late_marks for the month.
  2. HR POSTs /monthly-approval/{entity_id}/{month}/approve to LOCK the snapshot. Payroll
     generation reads from this snapshot (not live attendance).
  3. HR can POST /monthly-approval/{entity_id}/{month}/unlock to release the lock — but ONLY if
     no payroll has been generated yet for that month.

Permission: HR / Admin / Super Admin only.
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from datetime import datetime, timezone, date
import uuid
import re
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from models import MonthlyAttendanceApproval
from helpers.names import full_name
from helpers.leave_pay import paid_quota, is_unpaid_leave_type
from helpers.calendar_policy import (
    month_calendar, get_weekly_off_policy, policy_description,
    SATURDAY_RULES, WEEKDAY_NAMES,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# Fields HR may override per employee on the monthly snapshot
OVERRIDE_KEYS = ("present_days", "approved_leave_days", "lwp_days", "late_marks",
                 "paid_holidays", "week_off_days", "working_days")


def _is_hr(user: dict) -> bool:
    """HR / Admin / Institute Admin / Branch Admin can manage monthly approval & holidays."""
    return (user.get("role") or "").lower() in (
        "super_admin", "admin", "hr", "institute_admin", "branch_admin", "principal"
    )


def _calendar_days(month: str) -> int:
    import calendar
    y, m = int(month[:4]), int(month[5:7])
    return calendar.monthrange(y, m)[1]


def _count_weekdays(month: str) -> int:
    """Mon-Sat day count (legacy default — kept for reference)."""
    days = _calendar_days(month)
    y, m = int(month[:4]), int(month[5:7])
    return sum(1 for d in range(1, days + 1) if date(y, m, d).weekday() != 6)


async def _get_late_mark_policy(entity_id: str) -> dict:
    """Return the late-mark → day-deduction policy for this entity.

    Reads `late_to_day_ratio` from the dedicated `entity_payroll_policy` collection.
    Falls back to legacy `geofence_configs.late_to_day_ratio` (Iter62) for backwards
    compatibility, then defaults to 3 (every 3 late marks = 1 day cut).
    """
    policy = await db.entity_payroll_policy.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    ratio = policy.get("late_to_day_ratio")
    if ratio is None:
        # Back-compat: read from the old geofence_configs location if not migrated yet
        legacy = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
        ratio = legacy.get("late_to_day_ratio")
    return {"ratio": max(1, int(ratio or 3))}


async def _get_holidays_set(entity_id: str, month: str) -> set:
    """Return a set of YYYY-MM-DD strings of HR-approved holidays for this entity+month."""
    start = f"{month}-01"
    end = f"{month}-{_calendar_days(month):02d}"
    rows = await db.month_holidays.find(
        {"entity_id": entity_id, "date": {"$gte": start, "$lte": end}},
        {"_id": 0, "date": 1},
    ).to_list(60)
    return {r["date"] for r in rows}


def _pick(ov: dict, key: str, fallback):
    """Override value when HR set one, else the auto-computed figure."""
    v = ov.get(key)
    return fallback if v is None else v


async def _leave_map(emp_id: str, month_start: str, month_end: str) -> dict:
    """Per-date approved-leave allocation for the month.

    Returns {date: {"paid": f, "lwp": f, "paid_type": str, "lwp_type": str}} where f is the
    day fraction (0.5 for a half day). LWP-marked, unpaid and partially-paid approvals go
    into the `lwp` bucket so every day of the month is accounted for exactly once.
    """
    from datetime import date as _date, timedelta as _td
    leaves = await db.leave_requests.find({
        "employee_id": emp_id, "status": "approved",
        "start_date": {"$lte": month_end}, "end_date": {"$gte": month_start},
    }, {"_id": 0, "leave_type": 1, "start_date": 1, "end_date": 1, "days": 1, "half_day": 1,
        "paid_days": 1, "unpaid_days": 1, "lwp": 1, "partial_approval": 1, "manual_day_action": 1}).to_list(300)

    out: dict = {}
    for lv in leaves:
        try:
            cur = _date.fromisoformat(max(lv["start_date"], month_start))
            end = _date.fromisoformat(min(lv["end_date"], month_end))
        except (ValueError, KeyError):
            continue
        dates = []
        while cur <= end:
            dates.append(cur.isoformat())
            cur += _td(days=1)
        if not dates:
            continue
        half = bool(lv.get("half_day")) or float(lv.get("days") or 1) == 0.5
        if half:
            dates = dates[:1]
        frac = 0.5 if half else 1.0
        lt = lv.get("leave_type") or "Leave"
        # EVERY approved leave is paid (Medical, On-Duty, Academic, Study, Vacation, …)
        # unless HR marked it without pay or the type itself is a without-pay type.
        quota = paid_quota(lv, frac * len(dates))
        unpaid_label = lt if is_unpaid_leave_type(lt) else "Leave Without Pay"
        for ds in dates:
            cell = out.setdefault(ds, {"paid": 0.0, "lwp": 0.0, "paid_type": "", "lwp_type": "",
                                       "manual": False})
            if lv.get("manual_day_action"):
                cell["manual"] = True
            take = min(frac, max(0.0, quota))
            quota -= take
            if take > 0:
                cell["paid"] = min(1.0, cell["paid"] + take)
                cell["paid_type"] = cell["paid_type"] or lt
            rest = round(frac - take, 2)
            if rest > 0:
                cell["lwp"] = min(1.0, cell["lwp"] + rest)
                cell["lwp_type"] = cell["lwp_type"] or unpaid_label
    return out


def _day_code(present: float, paid: float, lwp: float, absent: float) -> str:
    parts = []
    if present:
        parts.append("P" if present >= 1 else "HP")
    if paid:
        parts.append("L" if paid >= 1 else "HL")
    if lwp:
        parts.append("LWP" if lwp >= 1 else "HLWP")
    if absent:
        parts.append("A" if absent >= 1 else "HA")
    return "+".join(parts) or "A"


def _norm_iso(d) -> str:
    """Normalise a stored date to YYYY-MM-DD (handles ISO datetimes, non-padded months and
    DD/MM/YYYY)."""
    if not d:
        return ""
    s = str(d)[:10]
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$", s)
    if m:
        return f"{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return s if len(s) == 10 else ""


def _leaving_date(emp: dict) -> str:
    """An employee's last working day, from whichever exit field HR used."""
    return _norm_iso(emp.get("date_of_leaving") or emp.get("exit_date"))


async def fetch_month_employees(entity_ids, month: str, extra_query: Optional[dict] = None):
    """Every employee in `entity_ids` who belongs in this month's attendance / payroll:
    currently-active staff PLUS mid-month leavers whose last working day falls in or after the
    month start. Leaving dates are stored in mixed formats across the data (ISO, DD-MM-YYYY,
    DD/MM/YYYY, datetimes), so we normalise them in Python instead of a fragile Mongo string
    `$gte` comparison that silently drops any non-ISO date — the exact reason leavers vanished
    from generated payroll even though they showed in the locked Monthly Approval snapshot."""
    month_start = f"{month}-01"
    q = {"entity_id": {"$in": list(entity_ids)}}
    if extra_query:
        q.update(extra_query)
    emps = await db.employees.find(q, {"_id": 0}).to_list(10000)
    out = []
    for e in emps:
        if e.get("is_active") is not False:
            out.append(e)
            continue
        dol = _leaving_date(e)
        if dol and dol >= month_start:
            out.append(e)
    return out


def _service_window(emp: dict, month_start: str, month_end: str):
    """In-service date range for a mid-month joiner / leaver. Dates outside are NOT counted
    towards the month (neither present nor absent)."""
    doj = _norm_iso(emp.get("date_of_joining"))
    dol = _leaving_date(emp)
    start = max(month_start, doj) if doj else month_start
    end = min(month_end, dol) if dol else month_end
    return start, end


async def _build_snapshot(entity_id: str, month: str, working_days: int, overrides: Optional[dict] = None):
    """Build the month's day-by-day reconciliation for every active employee.

    EVERY calendar date lands in EXACTLY ONE bucket, so the month always tallies:

        month_days  = present + paid leave + LWP + holidays + weekly offs + absent
        net payable = month_days − LWP − absent − late-mark deduction
    """
    cal = await month_calendar(entity_id, month)
    month_days = cal["month_days"]
    month_start, month_end = f"{month}-01", f"{month}-{month_days:02d}"
    week_off_dates, holiday_dates = cal["week_off_dates"], cal["holiday_dates"]
    week_off_count, holiday_count = len(week_off_dates), len(holiday_dates)
    overrides = overrides or {}

    employees = await fetch_month_employees([entity_id], month)
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))

    ratio = (await _get_late_mark_policy(entity_id))["ratio"]

    snapshot = []
    for emp in employees:
        emp_id = emp["employee_id"]
        srv_start, srv_end = _service_window(emp, month_start, month_end)
        records = await db.attendance.find(
            {"employee_id": emp_id, "date": {"$regex": f"^{month}"}},
            {"_id": 0, "date": 1, "status": 1, "half_day": 1, "late_mark": 1, "check_in": 1,
             "check_out": 1, "hr_decision": 1, "hr_day_action": 1, "manual_entry": 1},
        ).to_list(400)
        worked, late_dates, half_dates, manual = {}, set(), set(), set()
        for r in records:
            d = _norm_iso(r.get("date"))
            if not d:
                continue
            if r.get("hr_decision") or r.get("hr_day_action") or r.get("manual_entry"):
                manual.add(d)
            if r.get("late_mark"):
                late_dates.add(d)
            if r.get("half_day"):
                half_dates.add(d)
            st = (r.get("status") or "").lower()
            # Worked = a real check-in OR any status other than an explicit absent / on-leave.
            # Even a "pending_approval" punch (late-in / early-out awaiting review) counts as
            # worked, so staff who punched in & out never fall under Unaccounted / Absent.
            is_worked = bool(r.get("check_in")) or (st not in ("absent", "on_leave", "leave", "lwp") and st != "")
            if not is_worked:
                continue
            worked[d] = max(worked.get(d, 0.0), 0.5 if r.get("half_day") else 1.0)

        lmap = await _leave_map(emp_id, month_start, month_end)

        present = paid_leave = lwp = absent = 0.0
        worked_on_offs = na_days = 0
        srv_holidays = srv_week_offs = 0
        leave_by_type: dict = {}
        unexplained: list = []
        codes: list = []
        for d in range(1, month_days + 1):
            iso = f"{month}-{d:02d}"
            if iso < srv_start or iso > srv_end:
                na_days += 1
                codes.append("—")
                continue
            if iso in holiday_dates or iso in week_off_dates:
                if worked.get(iso):
                    worked_on_offs += 1
                if iso in holiday_dates:
                    srv_holidays += 1
                    codes.append("HO")
                else:
                    srv_week_offs += 1
                    codes.append("WO")
                continue
            cell = lmap.get(iso) or {}
            if cell.get("manual"):
                manual.add(iso)
            pl = min(1.0, float(cell.get("paid") or 0))
            ul = min(round(1.0 - pl, 2), float(cell.get("lwp") or 0))
            pr = min(float(worked.get(iso) or 0), round(1.0 - pl - ul, 2))
            ab = round(1.0 - pl - ul - pr, 2)
            present += pr
            paid_leave += pl
            lwp += ul
            absent += ab
            if pl:
                t = cell.get("paid_type") or "Leave"
                leave_by_type[t] = round(leave_by_type.get(t, 0) + pl, 1)
            if ul:
                t = cell.get("lwp_type") or "Leave Without Pay"
                leave_by_type[t] = round(leave_by_type.get(t, 0) + ul, 1)
            if ab > 0:
                unexplained.append(iso)
            codes.append(_day_code(pr, pl, ul, ab))

        present, paid_leave = round(present, 1), round(paid_leave, 1)
        lwp, absent = round(lwp, 1), round(absent, 1)
        late_marks = len(late_dates)

        # Effective countable days exclude the pre-joining / post-leaving window.
        served = month_days - na_days

        # ---- HR overrides applied last; `absent` is always the balancing figure ----
        ov = overrides.get(emp_id, {})
        default_working = max(0, served - srv_holidays - srv_week_offs)
        base_working = working_days if (na_days == 0 and working_days) else default_working
        emp_working = int(_pick(ov, "working_days", base_working))
        present = round(float(_pick(ov, "present_days", present)), 1)
        paid_leave = round(float(_pick(ov, "approved_leave_days", paid_leave)), 1)
        lwp = round(float(_pick(ov, "lwp_days", lwp)), 1)
        holiday_days = int(_pick(ov, "paid_holidays", srv_holidays))
        week_offs = int(_pick(ov, "week_off_days", srv_week_offs))
        late_marks = int(_pick(ov, "late_marks", late_marks))
        if ov:
            absent = round(max(0.0, served - present - paid_leave - lwp - holiday_days - week_offs), 1)

        accounted = round(present + paid_leave + lwp + holiday_days + week_offs + absent, 1)
        late_deduction = late_marks // ratio
        payable_days = max(0.0, round(served - lwp - absent - late_deduction, 1))
        tally_ok = accounted == served and absent == 0

        reasons, steps = [], []
        if accounted != served:
            over = accounted > served
            reasons.append(
                f"The day counts add up to {accounted}, but {month} has {served} countable day(s) — "
                f"{'over' if over else 'short'} by {abs(round(accounted - served, 1))}."
            )
            steps.append(
                "Click the pencil (Edit) on this row and adjust Present / Leave days until "
                f"Present + Leave + LWP + Holidays + Weekly Offs = {served}."
            )
        if absent > 0:
            reasons.append(
                f"{absent} day(s) have no attendance, no approved leave, and are neither a "
                "declared holiday nor a weekly off — so they are treated as unpaid absence."
            )
            steps.append("Campus was closed? → use Mark Holiday / Mark Weekly Off on those dates.")
            steps.append("Genuinely absent? → use Mark LWP (stays deducted from net payable days).")
            steps.append("Attendance or leave missing? → add it, then press Recalculate.")
        if late_deduction:
            reasons.append(
                f"{late_marks} late marks → {late_deduction} day deducted "
                f"(policy: every {ratio} late marks = 1 day)."
            )

        snapshot.append({
            "employee_id": emp_id,
            "employee_name": full_name(emp),
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "salary_type": emp.get("salary_type", "breakdown"),
            "month_days": month_days,
            "served_days": served,
            "na_days": na_days,
            "working_days": emp_working,
            "present_days": present,
            "half_days": 0.5 * len(half_dates),
            "late_marks": late_marks,
            "late_deduction": late_deduction,
            "approved_leave_days": paid_leave,
            "lwp_days": lwp,
            "paid_holidays": holiday_days,
            "week_off_days": week_offs,
            "absent_days": absent,
            "accounted_days": accounted,
            "payable_days": payable_days,
            "unapproved_absent_days": absent,
            "worked_on_off_days": worked_on_offs,
            "leave_by_type": leave_by_type,
            "unexplained_dates": unexplained,
            "manual_dates": sorted(manual),
            "day_codes": "|".join(codes),
            "has_override": bool(ov),
            "tally_ok": tally_ok,
            "tally_equation": (
                f"{served} countable days = {present} present + {paid_leave} paid leave + {lwp} LWP + "
                f"{holiday_days} holiday + {week_offs} weekly off + {absent} absent"
                + (f"   (+{na_days} day(s) outside service)" if na_days else "")
            ),
            "payable_equation": (
                f"{served} days − {lwp} LWP − {absent} absent"
                + (f" − {late_deduction} late" if late_deduction else "")
                + f" = {payable_days} net payable days"
            ),
            "mismatch_reasons": reasons,
            "fix_steps": steps,
        })
    return snapshot


def _snapshot_totals(rows: list, cal: dict) -> dict:
    def s(key):
        return round(sum(float(r.get(key) or 0) for r in rows), 1)
    return {
        "employees": len(rows),
        "month_days": cal["month_days"],
        "working_days": cal["working_days"],
        "week_off_days": len(cal["week_off_dates"]),
        "holiday_days": len(cal["holiday_dates"]),
        "present_days": s("present_days"),
        "approved_leave_days": s("approved_leave_days"),
        "lwp_days": s("lwp_days"),
        "absent_days": s("absent_days"),
        "late_deduction": s("late_deduction"),
        "payable_days": s("payable_days"),
        "not_tallied": len([r for r in rows if not r.get("tally_ok")]),
    }


@router.get("/attendance/monthly-approval/{entity_id}/{month}")
async def get_monthly_approval_status(
    entity_id: str, month: str, current_user: dict = Depends(get_current_user)
):
    """Return the existing approval (if any) PLUS a live preview snapshot.

    The 'preview' is what HR would lock if they clicked Approve right now. The 'locked'
    field is the previously-saved snapshot (the source of truth for payroll).
    """
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view monthly approval status")

    try:
        datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Month must be YYYY-MM")

    locked = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month}, {"_id": 0}
    )

    # Default working days = calendar days − weekly offs − declared holidays
    cal = await month_calendar(entity_id, month)
    holidays = await _get_holidays_set(entity_id, month)
    calendar_days = cal["month_days"]
    default_wd = max(1, cal["working_days"])
    # Only use stored working_days when the snapshot is locked. For unlocked previews use
    # the current default so HR sees the up-to-date number after editing the holiday list.
    is_locked = bool(locked and locked.get("locked"))
    working_days = (locked.get("working_days") if is_locked else None) or default_wd

    # Apply per-employee overrides from a previously-locked snapshot when computing preview
    overrides_map = {}
    if locked and locked.get("employees_snapshot"):
        for e in locked["employees_snapshot"]:
            if e.get("has_override"):
                overrides_map[e["employee_id"]] = {
                    k: e.get(k) for k in OVERRIDE_KEYS if e.get(k) is not None
                }

    preview = await _build_snapshot(entity_id, month, working_days, overrides=overrides_map)

    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    policy = await _get_late_mark_policy(entity_id)

    rows = (locked.get("employees_snapshot") if is_locked else preview) or preview
    return {
        "entity_id": entity_id,
        "month": month,
        "default_working_days": default_wd,
        "calendar_days": calendar_days,
        "month_days": cal["month_days"],
        "approved_holiday_count": len(holidays),
        "approved_holidays": sorted(holidays),
        "holiday_count": len(cal["holiday_dates"]),
        "week_off_count": len(cal["week_off_dates"]),
        "week_off_dates": sorted(cal["week_off_dates"]),
        "policy_week_off_dates": sorted(cal["policy_week_off_dates"]),
        "marked_week_off_dates": sorted(cal["marked_week_off_dates"]),
        "working_day_dates": sorted(cal["working_day_dates"]),
        "holiday_dates": sorted(cal["holiday_dates"]),
        "weekly_off_policy": {**cal["policy"], "text": cal["policy_text"]},
        "late_to_day_ratio": policy["ratio"],
        "locked": locked,
        "preview": preview,
        "totals": _snapshot_totals(rows, cal),
        "payroll_already_generated": payroll_count,
    }


@router.post("/attendance/monthly-approval/{entity_id}/{month}/approve")
async def approve_monthly_attendance(
    entity_id: str, month: str,
    working_days: Optional[int] = None,
    notes: Optional[str] = None,
    request: Request = None,
    current_user: dict = Depends(get_current_user),
):
    """Lock the month's attendance snapshot.

    Optional JSON body: { "overrides": [{employee_id, present_days?, approved_leave_days?, late_marks?, paid_holidays?, working_days?}, ...] }
    """
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can approve monthly attendance")

    try:
        datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Month must be YYYY-MM")

    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    if payroll_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{payroll_count} payroll record(s) already generated for {month}. "
                "Please delete those payroll records first, then re-approve."
            ),
        )

    # Default working_days = calendar days − weekly offs − declared holidays
    cal = await month_calendar(entity_id, month)
    default_wd = max(1, cal["working_days"])
    wd = int(working_days) if working_days else default_wd
    if wd <= 0 or wd > 31:
        raise HTTPException(status_code=400, detail="working_days must be between 1 and 31")

    # Read optional overrides from request body
    overrides_map: dict = {}
    if request is not None:
        try:
            body = await request.json()
            for ov in (body.get("overrides") or []):
                eid = ov.get("employee_id")
                if eid:
                    overrides_map[eid] = {k: ov[k] for k in OVERRIDE_KEYS if k in ov}
        except Exception:
            pass  # no body / not JSON — fine

    # CRITICAL: carry forward overrides saved in a previous lock of this month, so
    # HR's manual edits survive an unlock → re-approve cycle (new body overrides win).
    existing = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month}, {"_id": 0, "employees_snapshot": 1}
    )
    if existing:
        for e in existing.get("employees_snapshot", []):
            eid = e.get("employee_id")
            if e.get("has_override") and eid and eid not in overrides_map:
                overrides_map[eid] = {k: e.get(k) for k in OVERRIDE_KEYS if e.get(k) is not None}

    snapshot = await _build_snapshot(entity_id, month, wd, overrides=overrides_map)

    now_iso = datetime.now(timezone.utc).isoformat()
    approval = MonthlyAttendanceApproval(
        entity_id=entity_id,
        month=month,
        locked=True,
        working_days=wd,
        employees_snapshot=snapshot,
        approved_by=current_user.get("user_id"),
        approved_at=now_iso,
        notes=notes,
    )
    approval_dict = approval.model_dump()
    approval_dict["created_at"] = approval_dict["created_at"].isoformat()

    # Upsert: there can be only ONE approval per entity+month
    await db.monthly_attendance_approvals.update_one(
        {"entity_id": entity_id, "month": month},
        {"$set": approval_dict},
        upsert=True,
    )

    # Create/refresh the SINGLE consolidated leave sign-off for Principal/Director —
    # individual approved leaves no longer go to them one-by-one.
    month_leaves = await db.leave_requests.find(
        {"entity_id": entity_id, "status": "approved", "start_date": {"$regex": f"^{month}"}},
        {"_id": 0, "employee_name": 1, "leave_type": 1, "days": 1, "paid_days": 1, "unpaid_days": 1}
    ).to_list(2000)
    total_days = sum(float(l.get("days") or 0) for l in month_leaves)
    paid_days_sum = sum(float(l.get("paid_days") if l.get("paid_days") is not None else l.get("days") or 0) for l in month_leaves)
    await db.monthly_leave_signoffs.update_one(
        {"entity_id": entity_id, "month": month},
        {"$set": {
            "entity_id": entity_id, "month": month,
            "total_leaves": len(month_leaves),
            "total_days": round(total_days, 1),
            "paid_days": round(paid_days_sum, 1),
            "unpaid_days": round(total_days - paid_days_sum, 1),
            "status": "pending",
            "locked_by": current_user.get("user_id"),
            "locked_by_name": current_user.get("name"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
         "$setOnInsert": {"signoff_id": f"mls_{uuid.uuid4().hex[:10]}"}},
        upsert=True,
    )

    await log_audit(
        current_user, "approve_monthly_attendance", "attendance", f"{entity_id}:{month}",
        f"HR locked attendance for {entity_id} {month} with {len(snapshot)} employees, working_days={wd}",
    )
    return {
        "message": f"Monthly attendance locked for {month}. {len(snapshot)} employees ready for payroll.",
        "approval": approval_dict,
    }


@router.post("/attendance/monthly-approval/{entity_id}/{month}/unlock")
async def unlock_monthly_attendance(
    entity_id: str, month: str,
    current_user: dict = Depends(get_current_user),
):
    """Unlock the month's attendance. Blocked if payroll has already been generated."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can unlock monthly attendance")

    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    if payroll_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot unlock — {payroll_count} payroll record(s) already exist for {month}. "
                "Delete those payroll records first, then unlock."
            ),
        )

    result = await db.monthly_attendance_approvals.update_one(
        {"entity_id": entity_id, "month": month},
        {"$set": {
            "locked": False,
            "unlocked_by": current_user.get("user_id"),
            "unlocked_at": datetime.now(timezone.utc).isoformat(),
        }},
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="No monthly approval found to unlock")

    await log_audit(
        current_user, "unlock_monthly_attendance", "attendance", f"{entity_id}:{month}",
        f"HR unlocked attendance approval for {entity_id} {month}",
    )
    return {"message": f"Monthly attendance unlocked for {month}. You may now edit attendance and re-approve."}


@router.post("/attendance/monthly-approval/{entity_id}/{month}/recalculate")
async def recalculate_monthly_attendance(
    entity_id: str, month: str,
    current_user: dict = Depends(get_current_user),
):
    """Rebuild the month's snapshot from LIVE attendance, CLEARING all manual overrides.
    Fixes corrupted values (e.g. present days > days in month from duplicate records).
    Blocked if payroll already exists — delete payroll first, then recalculate."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can recalculate monthly attendance")
    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    if payroll_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(f"{payroll_count} payroll record(s) already exist for {month}. "
                    "Delete those payroll records first, then recalculate."))
    existing = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month}, {"_id": 0})
    cal = await month_calendar(entity_id, month)
    wd = int((existing or {}).get("working_days") or max(1, cal["working_days"]))
    snapshot = await _build_snapshot(entity_id, month, wd, overrides=None)
    if existing:
        await db.monthly_attendance_approvals.update_one(
            {"entity_id": entity_id, "month": month},
            {"$set": {"employees_snapshot": snapshot, "working_days": wd,
                      "recalculated_by": current_user.get("user_id"),
                      "recalculated_at": datetime.now(timezone.utc).isoformat()}})
    await log_audit(current_user, "recalculate_monthly_attendance", "attendance", f"{entity_id}:{month}",
                    f"Rebuilt {month} snapshot from live attendance, cleared manual overrides ({len(snapshot)} employees)")
    return {"message": f"Snapshot for {month} rebuilt from live attendance — manual edits cleared.",
            "employees": len(snapshot), "saved": bool(existing)}


@router.get("/attendance/monthly-approval")
async def list_monthly_approvals(
    entity_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List all approvals (scoped by entity for non-super-admin)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can list monthly approvals")

    query: dict = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]

    rows = await db.monthly_attendance_approvals.find(
        query, {"_id": 0, "employees_snapshot": 0}  # omit big array on list view
    ).sort("month", -1).to_list(200)
    return rows


# ==================== DESIGNATION CLA MASTER ====================

@router.get("/payroll/designation-cla")
async def list_designation_cla(
    entity_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List configured CLA amounts per designation."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view designation CLA")

    query: dict = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]

    rows = await db.designation_cla.find(query, {"_id": 0}).sort("designation", 1).to_list(500)
    return rows


@router.post("/payroll/designation-cla")
async def upsert_designation_cla(
    entity_id: str, designation: str, cla: float,
    current_user: dict = Depends(get_current_user),
):
    """Set the default CLA for a designation under an entity."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit designation CLA")
    if cla < 0:
        raise HTTPException(status_code=400, detail="CLA must be >= 0")

    await db.designation_cla.update_one(
        {"entity_id": entity_id, "designation": designation},
        {"$set": {
            "entity_id": entity_id,
            "designation": designation,
            "cla": float(cla),
            "updated_by": current_user.get("user_id"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, "$setOnInsert": {"id": f"dcla_{uuid.uuid4().hex[:8]}"}},
        upsert=True,
    )
    return {"message": f"CLA for {designation} set to {cla}"}


@router.delete("/payroll/designation-cla")
async def delete_designation_cla(
    entity_id: str, designation: str,
    current_user: dict = Depends(get_current_user),
):
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can delete designation CLA")
    res = await db.designation_cla.delete_one({"entity_id": entity_id, "designation": designation})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Designation CLA not found")
    return {"message": "Deleted"}



# ==================== HOLIDAY CALENDAR (per entity) ====================

@router.get("/attendance/holidays")
async def list_holidays(
    entity_id: str,
    month: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List all approved holidays for an entity. If `month` (YYYY-MM) is provided, filter to that month."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view holiday calendar")
    query = {"entity_id": entity_id}
    if month:
        try:
            datetime.strptime(month + "-01", "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="month must be YYYY-MM")
        query["date"] = {"$gte": f"{month}-01", "$lte": f"{month}-{_calendar_days(month):02d}"}
    rows = await db.month_holidays.find(query, {"_id": 0}).sort("date", 1).to_list(2000)
    return rows


@router.post("/attendance/holidays")
async def add_holiday(
    entity_id: str,
    holiday_date: str,                    # YYYY-MM-DD
    label: Optional[str] = "Holiday",
    holiday_type: Optional[str] = "institute",  # weekly_off / public / institute
    current_user: dict = Depends(get_current_user),
):
    """Add a single date as a paid holiday for the entity. Idempotent (date unique per entity)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit holiday calendar")
    try:
        datetime.strptime(holiday_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="holiday_date must be YYYY-MM-DD")

    payload = {
        "entity_id": entity_id,
        "date": holiday_date,
        "label": label or "Holiday",
        "holiday_type": holiday_type or "institute",
        "updated_by": current_user.get("user_id"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.month_holidays.update_one(
        {"entity_id": entity_id, "date": holiday_date},
        {"$set": payload, "$setOnInsert": {"holiday_id": f"hol_{uuid.uuid4().hex[:8]}"}},
        upsert=True,
    )
    await log_audit(current_user, "add_holiday", "attendance", f"{entity_id}:{holiday_date}",
                    f"Holiday {holiday_date} ({label}) added for {entity_id}")
    return {"message": f"Holiday {holiday_date} ({label}) added"}


@router.post("/attendance/holidays/mark-sundays")
async def mark_sundays_as_holidays(
    entity_id: str, month: str,
    current_user: dict = Depends(get_current_user),
):
    """Convenience: mark ALL Sundays of the given month as approved 'weekly_off' holidays."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit holiday calendar")
    try:
        datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="month must be YYYY-MM")
    y, m = int(month[:4]), int(month[5:7])
    last = _calendar_days(month)
    added = 0
    for d in range(1, last + 1):
        dt = date(y, m, d)
        if dt.weekday() == 6:  # Sunday
            iso = dt.isoformat()
            res = await db.month_holidays.update_one(
                {"entity_id": entity_id, "date": iso},
                {"$set": {
                    "entity_id": entity_id, "date": iso,
                    "label": "Sunday", "holiday_type": "weekly_off",
                    "updated_by": current_user.get("user_id"),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }, "$setOnInsert": {"holiday_id": f"hol_{uuid.uuid4().hex[:8]}"}},
                upsert=True,
            )
            if res.upserted_id is not None:
                added += 1
    return {"message": f"Marked {added} new Sunday(s) for {month}", "added": added}


@router.delete("/attendance/holidays")
async def remove_holiday(
    entity_id: str, holiday_date: str,
    current_user: dict = Depends(get_current_user),
):
    """Remove a holiday by entity+date."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit holiday calendar")
    res = await db.month_holidays.delete_one({"entity_id": entity_id, "date": holiday_date})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Holiday not found")
    await log_audit(current_user, "remove_holiday", "attendance", f"{entity_id}:{holiday_date}",
                    f"Holiday {holiday_date} removed for {entity_id}")
    return {"message": f"Holiday {holiday_date} removed"}


# ==================== LATE-MARK POLICY ====================

@router.get("/attendance/late-mark-policy/{entity_id}")
async def get_late_mark_policy(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Get the late-mark → day-deduction policy for an entity. Defaults: 3 late marks = 1 day."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view late-mark policy")
    p = await _get_late_mark_policy(entity_id)
    return {"entity_id": entity_id, "ratio": p["ratio"],
            "description": f"Every {p['ratio']} late marks → 1 day deducted from payable days"}


@router.put("/attendance/late-mark-policy/{entity_id}")
async def set_late_mark_policy(
    entity_id: str, ratio: int,
    current_user: dict = Depends(get_current_user),
):
    """Set how many late marks equal one day's deduction (1 or more — no upper limit).
    Stored on the dedicated `entity_payroll_policy` collection (previously on geofence_configs)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit late-mark policy")
    if ratio < 1:
        raise HTTPException(status_code=400, detail="ratio must be at least 1")
    if ratio > 365:
        raise HTTPException(status_code=400, detail="ratio is too large")

    await db.entity_payroll_policy.update_one(
        {"entity_id": entity_id},
        {"$set": {
            "entity_id": entity_id,
            "late_to_day_ratio": int(ratio),
            "updated_by": current_user.get("user_id"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, "$setOnInsert": {"policy_id": f"epp_{uuid.uuid4().hex[:8]}",
                             "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    # Mirror to geofence_configs for legacy readers until we deprecate it fully
    await db.geofence_configs.update_one(
        {"entity_id": entity_id},
        {"$set": {"late_to_day_ratio": int(ratio)}},
    )
    await log_audit(
        current_user, "set_late_mark_policy", "attendance", entity_id,
        f"Late-mark ratio for {entity_id} set to {ratio}",
    )
    return {"message": f"Late-mark policy updated: every {ratio} late marks = 1 day deducted"}


# ==================== WEEKLY-OFF POLICY (per entity) ====================

@router.get("/attendance/weekly-off-policy/{entity_id}")
async def get_weekly_off_policy_route(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Which weekdays are paid weekly offs for this institute / branch."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view the weekly-off policy")
    p = await get_weekly_off_policy(entity_id)
    return {
        "entity_id": entity_id,
        **p,
        "text": policy_description(p),
        "weekday_names": WEEKDAY_NAMES,
        "saturday_rules": SATURDAY_RULES,
    }


@router.put("/attendance/weekly-off-policy/{entity_id}")
async def set_weekly_off_policy_route(
    entity_id: str, request: Request, current_user: dict = Depends(get_current_user),
):
    """Set the weekly-off policy. Body: {weekly_off_days: [0..6], saturday_rule: 'none|all|2_4|1_3'}.
    0 = Monday … 6 = Sunday. Applies to every employee of this entity from the next
    preview / recalculate onwards."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit the weekly-off policy")
    body = await request.json()
    days = body.get("weekly_off_days")
    if not isinstance(days, list):
        raise HTTPException(status_code=400, detail="weekly_off_days must be a list of 0-6 (Mon-Sun)")
    try:
        days = sorted({int(d) for d in days})
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="weekly_off_days must contain integers 0-6")
    if any(d < 0 or d > 6 for d in days):
        raise HTTPException(status_code=400, detail="weekly_off_days must be between 0 (Mon) and 6 (Sun)")
    if len(days) >= 7:
        raise HTTPException(status_code=400, detail="At least one working weekday is required")
    rule = (body.get("saturday_rule") or "none").lower()
    if rule not in SATURDAY_RULES:
        raise HTTPException(status_code=400, detail=f"saturday_rule must be one of {list(SATURDAY_RULES)}")

    await db.entity_payroll_policy.update_one(
        {"entity_id": entity_id},
        {"$set": {
            "entity_id": entity_id,
            "weekly_off_days": days,
            "saturday_rule": rule,
            "updated_by": current_user.get("user_id"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, "$setOnInsert": {"policy_id": f"epp_{uuid.uuid4().hex[:8]}",
                            "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    p = await get_weekly_off_policy(entity_id)
    await log_audit(current_user, "set_weekly_off_policy", "attendance", entity_id,
                    f"Weekly off for {entity_id} set to {policy_description(p)}")
    return {"message": f"Weekly off set to {policy_description(p)}", **p, "text": policy_description(p)}


# ==================== PER-DAY MANUAL DECISIONS (HR) ====================
#
# Real life throws cases the system cannot decide on its own: the staff member forgot to
# mark attendance, left after half a day, the biometric failed, the campus closed at noon.
# HR looks at those days and decides: count it as full-day present, count it as a half day
# (half deducted from the leave balance), mark it Leave Without Pay, mark it absent, or
# declare the date a holiday / weekly off. Whatever HR decides, the month still tallies:
# month days = present + paid leave + LWP + holidays + weekly offs + absent.

DAY_ACTIONS = ("present", "leave", "half_day", "half_day_lwp", "half_leave_lwp", "lwp", "absent", "holiday", "weekly_off", "working_day", "clear")
ENTITY_WIDE_ACTIONS = ("holiday", "weekly_off", "working_day")
MANUAL_REASON = "Decided by HR from Monthly Approval"


async def _restore_manual_day(emp_id: str, iso: str) -> int:
    """Undo an earlier manual decision for that date — leave balance is given back."""
    undone = 0
    leaves = await db.leave_requests.find(
        {"employee_id": emp_id, "manual_day_action": True,
         "start_date": iso, "end_date": iso}, {"_id": 0}).to_list(20)
    for lv in leaves:
        paid = float(lv.get("paid_days") or 0)
        if paid > 0 and not lv.get("lwp"):
            await db.leave_balances.update_one(
                {"employee_id": emp_id, "leave_type": lv.get("leave_type")},
                {"$inc": {"used": -paid, "balance": paid}})
        await db.leave_requests.delete_one({"leave_id": lv["leave_id"]})
        undone += 1
    rec = await db.attendance.find_one({"employee_id": emp_id, "date": iso}, {"_id": 0})
    if rec and rec.get("hr_day_action"):
        prev = (rec["hr_day_action"] or {}).get("prev") or {}
        if rec.get("manual_entry") and not prev.get("status"):
            await db.attendance.delete_one({"employee_id": emp_id, "date": iso})
        else:
            await db.attendance.update_one(
                {"employee_id": emp_id, "date": iso},
                {"$set": {"status": prev.get("status") or "absent", "half_day": prev.get("half_day")},
                 "$unset": {"hr_day_action": ""}})
        undone += 1
    return undone


async def _normal_approved_leave(emp_id: str, iso: str):
    """An approved leave that came through the normal apply/approve flow on that date."""
    return await db.leave_requests.find_one(
        {"employee_id": emp_id, "status": "approved", "manual_day_action": {"$ne": True},
         "start_date": {"$lte": iso}, "end_date": {"$gte": iso}},
        {"_id": 0, "leave_type": 1, "days": 1, "lwp": 1})


async def _set_day_attendance(entity_id, emp_id, iso, status, half, action, user, reason):
    rec = await db.attendance.find_one({"employee_id": emp_id, "date": iso}, {"_id": 0})
    prev = {"status": rec.get("status"), "half_day": rec.get("half_day")} if rec else {}
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.attendance.update_one(
        {"employee_id": emp_id, "date": iso},
        {"$set": {"status": status, "half_day": half, "requires_approval": False,
                  "hr_day_action": {"action": action, "reason": reason or MANUAL_REASON,
                                    "by": user.get("name") or user.get("email"),
                                    "by_id": user.get("user_id"), "at": now_iso, "prev": prev}},
         "$setOnInsert": {"attendance_id": f"att_{uuid.uuid4().hex[:10]}",
                          "entity_id": entity_id, "manual_entry": True, "created_at": now_iso}},
        upsert=True)


async def _create_manual_leave(entity_id, emp, iso, leave_type, days, lwp, user, reason):
    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "leave_id": f"leave_{uuid.uuid4().hex[:10]}",
        "employee_id": emp["employee_id"],
        "employee_name": full_name(emp),
        "department": emp.get("department", ""),
        "entity_id": entity_id,
        "leave_type": leave_type,
        "start_date": iso, "end_date": iso, "days": days,
        "half_day": days == 0.5,
        "reason": reason or MANUAL_REASON,
        "status": "approved", "current_approval_level": "completed",
        "lwp": bool(lwp),
        "paid_days": 0.0 if lwp else days,
        "unpaid_days": days if lwp else 0.0,
        "manual_day_action": True,
        "approved_by": user.get("user_id"),
        "approval_history": [{"level": "HR", "action": "approved_lwp" if lwp else "approved",
                              "by": user.get("name") or user.get("email"), "at": now_iso,
                              "comment": reason or MANUAL_REASON}],
        "created_at": now_iso, "updated_at": now_iso,
    }
    await db.leave_requests.insert_one(doc)
    if not lwp:
        await db.leave_balances.update_one(
            {"employee_id": emp["employee_id"], "leave_type": leave_type},
            {"$inc": {"used": days, "balance": -days},
             "$setOnInsert": {"employee_id": emp["employee_id"], "leave_type": leave_type,
                              "total": 0}},
            upsert=True)


async def _upsert_calendar_date(entity_id, iso, holiday_type, label, user):
    """holiday / weekly_off / working_day marking for the whole entity."""
    if holiday_type == "working_day":
        await db.month_holidays.delete_many({"entity_id": entity_id, "date": iso})
        cal = await month_calendar(entity_id, iso[:7])
        if iso in cal["policy_week_off_dates"]:
            await db.month_holidays.insert_one({
                "holiday_id": f"hol_{uuid.uuid4().hex[:8]}", "entity_id": entity_id, "date": iso,
                "label": label or "Working Day", "holiday_type": "working_day",
                "updated_by": user.get("user_id"),
                "updated_at": datetime.now(timezone.utc).isoformat()})
        return
    await db.month_holidays.update_one(
        {"entity_id": entity_id, "date": iso},
        {"$set": {"entity_id": entity_id, "date": iso, "label": label,
                  "holiday_type": holiday_type, "updated_by": user.get("user_id"),
                  "updated_at": datetime.now(timezone.utc).isoformat()},
         "$setOnInsert": {"holiday_id": f"hol_{uuid.uuid4().hex[:8]}"}},
        upsert=True)


@router.post("/attendance/monthly-approval/{entity_id}/{month}/day-action")
async def decide_unaccounted_days(
    entity_id: str, month: str, request: Request,
    current_user: dict = Depends(get_current_user),
):
    """HR decides what a day means, for the cases the system cannot judge.

    Body: {
      "action": "present" | "half_day" | "lwp" | "absent" | "clear"
                | "holiday" | "weekly_off" | "working_day",
      "dates": ["YYYY-MM-DD", ...],
      "employee_id": "EMP..."   (required for the per-employee actions),
      "leave_type": "Casual Leave"  (half_day — the balance it is deducted from),
      "label": "Diwali"             (holiday / weekly_off label),
      "reason": "free text"
    }
    present   → full-day present, nothing deducted from any leave balance
    half_day  → 0.5 present + 0.5 approved paid leave (deducted from the chosen balance)
    lwp       → approved Leave Without Pay, balance untouched, day NOT payable
    absent    → unpaid absence on record, day NOT payable
    clear     → undo an earlier manual decision (leave balance given back)
    holiday / weekly_off / working_day → whole-institute calendar marking
    """
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can decide attendance days")
    body = await request.json()
    action = (body.get("action") or "").lower()
    if action not in DAY_ACTIONS:
        raise HTTPException(status_code=400, detail=f"action must be one of {list(DAY_ACTIONS)}")
    dates = body.get("dates") or []
    if not isinstance(dates, list) or not dates:
        raise HTTPException(status_code=400, detail="Select at least one date")
    for d in dates:
        try:
            datetime.strptime(str(d), "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail=f"{d} is not a valid YYYY-MM-DD date")
        if not str(d).startswith(month):
            raise HTTPException(status_code=400, detail=f"{d} is outside {month}")

    locked = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month, "locked": True}, {"_id": 0, "month": 1})
    if locked:
        raise HTTPException(status_code=409,
                            detail=f"{month} is locked. Unlock the month before changing days.")

    reason = (body.get("reason") or "").strip()
    dates = sorted(set(str(d) for d in dates))

    # ---- whole-institute calendar actions ----
    if action in ENTITY_WIDE_ACTIONS:
        default_label = {"holiday": "Holiday", "weekly_off": "Weekly Off",
                         "working_day": "Working Day"}[action]
        label = (body.get("label") or "").strip() or default_label
        for iso in dates:
            await _upsert_calendar_date(entity_id, iso, action, label, current_user)
        await log_audit(current_user, f"mark_{action}", "attendance", f"{entity_id}:{month}",
                        f"{len(dates)} date(s) marked {default_label} for {entity_id}")
        return {"message": f"{len(dates)} date(s) marked as {default_label} for the whole institute",
                "applied": len(dates), "blocked": []}

    # ---- per-employee actions ----
    emp_id = body.get("employee_id")
    if not emp_id:
        raise HTTPException(status_code=400, detail="employee_id is required for this action")
    emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if emp.get("entity_id") != entity_id:
        raise HTTPException(status_code=403,
                            detail="That staff member does not belong to this institute / branch")

    leave_type = (body.get("leave_type") or "Casual Leave").strip()
    applied, blocked = 0, []
    for iso in dates:
        await _restore_manual_day(emp_id, iso)
        if action == "clear":
            applied += 1
            continue
        clash = await _normal_approved_leave(emp_id, iso)
        if clash:
            blocked.append({"date": iso,
                            "reason": f"Already has an approved {clash.get('leave_type')} leave — "
                                      "change or cancel that leave first"})
            continue
        if action == "present":
            await _set_day_attendance(entity_id, emp_id, iso, "present", None,
                                      action, current_user, reason)
        elif action == "leave":
            # Full-day approved paid leave of the chosen type (1 day off that balance).
            await _create_manual_leave(entity_id, emp, iso, leave_type, 1.0, False,
                                       current_user, reason)
        elif action == "half_day":
            await _set_day_attendance(entity_id, emp_id, iso, "present", True,
                                      action, current_user, reason)
            await _create_manual_leave(entity_id, emp, iso, leave_type, 0.5, False,
                                       current_user, reason)
        elif action == "half_day_lwp":
            # Half the day worked (paid) + half the day Leave Without Pay (unpaid).
            await _set_day_attendance(entity_id, emp_id, iso, "present", True,
                                      action, current_user, reason)
            await _create_manual_leave(entity_id, emp, iso, "Leave Without Pay", 0.5, True,
                                       current_user, reason)
        elif action == "half_leave_lwp":
            # Half paid leave (off the chosen balance) + half Leave Without Pay — no work.
            await _create_manual_leave(entity_id, emp, iso, leave_type, 0.5, False,
                                       current_user, reason)
            await _create_manual_leave(entity_id, emp, iso, "Leave Without Pay", 0.5, True,
                                       current_user, reason)
        elif action == "lwp":
            await _create_manual_leave(entity_id, emp, iso, "Leave Without Pay", 1.0, True,
                                       current_user, reason)
        elif action == "absent":
            await _set_day_attendance(entity_id, emp_id, iso, "absent", None,
                                      action, current_user, reason)
        applied += 1

    verb = {"present": "marked full-day present",
            "leave": f"marked full-day leave (1 day deducted from {leave_type})",
            "half_day": f"marked half day (0.5 deducted from {leave_type})",
            "half_day_lwp": "marked half day worked + half day Leave Without Pay",
            "half_leave_lwp": f"marked half leave ({leave_type}) + half Leave Without Pay",
            "lwp": "marked Leave Without Pay",
            "absent": "marked absent (unpaid)",
            "clear": "reset to the system calculation"}[action]
    await log_audit(current_user, f"day_action_{action}", "attendance", f"{emp_id}:{month}",
                    f"{applied} day(s) {verb} for {emp_id}")
    date_lbl = ", ".join(dates) if len(dates) <= 3 else f"{dates[0]} … {dates[-1]} ({len(dates)} days)"
    msg = f"{applied} day(s) {verb} — {date_lbl}"
    if blocked:
        msg += f" — {len(blocked)} skipped (already on approved leave)"
    return {"message": msg, "applied": applied, "blocked": blocked}


@router.post("/attendance/monthly-approval/{entity_id}/{month}/mark-lwp")
async def mark_days_leave_without_pay(
    entity_id: str, month: str, request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Shortcut kept for the Mark-LWP button: records the day as approved Leave Without Pay.
    Leave balance is NEVER touched — the day simply stays out of net payable days.
    """
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can mark Leave Without Pay")
    body = await request.json()
    emp_id = body.get("employee_id")
    dates = body.get("dates") or []
    if not emp_id or not isinstance(dates, list) or not dates:
        raise HTTPException(status_code=400, detail="employee_id and a non-empty dates list are required")
    emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if emp.get("entity_id") != entity_id:
        raise HTTPException(status_code=403,
                            detail="That staff member does not belong to this institute / branch")
    locked = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month, "locked": True}, {"_id": 0, "month": 1})
    if locked:
        raise HTTPException(status_code=409,
                            detail=f"{month} is locked. Unlock the month before marking Leave Without Pay.")

    created, skipped = 0, 0
    for d in sorted(set(dates)):
        try:
            datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail=f"{d} is not a valid YYYY-MM-DD date")
        if not d.startswith(month):
            raise HTTPException(status_code=400, detail=f"{d} is outside {month}")
        if await db.leave_requests.find_one(
                {"employee_id": emp_id, "status": "approved",
                 "start_date": {"$lte": d}, "end_date": {"$gte": d}}, {"_id": 0, "leave_id": 1}):
            skipped += 1
            continue
        await _create_manual_leave(entity_id, emp, d, "Leave Without Pay", 1.0, True,
                                   current_user, "Marked Leave Without Pay from Monthly Approval")
        created += 1

    await log_audit(current_user, "mark_lwp", "attendance", f"{emp_id}:{month}",
                    f"Marked {created} day(s) as Leave Without Pay for {emp_id} in {month}")
    return {"message": f"{created} day(s) marked Leave Without Pay"
                       + (f", {skipped} already had an approved leave" if skipped else ""),
            "created": created, "skipped": skipped}
