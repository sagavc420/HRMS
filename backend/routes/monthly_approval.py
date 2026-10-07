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
from typing import Optional, Any
from datetime import datetime, timezone, date, timedelta
import uuid
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from models import MonthlyAttendanceApproval
from routes.payroll import _count_approved_leave_days, _count_lwp_days, PAID_LEAVE_TYPES  # noqa: E402

logger = logging.getLogger(__name__)
router = APIRouter()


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


async def _leave_fraction_by_date(emp_id: str, month_start: str, month_end: str) -> dict:
    """Per-date approved PAID leave fraction (0.5 for half-day, 1.0 full).
    Used to cap the attendance contribution so present + leave on the SAME
    date never exceeds 1.0 (e.g. worked half day + approved half-day leave = 1.0)."""
    from datetime import date as _date, timedelta as _td
    leaves = await db.leave_requests.find({
        "employee_id": emp_id, "status": "approved",
        "start_date": {"$lte": month_end}, "end_date": {"$gte": month_start},
    }, {"_id": 0, "leave_type": 1, "start_date": 1, "end_date": 1, "days": 1, "half_day": 1}).to_list(200)
    frac: dict = {}
    for lv in leaves:
        if lv.get("leave_type") not in PAID_LEAVE_TYPES:
            continue
        f = 0.5 if (lv.get("half_day") or float(lv.get("days") or 1) == 0.5) else 1.0
        try:
            cur = _date.fromisoformat(max(lv["start_date"], month_start))
            end = _date.fromisoformat(min(lv["end_date"], month_end))
            while cur <= end:
                ds = cur.isoformat()
                frac[ds] = min(1.0, frac.get(ds, 0.0) + f)
                cur += _td(days=1)
        except (ValueError, KeyError):
            pass
    return frac


async def _leave_days_by_type(emp_id: str, month_start: str, month_end: str, month: str) -> dict:
    """Approved leave days in the month split BY LEAVE TYPE (paid types only, plus an
    explicit 'Leave Without Pay' bucket) so HR can see the decomposition."""
    from datetime import date as _date, timedelta as _td
    leaves = await db.leave_requests.find({
        "employee_id": emp_id, "status": "approved",
        "start_date": {"$lte": month_end}, "end_date": {"$gte": month_start},
    }, {"_id": 0, "leave_type": 1, "start_date": 1, "end_date": 1, "days": 1,
        "half_day": 1, "paid_days": 1, "unpaid_days": 1, "lwp": 1}).to_list(300)
    out: dict = {}
    for lv in leaves:
        try:
            cur = _date.fromisoformat(max(lv["start_date"], month_start))
            end = _date.fromisoformat(min(lv["end_date"], month_end))
            dates_in_month = (end - cur).days + 1
        except (ValueError, KeyError):
            dates_in_month = float(lv.get("days") or 0)
        if lv.get("half_day") or float(lv.get("days") or 1) == 0.5:
            days = 0.5
        else:
            days = max(0, dates_in_month)
        if lv.get("lwp"):
            out["Leave Without Pay"] = round(out.get("Leave Without Pay", 0) + days, 1)
            continue
        if lv.get("paid_days") is not None:
            days = min(days, float(lv["paid_days"]))
        if days <= 0:
            continue
        lt = lv.get("leave_type") or "Leave"
        out[lt] = round(out.get(lt, 0) + days, 1)
    return out


def _week_off_count(month: str, holidays: set) -> int:
    """Sundays in the month that are not already counted as a declared holiday."""
    import calendar as _cal
    year, mon = int(month[:4]), int(month[5:7])
    n = 0
    for d in range(1, _cal.monthrange(year, mon)[1] + 1):
        ds = f"{month}-{d:02d}"
        if _cal.weekday(year, mon, d) == 6 and ds not in holidays:
            n += 1
    return n


async def _build_snapshot(entity_id: str, month: str, working_days: int, overrides: dict = None):
    """Build attendance snapshot for ALL active employees of an entity for the given month.

    Args:
        entity_id, month: scope.
        working_days: total working days (= calendar_days − approved_holidays unless HR overrode).
        overrides: optional dict {employee_id: {present_days?, approved_leave_days?, late_marks?, paid_holidays?, working_days?}}
          — applied AFTER auto-calculation so HR edits win.

    payable_days formula:
        payable_days = present_days
                     + approved_leave_days
                     + paid_holiday_days
                     − (late_marks // late_ratio)
    """
    month_start = f"{month}-01"
    last_day = _calendar_days(month)
    month_end = f"{month}-{last_day:02d}"
    overrides = overrides or {}

    employees = await db.employees.find(
        {"entity_id": entity_id, "is_active": {"$ne": False}}, {"_id": 0}
    ).to_list(5000)
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))

    paid_holidays = await _get_holidays_set(entity_id, month)
    paid_holiday_count = len(paid_holidays)
    policy = await _get_late_mark_policy(entity_id)
    ratio = policy["ratio"]

    snapshot = []
    for emp in employees:
        emp_id = emp["employee_id"]
        records = await db.attendance.find(
            {"employee_id": emp_id, "date": {"$gte": month_start, "$lte": month_end}},
            {"_id": 0},
        ).to_list(200)
        # DEDUPE BY DATE — duplicate records for the same day must count ONCE
        # (a full-day record wins over a half-day one). Prevents present > days-in-month.
        per_date, late_dates, half_dates = {}, set(), set()
        for r in records:
            d = r.get("date")
            if r.get("late_mark"):
                late_dates.add(d)
            if r.get("half_day"):
                half_dates.add(d)
            if r.get("status") != "present" or d in paid_holidays:
                continue
            per_date[d] = max(per_date.get(d, 0.0), 0.5 if r.get("half_day") else 1.0)
        # A date can total at most 1.0 across attendance + approved leave:
        # worked half day + approved half-day leave = 0.5 present + 0.5 leave.
        leave_frac = await _leave_fraction_by_date(emp_id, month_start, month_end)
        raw_per_date = dict(per_date)   # before the same-day leave capping (Monthly Report view)
        for d in list(per_date.keys()):
            per_date[d] = min(per_date[d], max(0.0, 1.0 - leave_frac.get(d, 0.0)))
        present_days = round(sum(per_date.values()), 1)
        half_days = 0.5 * len(half_dates)
        late_marks = len(late_dates)
        approved_leave_days = await _count_approved_leave_days(emp_id, month)
        # Leave Without Pay days — excluded from payable days, shown for reference
        lwp_days = await _count_lwp_days(emp_id, month)

        # ---- Decomposition + "why does this differ from the Monthly Report?" notes ----
        # raw_present = what the Monthly Report tab shows (one day per attendance record,
        # uncapped). Here a day shared with a half-day leave is split 0.5 worked + 0.5 leave,
        # which is why the two tabs can read 23 vs 22.5 for the SAME total payable day.
        raw_present = round(sum(raw_per_date.values()), 1)
        adjustments = []
        for d, v in sorted(raw_per_date.items()):
            capped = per_date.get(d, 0.0)
            if round(capped, 2) != round(v, 2):
                lf = leave_frac.get(d, 0.0)
                adjustments.append({
                    "date": d,
                    "note": (f"Worked {v} day but a {lf} day approved leave also falls on this date — "
                             f"counted as {capped} present + {lf} leave (total 1 payable day)"),
                })
        leave_by_type = await _leave_days_by_type(emp_id, month_start, month_end, month)
        week_off_days = _week_off_count(month, paid_holidays)

        # Per-employee override (HR edits applied last)
        ov = overrides.get(emp_id, {})
        emp_working = int(ov.get("working_days") or working_days)
        emp_present = round(float(ov["present_days"]), 1) if "present_days" in ov and ov["present_days"] is not None else present_days
        emp_leaves = float(ov["approved_leave_days"]) if "approved_leave_days" in ov and ov["approved_leave_days"] is not None else approved_leave_days
        emp_late = int(ov["late_marks"]) if "late_marks" in ov else late_marks
        emp_paid_holidays = int(ov["paid_holidays"]) if "paid_holidays" in ov else paid_holiday_count

        late_deduction = emp_late // ratio
        # Present can never exceed the month's working days (guards bad overrides/legacy data)
        emp_present = min(emp_present, float(emp_working or working_days))
        payable_days = max(0.0, round(emp_present + emp_leaves + emp_paid_holidays - late_deduction, 1))

        snapshot.append({
            "employee_id": emp_id,
            "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "salary_type": emp.get("salary_type", "breakdown"),
            "working_days": emp_working,
            "present_days": emp_present,
            "half_days": half_days,
            "late_marks": emp_late,
            "late_deduction": late_deduction,
            "approved_leave_days": emp_leaves,
            "lwp_days": lwp_days,
            "paid_holidays": emp_paid_holidays,
            "payable_days": payable_days,
            "unapproved_absent_days": max(0, round(emp_working - payable_days, 1)),
            "has_override": bool(ov),
            # ---- transparency block ----
            "attendance_present_raw": raw_present,
            "week_off_days": week_off_days,
            "leave_by_type": leave_by_type,
            "absent_days": max(0.0, round(emp_working - emp_present - emp_leaves - lwp_days - emp_paid_holidays, 1)),
            "adjustments": adjustments,
            "calc_note": (f"{emp_present} present + {emp_leaves} approved leave + {emp_paid_holidays} paid holiday"
                          f"{f' − {late_deduction} late deduction' if late_deduction else ''}"
                          f" = {payable_days} payable day(s) of {emp_working}"
                          + (f"; {lwp_days} day(s) leave without pay (unpaid)" if lwp_days else "")),
            "report_match": round(raw_present, 1) == round(emp_present, 1),
        })
    return snapshot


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

    # Default working days = calendar_days − approved_holidays
    holidays = await _get_holidays_set(entity_id, month)
    calendar_days = _calendar_days(month)
    default_wd = max(1, calendar_days - len(holidays))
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
                    "present_days": e.get("present_days"),
                    "approved_leave_days": e.get("approved_leave_days"),
                    "late_marks": e.get("late_marks"),
                    "paid_holidays": e.get("paid_holidays"),
                    "working_days": e.get("working_days"),
                }

    preview = await _build_snapshot(entity_id, month, working_days, overrides=overrides_map)

    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    policy = await _get_late_mark_policy(entity_id)

    return {
        "entity_id": entity_id,
        "month": month,
        "default_working_days": default_wd,
        "calendar_days": calendar_days,
        "approved_holiday_count": len(holidays),
        "approved_holidays": sorted(holidays),
        "late_to_day_ratio": policy["ratio"],
        "locked": locked,
        "preview": preview,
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

    # Default working_days = calendar_days − approved_holiday_count unless HR overrode
    holidays = await _get_holidays_set(entity_id, month)
    default_wd = max(1, _calendar_days(month) - len(holidays))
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
                    overrides_map[eid] = {k: ov[k] for k in
                        ("present_days", "approved_leave_days", "late_marks", "paid_holidays", "working_days")
                        if k in ov}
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
                overrides_map[eid] = {
                    k: e.get(k) for k in
                    ("present_days", "approved_leave_days", "late_marks", "paid_holidays", "working_days")
                    if e.get(k) is not None
                }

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
    holidays = await _get_holidays_set(entity_id, month)
    default_wd = max(1, _calendar_days(month) - len(holidays))
    wd = int((existing or {}).get("working_days") or default_wd)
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
    """Set how many late marks equal one day's deduction (1-10). Stored on the
    dedicated `entity_payroll_policy` collection (previously stored on geofence_configs)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit late-mark policy")
    if ratio < 1 or ratio > 10:
        raise HTTPException(status_code=400, detail="ratio must be between 1 and 10")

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
