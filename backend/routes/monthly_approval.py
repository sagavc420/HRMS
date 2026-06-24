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
from fastapi import APIRouter, HTTPException, Depends
from typing import Optional
from datetime import datetime, timezone, date, timedelta
import uuid
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from models import MonthlyAttendanceApproval
from routes.payroll import _count_approved_leave_days  # noqa: E402

logger = logging.getLogger(__name__)
router = APIRouter()


def _is_hr(user: dict) -> bool:
    return (user.get("role") or "").lower() in ("super_admin", "admin", "hr")


def _calendar_days(month: str) -> int:
    import calendar
    y, m = int(month[:4]), int(month[5:7])
    return calendar.monthrange(y, m)[1]


def _count_weekdays(month: str) -> int:
    """Default 'working days' = Mon-Sat (Sun is weekly off). HR can override per institute."""
    days = _calendar_days(month)
    y, m = int(month[:4]), int(month[5:7])
    return sum(1 for d in range(1, days + 1) if date(y, m, d).weekday() != 6)


async def _build_snapshot(entity_id: str, month: str, working_days: int):
    """Build an attendance snapshot for ALL active employees of an entity for the given month."""
    month_start = f"{month}-01"
    last_day = _calendar_days(month)
    month_end = f"{month}-{last_day:02d}"

    employees = await db.employees.find(
        {"entity_id": entity_id, "is_active": {"$ne": False}}, {"_id": 0}
    ).to_list(5000)

    snapshot = []
    for emp in employees:
        emp_id = emp["employee_id"]
        records = await db.attendance.find(
            {"employee_id": emp_id, "date": {"$gte": month_start, "$lte": month_end}},
            {"_id": 0},
        ).to_list(40)
        present_days = sum(1 for r in records if r.get("status") == "present")
        half_days = sum(0.5 for r in records if r.get("half_day"))
        late_marks = sum(1 for r in records if r.get("late_mark"))
        approved_leave_days = await _count_approved_leave_days(emp_id, month)
        payable_days = round(present_days + approved_leave_days, 1)
        snapshot.append({
            "employee_id": emp_id,
            "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "salary_type": emp.get("salary_type", "breakdown"),
            "working_days": working_days,
            "present_days": present_days,
            "half_days": half_days,
            "late_marks": late_marks,
            "approved_leave_days": approved_leave_days,
            "payable_days": payable_days,
            "unapproved_absent_days": max(0, round(working_days - payable_days, 1)),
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

    # Default working days = Mon–Sat for the month
    working_days = (locked.get("working_days") if locked else None) or _count_weekdays(month)
    preview = await _build_snapshot(entity_id, month, working_days)

    # Has any payroll already been generated against this month? If yes, unlock is blocked.
    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})

    return {
        "entity_id": entity_id,
        "month": month,
        "default_working_days": _count_weekdays(month),
        "calendar_days": _calendar_days(month),
        "locked": locked,
        "preview": preview,
        "payroll_already_generated": payroll_count,
    }


@router.post("/attendance/monthly-approval/{entity_id}/{month}/approve")
async def approve_monthly_attendance(
    entity_id: str, month: str,
    working_days: Optional[int] = None,
    notes: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Lock the month's attendance snapshot. HR-confirmed working_days override is optional."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can approve monthly attendance")

    try:
        datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Month must be YYYY-MM")

    # Don't allow re-locking if payroll has already been generated — unlock first
    payroll_count = await db.payroll.count_documents({"entity_id": entity_id, "month": month})
    if payroll_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{payroll_count} payroll record(s) already generated for {month}. "
                "Please delete those payroll records first, then re-approve."
            ),
        )

    wd = int(working_days) if working_days else _count_weekdays(month)
    if wd <= 0 or wd > 31:
        raise HTTPException(status_code=400, detail="working_days must be between 1 and 31")

    snapshot = await _build_snapshot(entity_id, month, wd)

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
