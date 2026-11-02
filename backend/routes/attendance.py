from fastapi import APIRouter, HTTPException, Depends, Request
from typing import List, Optional
from datetime import datetime, timezone, timedelta
import uuid
import math
import logging

from database import db
from auth import get_current_user, require_permission, check_permission
from helpers.entity_tree import get_descendant_entity_ids, find_effective_geofence
from helpers.audit import log_audit
from helpers.names import full_name
from helpers.calendar_policy import month_calendar


async def _hod_departments(current_user: dict) -> list:
    """Every department this user heads (own department + departments mapped to them)."""
    names = set()
    if current_user.get("department"):
        names.add(current_user["department"])
    ids = [v for v in (current_user.get("user_id"), current_user.get("employee_id"),
                       current_user.get("email")) if v]
    if ids:
        docs = await db.departments.find(
            {"$or": [{"hod_id": {"$in": ids}}, {"hod_email": {"$in": ids}}]},
            {"_id": 0, "name": 1}).to_list(200)
        names.update(d["name"] for d in docs if d.get("name"))
    return sorted(names)
from models import (Attendance, AttendanceCreate, BiometricMarkAttendance, GeoCheckIn,
                    GeoFenceConfig, GeoFenceConfigUpdate)

IST = timezone(timedelta(hours=5, minutes=30))

def now_ist():
    return datetime.now(IST)

logger = logging.getLogger(__name__)
router = APIRouter()


def haversine(lat1, lon1, lat2, lon2):
    """Calculate distance in meters between two lat/lng points."""
    R = 6371000
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ==================== GEO-FENCE CONFIGURATION ====================

@router.get("/geofence/{entity_id}")
async def get_geofence_config(entity_id: str, current_user: dict = Depends(get_current_user)):
    config = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0})
    if not config:
        default = GeoFenceConfig(entity_id=entity_id, enabled=False)
        d = default.model_dump()
        d["updated_at"] = d["updated_at"].isoformat()
        return d
    return config


@router.put("/geofence/{entity_id}")
async def update_geofence_config(entity_id: str, data: GeoFenceConfigUpdate, current_user: dict = Depends(get_current_user)):
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr", "institute_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin/Institute-Admin can configure geo-fence")

    # Scope: HR / institute-admin / branch-admin can only edit geo-fence for their own
    # institute (or descendants). Super-admin/admin bypass the check.
    if role not in ("super_admin", "admin"):
        caller_entity = current_user.get("entity_id")
        if not caller_entity:
            raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
        allowed_ids = await get_descendant_entity_ids(caller_entity)
        if entity_id not in allowed_ids:
            raise HTTPException(status_code=403, detail="You can only configure geo-fence for your own institute/branch.")

    update = {k: v for k, v in data.model_dump().items() if v is not None}
    update["updated_by"] = current_user["user_id"]
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.geofence_configs.update_one(
        {"entity_id": entity_id},
        {"$set": update, "$setOnInsert": {"config_id": f"geo_{uuid.uuid4().hex[:8]}", "entity_id": entity_id}},
        upsert=True
    )
    config = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0})
    return config


# ==================== GEO CHECK-IN / CHECK-OUT ====================

@router.post("/attendance/geo-checkin")
async def geo_check_in(data: GeoCheckIn, current_user: dict = Depends(get_current_user)):
    """Employee checks in with their GPS location."""
    employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee profile not found for this user")

    entity_id = employee["entity_id"]
    today = now_ist().strftime("%Y-%m-%d")
    now_time = now_ist().strftime("%H:%M:%S")

    existing = await db.attendance.find_one({
        "employee_id": employee["employee_id"],
        "date": today,
        "check_out": {"$exists": True, "$ne": None}
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="You have already checked in and out today")

    existing_checkin = await db.attendance.find_one({
        "employee_id": employee["employee_id"],
        "date": today,
        "check_in": {"$exists": True, "$ne": None},
        "$or": [{"check_out": None}, {"check_out": {"$exists": False}}]
    }, {"_id": 0})

    geofence = await find_effective_geofence(entity_id)
    distance = None
    inside = True
    late = False

    if geofence and geofence.get("enabled"):
        distance = haversine(data.latitude, data.longitude, geofence["latitude"], geofence["longitude"])
        inside = distance <= geofence.get("radius", 300)
        if geofence.get("strict_mode") and not inside:
            raise HTTPException(
                status_code=403,
                detail=f"Check-in rejected. You are {int(distance)}m from campus (limit: {geofence['radius']}m). Strict mode is enabled."
            )
        grace = geofence.get("grace_period", 10)
        work_start = geofence.get("work_start_time", "09:00")
        # Per-employee override — if set, use it instead of institute default work_start_time.
        # This lets some staff check-in later without a late mark (e.g., 10:30 for admin staff).
        emp_late_cutoff = employee.get("late_check_in_after")
        if emp_late_cutoff:
            work_start = emp_late_cutoff
            grace = 0  # override already IS the cutoff — no additional grace on top
        try:
            start_dt = datetime.strptime(work_start, "%H:%M")
            grace_dt = start_dt + timedelta(minutes=grace)
            now_dt = datetime.strptime(now_time[:5], "%H:%M")
            if now_dt > grace_dt:
                late = True
        except Exception:
            pass

    if existing_checkin:
        work_hours = 0
        try:
            ci = datetime.strptime(existing_checkin["check_in"], "%H:%M:%S")
            co = datetime.strptime(now_time, "%H:%M:%S")
            work_hours = round((co - ci).seconds / 3600, 2)
        except Exception:
            pass
        await db.attendance.update_one(
            {"attendance_id": existing_checkin["attendance_id"]},
            {"$set": {"check_out": now_time, "work_hours": work_hours, "status": "present"}}
        )
        record = await db.attendance.find_one({"attendance_id": existing_checkin["attendance_id"]}, {"_id": 0})
        return {"action": "check_out", "record": record, "distance": int(distance) if distance else None, "inside_geofence": inside}

    att = Attendance(
        employee_id=employee["employee_id"],
        entity_id=entity_id,
        date=today,
        check_in=now_time,
        status="present",
        attendance_type="geo",
        late_mark=late,
        latitude=data.latitude,
        longitude=data.longitude,
        distance_from_campus=round(distance, 1) if distance else None,
        inside_geofence=inside,
        marked_by=current_user["user_id"]
    )
    att_dict = att.model_dump()
    att_dict["created_at"] = att_dict["created_at"].isoformat()
    await db.attendance.insert_one(att_dict)
    att_dict.pop("_id", None)
    return {"action": "check_in", "record": att_dict, "distance": int(distance) if distance else None, "inside_geofence": inside, "late_mark": late}


@router.get("/attendance/my-status")
async def get_my_attendance_status(current_user: dict = Depends(get_current_user)):
    """Get current user's attendance status for today."""
    employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not employee:
        return {"has_employee_profile": False, "status": "no_profile"}

    today = now_ist().strftime("%Y-%m-%d")
    record = await db.attendance.find_one(
        {"employee_id": employee["employee_id"], "date": today},
        {"_id": 0}
    )
    geofence = await find_effective_geofence(employee["entity_id"])

    return {
        "has_employee_profile": True,
        "employee_id": employee["employee_id"],
        "entity_id": employee["entity_id"],
        "today_record": record,
        "geofence_enabled": bool(geofence and geofence.get("enabled")),
        "status": "checked_out" if record and record.get("check_out") else ("checked_in" if record and record.get("check_in") else "not_checked_in")
    }


# ==================== BIOMETRIC / HR MANUAL MARKING ====================

@router.post("/attendance/biometric")
async def mark_biometric_attendance(data: BiometricMarkAttendance, current_user: dict = Depends(get_current_user)):
    """HR marks attendance for employees without mobile (biometric/manual)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can mark biometric attendance")

    employee = await db.employees.find_one({"employee_id": data.employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")

    existing = await db.attendance.find_one({"employee_id": data.employee_id, "date": data.date}, {"_id": 0})
    if existing:
        update_fields = {"status": data.status, "attendance_type": "biometric", "marked_by": current_user["user_id"]}
        if data.check_in:
            update_fields["check_in"] = data.check_in
        if data.check_out:
            update_fields["check_out"] = data.check_out
            if data.check_in or existing.get("check_in"):
                try:
                    ci = datetime.strptime(data.check_in or existing["check_in"], "%H:%M:%S")
                    co = datetime.strptime(data.check_out, "%H:%M:%S")
                    update_fields["work_hours"] = round((co - ci).seconds / 3600, 2)
                except Exception:
                    pass
        if data.remarks:
            update_fields["remarks"] = data.remarks
        await db.attendance.update_one({"attendance_id": existing["attendance_id"]}, {"$set": update_fields})
        record = await db.attendance.find_one({"attendance_id": existing["attendance_id"]}, {"_id": 0})
        return {"message": "Attendance updated", "record": record}

    work_hours = 0
    if data.check_in and data.check_out:
        try:
            ci = datetime.strptime(data.check_in, "%H:%M:%S")
            co = datetime.strptime(data.check_out, "%H:%M:%S")
            work_hours = round((co - ci).seconds / 3600, 2)
        except Exception:
            pass

    att = Attendance(
        employee_id=data.employee_id,
        entity_id=employee["entity_id"],
        date=data.date,
        check_in=data.check_in or "09:00:00",
        check_out=data.check_out,
        status=data.status,
        attendance_type="biometric",
        work_hours=work_hours,
        remarks=data.remarks,
        marked_by=current_user["user_id"]
    )
    att_dict = att.model_dump()
    att_dict["created_at"] = att_dict["created_at"].isoformat()
    await db.attendance.insert_one(att_dict)
    att_dict.pop("_id", None)
    return {"message": "Attendance marked", "record": att_dict}


@router.post("/attendance/biometric/bulk")
async def bulk_biometric_attendance(entries: List[BiometricMarkAttendance], current_user: dict = Depends(get_current_user)):
    """HR marks attendance for multiple employees at once."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can mark biometric attendance")

    results = {"created": 0, "updated": 0, "errors": []}
    for entry in entries:
        try:
            employee = await db.employees.find_one({"employee_id": entry.employee_id}, {"_id": 0})
            if not employee:
                results["errors"].append(f"{entry.employee_id}: not found")
                continue

            existing = await db.attendance.find_one({"employee_id": entry.employee_id, "date": entry.date}, {"_id": 0})
            if existing:
                await db.attendance.update_one(
                    {"attendance_id": existing["attendance_id"]},
                    {"$set": {"status": entry.status, "attendance_type": "biometric", "marked_by": current_user["user_id"],
                              "remarks": entry.remarks or existing.get("remarks")}}
                )
                results["updated"] += 1
            else:
                att = Attendance(
                    employee_id=entry.employee_id,
                    entity_id=employee["entity_id"],
                    date=entry.date,
                    check_in=entry.check_in or "09:00:00",
                    check_out=entry.check_out,
                    status=entry.status,
                    attendance_type="biometric",
                    marked_by=current_user["user_id"],
                    remarks=entry.remarks
                )
                att_dict = att.model_dump()
                att_dict["created_at"] = att_dict["created_at"].isoformat()
                await db.attendance.insert_one(att_dict)
                results["created"] += 1
        except Exception as e:
            results["errors"].append(f"{entry.employee_id}: {str(e)}")

    return results


# ==================== EXISTING ATTENDANCE ENDPOINTS ====================

@router.post("/attendance")
async def create_attendance(att_data: AttendanceCreate, current_user: dict = Depends(require_permission("attendance.mark"))):
    att = Attendance(**att_data.model_dump())

    if att_data.check_in and att_data.check_out:
        try:
            check_in = datetime.strptime(att_data.check_in, "%H:%M:%S")
            check_out = datetime.strptime(att_data.check_out, "%H:%M:%S")
            att.work_hours = (check_out - check_in).seconds / 3600
        except Exception:
            pass

    att_dict = att.model_dump()
    att_dict["created_at"] = att_dict["created_at"].isoformat()
    existing = await db.attendance.find_one(
        {"employee_id": att_data.employee_id, "date": att_data.date}, {"_id": 0})
    if existing:
        # One record per employee per date — update instead of duplicating
        update_fields = {k: v for k, v in att_dict.items()
                         if k not in ("attendance_id", "created_at") and v is not None}
        await db.attendance.update_one(
            {"attendance_id": existing["attendance_id"]}, {"$set": update_fields})
        rec = await db.attendance.find_one({"attendance_id": existing["attendance_id"]}, {"_id": 0})
        return rec
    await db.attendance.insert_one(att_dict)
    att_dict.pop("_id", None)
    return att_dict


@router.get("/attendance")
async def get_attendance(
    employee_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    include_descendants: bool = False,
    current_user: dict = Depends(require_permission("attendance.view"))
):
    query = {}
    user_role = current_user.get("role")
    if user_role == "employee":
        # Employees only ever see their OWN attendance
        emp_ids = set()
        if current_user.get("employee_id"):
            emp_ids.add(current_user["employee_id"])
        e = (current_user.get("email") or "").strip().lower()
        if e:
            import re as _re
            docs = await db.employees.find(
                {"email": {"$regex": f"^{_re.escape(e)}$", "$options": "i"}},
                {"_id": 0, "employee_id": 1}).to_list(20)
            emp_ids.update(d["employee_id"] for d in docs if d.get("employee_id"))
        if not emp_ids:
            return []
        query["employee_id"] = {"$in": list(emp_ids)}
    elif employee_id:
        query["employee_id"] = employee_id
    if entity_id:
        if include_descendants:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(entity_id)
            query["entity_id"] = {"$in": ids}
        else:
            query["entity_id"] = entity_id
    elif current_user.get("role") == "branch_admin" and current_user.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        ids = await get_descendant_entity_ids(current_user["entity_id"])
        query["entity_id"] = {"$in": ids}
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    if date:
        query["date"] = date
    if start_date and end_date:
        query["date"] = {"$gte": start_date, "$lte": end_date}

    attendance = await db.attendance.find(query, {"_id": 0}).sort("date", -1).to_list(10000)
    return attendance


@router.put("/attendance/{attendance_id}")
async def update_attendance(attendance_id: str, att_data: dict, current_user: dict = Depends(require_permission("attendance.edit"))):
    result = await db.attendance.update_one({"attendance_id": attendance_id}, {"$set": att_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    att = await db.attendance.find_one({"attendance_id": attendance_id}, {"_id": 0})
    return att


@router.post("/attendance/bulk")
async def create_bulk_attendance(attendance_list: List[AttendanceCreate], current_user: dict = Depends(require_permission("attendance.bulk_mark"))):
    records = []
    for att_data in attendance_list:
        att = Attendance(**att_data.model_dump())
        att_dict = att.model_dump()
        att_dict["created_at"] = att_dict["created_at"].isoformat()
        records.append(att_dict)

    if records:
        await db.attendance.insert_many(records)
    return {"message": f"Created {len(records)} attendance records"}


# ==================== ATTENDANCE ANALYTICS ====================

async def compute_employee_analytics(employee_id: str, month: str = None):
    """Compute attendance analytics for a single employee over a given month (YYYY-MM) or last 90 days."""
    if month:
        year, mo = int(month[:4]), int(month[5:7])
        import calendar
        days_in_month = calendar.monthrange(year, mo)[1]
        start_date = f"{month}-01"
        end_date = f"{month}-{days_in_month:02d}"
    else:
        end_date = now_ist().strftime("%Y-%m-%d")
        start_date = (now_ist() - timedelta(days=90)).strftime("%Y-%m-%d")

    records = await db.attendance.find(
        {"employee_id": employee_id, "date": {"$gte": start_date, "$lte": end_date}},
        {"_id": 0}
    ).to_list(500)

    total_records = len({r.get("date") for r in records})
    present = len({r.get("date") for r in records if r.get("status") == "present"})
    absent = len({r.get("date") for r in records if r.get("status") == "absent"})
    half_day = len({r.get("date") for r in records if r.get("status") == "half_day"})
    on_leave = len({r.get("date") for r in records if r.get("status") == "on_leave"})
    late_count = len({r.get("date") for r in records if r.get("late_mark")})
    geo_count = sum(1 for r in records if r.get("attendance_type") == "geo")
    biometric_count = sum(1 for r in records if r.get("attendance_type") == "biometric")

    work_hours_list = [r.get("work_hours", 0) for r in records if r.get("work_hours")]
    avg_work_hours = round(sum(work_hours_list) / len(work_hours_list), 2) if work_hours_list else 0

    on_time = present - late_count if present > late_count else 0
    punctuality_score = round((on_time / present * 100), 1) if present > 0 else 0
    attendance_pct = round((present / total_records * 100), 1) if total_records > 0 else 0

    # Build heatmap: day -> status
    heatmap = {}
    for r in records:
        heatmap[r["date"]] = {
            "status": r.get("status", "absent"),
            "late": r.get("late_mark", False),
            "type": r.get("attendance_type", "manual"),
            "work_hours": r.get("work_hours", 0),
            "check_in": r.get("check_in"),
            "check_out": r.get("check_out"),
        }

    return {
        "employee_id": employee_id,
        "period": {"start": start_date, "end": end_date},
        "total_days": total_records,
        "present": present,
        "absent": absent,
        "half_day": half_day,
        "on_leave": on_leave,
        "late_count": late_count,
        "on_time": on_time,
        "geo_checkins": geo_count,
        "biometric_checkins": biometric_count,
        "avg_work_hours": avg_work_hours,
        "punctuality_score": punctuality_score,
        "attendance_percentage": attendance_pct,
        "heatmap": heatmap
    }


@router.get("/attendance/analytics/employee/{employee_id}")
async def get_employee_analytics(employee_id: str, month: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get detailed attendance analytics for a single employee."""
    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")

    analytics = await compute_employee_analytics(employee_id, month)
    analytics["employee_name"] = full_name(employee)
    analytics["department"] = employee.get("department", "")
    analytics["designation"] = employee.get("designation", "")
    return analytics


@router.get("/attendance/analytics")
async def get_attendance_analytics(
    entity_id: Optional[str] = None,
    month: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get entity-wide attendance analytics with per-employee punctuality scores and department summaries."""
    if not entity_id and current_user.get("entity_id"):
        entity_id = current_user["entity_id"]

    query = {}
    if entity_id:
        query["entity_id"] = entity_id

    employees = await db.employees.find(query, {"_id": 0}).to_list(5000)
    if not employees:
        return {"employees": [], "department_summary": [], "top_performers": [], "chronic_absentees": []}

    # Compute analytics for each employee
    emp_analytics = []
    for emp in employees:
        a = await compute_employee_analytics(emp["employee_id"], month)
        a["employee_name"] = full_name(emp)
        a["department"] = emp.get("department", "")
        a["designation"] = emp.get("designation", "")
        emp_analytics.append(a)

    # Department summary
    dept_map = {}
    for a in emp_analytics:
        dept = a["department"]
        if dept not in dept_map:
            dept_map[dept] = {"department": dept, "employee_count": 0, "total_attendance_pct": 0, "total_punctuality": 0, "total_late": 0}
        dept_map[dept]["employee_count"] += 1
        dept_map[dept]["total_attendance_pct"] += a["attendance_percentage"]
        dept_map[dept]["total_punctuality"] += a["punctuality_score"]
        dept_map[dept]["total_late"] += a["late_count"]

    dept_summary = []
    for d in dept_map.values():
        c = d["employee_count"]
        dept_summary.append({
            "department": d["department"],
            "employee_count": c,
            "avg_attendance_pct": round(d["total_attendance_pct"] / c, 1) if c else 0,
            "avg_punctuality": round(d["total_punctuality"] / c, 1) if c else 0,
            "total_late_marks": d["total_late"]
        })

    # Top performers (highest punctuality + attendance)
    sorted_by_score = sorted(emp_analytics, key=lambda x: x["punctuality_score"] + x["attendance_percentage"], reverse=True)
    top_performers = [{"employee_id": a["employee_id"], "employee_name": a["employee_name"], "department": a["department"],
                       "punctuality_score": a["punctuality_score"], "attendance_percentage": a["attendance_percentage"]}
                      for a in sorted_by_score[:5]]

    # Chronic absentees (lowest attendance + most late)
    sorted_by_absent = sorted(emp_analytics, key=lambda x: x["attendance_percentage"])
    chronic_absentees = [{"employee_id": a["employee_id"], "employee_name": a["employee_name"], "department": a["department"],
                          "attendance_percentage": a["attendance_percentage"], "late_count": a["late_count"], "absent": a["absent"]}
                         for a in sorted_by_absent[:5] if a["total_days"] > 0]

    return {
        "employees": emp_analytics,
        "department_summary": dept_summary,
        "top_performers": top_performers,
        "chronic_absentees": chronic_absentees
    }


@router.get("/attendance/analytics/appraisal/{employee_id}")
async def get_attendance_for_appraisal(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Get attendance metrics formatted for appraisal integration."""
    analytics = await compute_employee_analytics(employee_id)
    return {
        "punctuality_score": analytics["punctuality_score"],
        "attendance_percentage": analytics["attendance_percentage"],
        "late_count": analytics["late_count"],
        "present_days": analytics["present"],
        "absent_days": analytics["absent"],
        "avg_work_hours": analytics["avg_work_hours"],
        "period": analytics["period"]
    }


# ==================== COMPREHENSIVE ATTENDANCE REPORT ====================

def _hm_to_minutes(hm: str) -> int:
    try:
        if not hm:
            return 0
        h, m = hm.split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return 0


@router.get("/attendance/comprehensive-report")
async def comprehensive_attendance_report(
    start_date: str,
    end_date: str,
    employee_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Detailed attendance report with check-in/out times, distance, late/early minutes
    over a custom date range. Access:
    - Employees: only their own records (employee_id is forced).
    - HOD/Principal/HR/Admin: scoped to entity sub-tree.
    - Super Admin: unrestricted.
    """
    role = current_user.get("role", "employee")
    is_priv = role in ("super_admin", "admin", "hr", "principal", "hod", "branch_admin")

    # Validate dates
    try:
        s = datetime.strptime(start_date, "%Y-%m-%d")
        e = datetime.strptime(end_date, "%Y-%m-%d")
        if s > e:
            raise HTTPException(status_code=400, detail="start_date must be before end_date")
        if (e - s).days > 366:
            raise HTTPException(status_code=400, detail="Date range cannot exceed 366 days")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    # Build query with scoping
    query: dict = {"date": {"$gte": start_date, "$lte": end_date}}

    if not is_priv:
        # Employee can only see their own report
        from helpers.lookup import find_employee_by_email
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp:
            raise HTTPException(status_code=404, detail="Employee profile not linked")
        query["employee_id"] = emp["employee_id"]
    else:
        # Admin scoping: scope to current_user's entity if not super_admin
        if employee_id:
            query["employee_id"] = employee_id
        if entity_id:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(entity_id)
            query["entity_id"] = {"$in": ids}
        elif role != "super_admin" and current_user.get("entity_id"):
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(current_user["entity_id"])
            query["entity_id"] = {"$in": ids}

    records = await db.attendance.find(query, {"_id": 0}).sort("date", -1).to_list(20000)

    # Enrich + compute late/early minutes per record using each entity's geofence config
    geofence_cache: dict = {}
    employee_cache: dict = {}

    async def get_geofence(eid):
        if eid in geofence_cache:
            return geofence_cache[eid]
        gf = await db.geofence_configs.find_one({"entity_id": eid}, {"_id": 0}) or {}
        geofence_cache[eid] = gf
        return gf

    async def get_employee(emp_id):
        if emp_id in employee_cache:
            return employee_cache[emp_id]
        ep = await db.employees.find_one(
            {"employee_id": emp_id},
            {"_id": 0, "first_name": 1, "middle_name": 1, "last_name": 1, "department": 1,
             "designation": 1, "entity_id": 1, "email": 1, "employee_id": 1}
        ) or {}
        employee_cache[emp_id] = ep
        return ep

    enriched = []
    for r in records:
        emp = await get_employee(r.get("employee_id"))
        if department and emp.get("department") != department:
            continue
        gf = await get_geofence(r.get("entity_id"))

        late_after = gf.get("late_mark_after", "09:15") if gf else "09:15"
        checkin_start = gf.get("checkin_start", "07:00") if gf else "07:00"
        checkout_start = gf.get("checkout_start", "16:00") if gf else "16:00"
        checkout_end = gf.get("checkout_end", "20:00") if gf else "20:00"
        morning_half = gf.get("morning_half_day_after", "11:00") if gf else "11:00"
        evening_half = gf.get("evening_half_day_before", "13:00") if gf else "13:00"

        # Per-employee overrides (some staff have relaxed cutoffs, e.g. 10:30)
        if emp.get("late_check_in_after"):
            late_after = emp["late_check_in_after"]
        if emp.get("morning_half_day_after"):
            morning_half = emp["morning_half_day_after"]

        ci_hm = (r.get("check_in") or "")[:5]
        co_hm = (r.get("check_out") or "")[:5]

        minutes_late = 0
        minutes_early_in = 0
        minutes_early_out = 0
        minutes_late_out = 0

        if ci_hm:
            ci_min = _hm_to_minutes(ci_hm)
            if ci_hm > morning_half:
                minutes_late = ci_min - _hm_to_minutes(morning_half)
            elif ci_hm > late_after:
                minutes_late = ci_min - _hm_to_minutes(late_after)
            elif ci_hm < checkin_start:
                minutes_early_in = _hm_to_minutes(checkin_start) - ci_min

        if co_hm:
            co_min = _hm_to_minutes(co_hm)
            if co_hm < evening_half:
                minutes_early_out = _hm_to_minutes(evening_half) - co_min
            elif co_hm < checkout_start:
                minutes_early_out = _hm_to_minutes(checkout_start) - co_min
            elif co_hm > checkout_end:
                minutes_late_out = co_min - _hm_to_minutes(checkout_end)

        enriched.append({
            "attendance_id": r.get("attendance_id"),
            "employee_id": r.get("employee_id"),
            "employee_name": full_name(emp) or r.get("employee_id"),
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "entity_id": r.get("entity_id"),
            "date": r.get("date"),
            "check_in": r.get("check_in"),
            "check_out": r.get("check_out"),
            "work_hours": r.get("work_hours", 0),
            "status": r.get("status"),
            "attendance_type": r.get("attendance_type"),
            "late_mark": bool(r.get("late_mark")),
            "half_day": r.get("half_day"),
            "distance_from_campus": r.get("distance_from_campus"),
            "inside_geofence": r.get("inside_geofence"),
            "face_verified": r.get("face_verified", False),
            "minutes_late": minutes_late,
            "minutes_early_in": minutes_early_in,
            "minutes_early_out": minutes_early_out,
            "minutes_late_out": minutes_late_out,
            "requires_approval": r.get("requires_approval", False),
            "remarks": r.get("remarks"),
        })

    # Summary aggregates
    total = len(enriched)
    present = sum(1 for r in enriched if r["status"] == "present")
    absent = sum(1 for r in enriched if r["status"] == "absent")
    on_leave = sum(1 for r in enriched if r["status"] == "on_leave")
    half_day_count = sum(1 for r in enriched if r.get("half_day"))
    late_count = sum(1 for r in enriched if r["late_mark"])
    total_late_minutes = sum(r["minutes_late"] for r in enriched)
    total_early_out_minutes = sum(r["minutes_early_out"] for r in enriched)
    total_work_hours = round(sum(r.get("work_hours") or 0 for r in enriched), 2)
    avg_distance = round(
        sum(r["distance_from_campus"] or 0 for r in enriched if r.get("distance_from_campus")) /
        max(1, sum(1 for r in enriched if r.get("distance_from_campus"))),
        1,
    )

    return {
        "period": {"start": start_date, "end": end_date},
        "filters": {"employee_id": employee_id, "entity_id": entity_id, "department": department},
        "summary": {
            "total_records": total,
            "present": present,
            "absent": absent,
            "on_leave": on_leave,
            "half_day": half_day_count,
            "late": late_count,
            "total_late_minutes": total_late_minutes,
            "total_early_out_minutes": total_early_out_minutes,
            "total_work_hours": total_work_hours,
            "avg_distance_from_campus_m": avg_distance,
        },
        "records": enriched,
    }


@router.delete("/attendance/{attendance_id}")
async def delete_attendance_record(attendance_id: str, current_user: dict = Depends(get_current_user)):
    """Delete an attendance record (HR/Admin only)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can delete attendance records")
    result = await db.attendance.delete_one({"attendance_id": attendance_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    await log_audit(current_user, "delete", "attendance", attendance_id, f"Deleted attendance record {attendance_id}")
    return {"message": "Attendance record deleted"}


# ==================== PENDING ATTENDANCE APPROVALS (early-out / late-in / half-day) ====================

ATT_APPROVAL_ROLES = ("super_admin", "admin", "hr", "branch_admin", "institute_admin")


def _flag_reasons(rec: dict) -> list:
    flags = []
    if rec.get("late_mark"):
        flags.append("Late in")
    hd = rec.get("half_day")
    if hd == "morning_half":
        flags.append("Late arrival (morning half-day)")
    elif hd == "evening_half":
        flags.append("Early out (evening half-day)")
    if rec.get("requires_approval"):
        flags.append("Check-in/out outside allowed window")
    return flags or ["Outside timing window"]


@router.get("/attendance/pending-approvals")
async def get_pending_attendance_approvals(entity_id: Optional[str] = None,
                                           current_user: dict = Depends(get_current_user)):
    """List attendance records awaiting HR decision (early out / late in / outside window)."""
    if current_user.get("role") not in ATT_APPROVAL_ROLES:
        raise HTTPException(status_code=403, detail="Only HR/Admin can view attendance approvals")
    q = {"status": "pending_approval"}
    ent = entity_id or (current_user.get("entity_id") if current_user.get("role") != "super_admin" else None)
    if ent:
        q["entity_id"] = {"$in": await get_descendant_entity_ids(ent)}
    records = await db.attendance.find(q, {"_id": 0}).sort("date", -1).to_list(500)
    emp_ids = list({r.get("employee_id") for r in records if r.get("employee_id")})
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}},
                                   {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1, "department": 1}).to_list(len(emp_ids) + 5)
    emap = {e["employee_id"]: e for e in emps}
    for r in records:
        e = emap.get(r.get("employee_id"), {})
        r["employee_name"] = full_name(e) or r.get("employee_id")
        r["department"] = e.get("department", "")
        r["flags"] = _flag_reasons(r)
    return records


async def _apply_attendance_decision(attendance_id: str, body: dict, current_user: dict) -> dict:
    """One flagged attendance record decided. Shared by the single and bulk routes."""
    rec = await db.attendance.find_one({"attendance_id": attendance_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    if rec.get("status") != "pending_approval":
        raise HTTPException(status_code=400, detail="This record is not pending approval")

    decision = (body.get("decision") or "").lower()
    reason = (body.get("reason") or "").strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    hr_decision = {"decision": decision, "reason": reason,
                   "decided_by": current_user.get("user_id"),
                   "decided_by_name": current_user.get("name"),
                   "decided_at": now_iso}

    if decision == "approve":
        mark_as = (body.get("mark_as") or "present").lower()
        update = {"requires_approval": False, "status": "present",
                  "hr_decision": {**hr_decision, "mark_as": mark_as}}
        if mark_as == "half_day":
            update["half_day"] = rec.get("half_day") or "hr_half_day"
        else:
            update["half_day"] = None
        await db.attendance.update_one({"attendance_id": attendance_id}, {"$set": update})
        await log_audit(current_user, "approve", "attendance", attendance_id,
                        f"Approved pending attendance ({rec.get('employee_id')} {rec.get('date')}) as {mark_as}. Reason: {reason or 'N/A'}")
        return {"message": f"Approved as {'HALF DAY' if mark_as == 'half_day' else 'full present'}"
                           + (f" — {reason}" if reason else "")}

    if decision != "reject":
        raise HTTPException(status_code=400, detail="decision must be approve or reject")

    deduction = (body.get("deduction") or "lop").lower()
    if deduction == "lop":
        await db.attendance.update_one(
            {"attendance_id": attendance_id},
            {"$set": {"status": "absent", "requires_approval": False, "half_day": None,
                      "hr_decision": {**hr_decision, "deduction": "lop"}}})
        await log_audit(current_user, "reject", "attendance", attendance_id,
                        f"Rejected pending attendance ({rec.get('employee_id')} {rec.get('date')}) — LOP. Reason: {reason or 'N/A'}")
        return {"message": "Rejected — day marked absent (LOP in payroll)"}

    if deduction not in ("half_day_leave", "full_day_leave"):
        raise HTTPException(status_code=400, detail="deduction must be lop, half_day_leave or full_day_leave")
    leave_type = body.get("leave_type") or "Casual Leave"
    days = 0.5 if deduction == "half_day_leave" else 1.0

    emp = await db.employees.find_one({"employee_id": rec["employee_id"]},
                                      {"_id": 0, "first_name": 1, "middle_name": 1, "last_name": 1})
    emp_name = full_name(emp) if emp else rec["employee_id"]

    # Create the approved leave so payroll counts the day / half-day as PAID leave
    leave_doc = {
        "leave_id": f"leave_{uuid.uuid4().hex[:10]}",
        "employee_id": rec["employee_id"],
        "employee_name": emp_name,
        "entity_id": rec.get("entity_id"),
        "leave_type": leave_type,
        "start_date": rec["date"], "end_date": rec["date"],
        "days": days, "half_day": days == 0.5, "half_day_session": None,
        "reason": f"Attendance regularization ({'; '.join(_flag_reasons(rec))}) — decided by {current_user.get('name')}",
        "status": "approved", "current_approval_level": "L3",
        "paid_days": days, "unpaid_days": 0,
        "approved_by": current_user.get("user_id"),
        "applied_by_role": current_user.get("role"),
        "approval_history": [{"level": "HR", "action": "approve", "user_id": current_user.get("user_id"),
                              "user_name": current_user.get("name"), "role": current_user.get("role"),
                              "comment": reason or "Attendance regularization", "timestamp": now_iso}],
        "created_at": now_iso, "updated_at": now_iso,
    }
    await db.leave_requests.insert_one(leave_doc)
    await db.leave_balances.update_one(
        {"employee_id": rec["employee_id"], "leave_type": leave_type},
        {"$inc": {"used": days, "balance": -days},
         "$setOnInsert": {"employee_id": rec["employee_id"], "leave_type": leave_type, "total": 0}},
        upsert=True,
    )

    att_update = {"requires_approval": False,
                  "hr_decision": {**hr_decision, "deduction": deduction, "leave_type": leave_type,
                                  "leave_id": leave_doc["leave_id"]}}
    if deduction == "half_day_leave":
        att_update["status"] = "present"
        att_update["half_day"] = rec.get("half_day") or "hr_half_day"
    else:
        att_update["status"] = "absent"
        att_update["half_day"] = None
    await db.attendance.update_one({"attendance_id": attendance_id}, {"$set": att_update})

    await log_audit(current_user, "reject", "attendance", attendance_id,
                    f"Rejected pending attendance ({rec.get('employee_id')} {rec.get('date')}) — deducted {days} day(s) {leave_type}. Reason: {reason or 'N/A'}")
    return {"message": f"Decision saved — {days} day(s) deducted from {leave_type} balance"}


@router.post("/attendance/{attendance_id}/decision")
async def decide_pending_attendance(attendance_id: str, request: Request,
                                    current_user: dict = Depends(get_current_user)):
    """HR decision on one flagged attendance record.
    Approve: {"decision":"approve","mark_as":"present"|"half_day","reason":"..."}
    Reject:  {"decision":"reject","deduction":"lop"|"half_day_leave"|"full_day_leave","leave_type":"..."}
    """
    if current_user.get("role") not in ATT_APPROVAL_ROLES:
        raise HTTPException(status_code=403, detail="Only HR/Admin can decide attendance approvals")
    return await _apply_attendance_decision(attendance_id, await request.json(), current_user)


@router.post("/attendance/bulk-decision")
async def bulk_decide_pending_attendance(request: Request, current_user: dict = Depends(get_current_user)):
    """Decide many flagged records in one go — same decision applied to each."""
    if current_user.get("role") not in ATT_APPROVAL_ROLES:
        raise HTTPException(status_code=403, detail="Only HR/Admin can decide attendance approvals")
    body = await request.json()
    ids = [str(i) for i in (body.get("attendance_ids") or []) if i]
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one flagged record")
    if len(ids) > 300:
        raise HTTPException(status_code=400, detail="Please process at most 300 records at a time")
    if (body.get("decision") or "").lower() not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="decision must be approve or reject")
    if (body.get("decision") or "").lower() == "reject" and not (body.get("reason") or "").strip():
        raise HTTPException(status_code=400, detail="Please give a reason when disapproving")

    done, failed = [], []
    for aid in ids:
        try:
            await _apply_attendance_decision(aid, body, current_user)
            done.append(aid)
        except HTTPException as e:
            failed.append({"attendance_id": aid, "error": e.detail})
        except Exception as e:
            logger.error(f"bulk attendance decision failed for {aid}: {e}")
            failed.append({"attendance_id": aid, "error": "Unexpected error"})
    verb = "approved" if (body.get("decision") or "").lower() == "approve" else "disapproved"
    return {"processed": len(done), "failed": failed,
            "message": f"{len(done)} record(s) {verb}" + (f", {len(failed)} could not be processed" if failed else "")}


@router.get("/attendance/monthly-report")
async def monthly_attendance_report(
    month: str,
    employee_id: Optional[str] = None,
    format: str = "json",
    current_user: dict = Depends(get_current_user),
):
    """Cumulative day-by-day attendance report for one employee for a month.
    Each date shows in/out time, hours and a reason when a punch is missed
    (On Leave, Late Come, Early Out, Missed Punch-Out, Holiday, Week Off, Absent)."""
    import calendar as _cal
    role = current_user.get("role", "employee")
    is_priv = role in ("super_admin", "admin", "hr", "principal", "hod", "branch_admin", "dean")

    try:
        year, mon = int(month[:4]), int(month[5:7])
        last_day = _cal.monthrange(year, mon)[1]
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail="month must be YYYY-MM")

    if not is_priv or not employee_id:
        from helpers.lookup import find_employee_by_email
        me = await find_employee_by_email(current_user.get("email"))
        if not me:
            raise HTTPException(status_code=404, detail="Employee profile not linked")
        employee_id = me["employee_id"]

    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    m_start, m_end = f"{month}-01", f"{month}-{last_day:02d}"
    att_docs = await db.attendance.find(
        {"employee_id": employee_id, "date": {"$gte": m_start, "$lte": m_end}}, {"_id": 0}).to_list(100)
    att = {}
    for r in att_docs:
        att[r["date"]] = r
    leaves = await db.leave_requests.find(
        {"employee_id": employee_id, "status": "approved",
         "start_date": {"$lte": m_end}, "end_date": {"$gte": m_start}}, {"_id": 0}).to_list(100)
    # Per-day paid-leave vs LWP split (same engine the Monthly Approval + payroll use), so a
    # partial approval's "without pay" portion shows here in the daily attendance log too.
    from routes.monthly_approval import _leave_map
    lmap = await _leave_map(employee_id, m_start, m_end)
    # Single source of truth: HR's Monthly Approval holiday calendar + weekly-off policy
    cal = await month_calendar(emp.get("entity_id"), month)
    holiday_dates, week_off_dates, holiday_labels = cal["holiday_dates"], cal["week_off_dates"], cal["labels"]

    gf = await db.geofence_configs.find_one({"entity_id": emp.get("entity_id")}, {"_id": 0}) or {}
    late_after = emp.get("late_check_in_after") or gf.get("late_mark_after", "09:15")
    checkout_start = gf.get("checkout_start", "16:00")
    today_str = now_ist().strftime("%Y-%m-%d")

    def leave_for(d):
        for lv in leaves:
            if lv.get("start_date", "") <= d <= lv.get("end_date", ""):
                return lv
        return None

    rows, summary = [], {"present": 0, "late": 0, "early_out": 0, "missed_out": 0,
                         "on_leave": 0, "absent": 0, "week_off": 0, "holiday": 0, "half_day": 0, "lwp": 0}
    def _lwp_note(d):
        """Returns (paid, lwp) fractions for the day from the shared leave map."""
        cell = lmap.get(d) or {}
        return float(cell.get("paid") or 0), float(cell.get("lwp") or 0)
    for day in range(1, last_day + 1):
        d = f"{month}-{day:02d}"
        weekday = _cal.day_name[_cal.weekday(year, mon, day)]
        row = {"date": d, "day": weekday, "check_in": None, "check_out": None,
               "work_hours": None, "status": "", "reason": ""}
        if d > today_str:
            row["status"] = "Upcoming"
            rows.append(row)
            continue
        rec = att.get(d)
        if rec:
            row["check_in"] = (rec.get("check_in") or "")[:5] or None
            row["check_out"] = (rec.get("check_out") or "")[:5] or None
            row["work_hours"] = rec.get("work_hours")
            reasons = []
            st = (rec.get("status") or "present").replace("_", " ").title()
            if "half" in st.lower():
                summary["half_day"] += 1
            else:
                summary["present"] += 1
            if row["check_in"] and row["check_in"] > late_after:
                mins = _hm_to_minutes(row["check_in"]) - _hm_to_minutes(late_after)
                reasons.append(f"Late Come ({mins} min late)")
                summary["late"] += 1
            if not row["check_in"]:
                reasons.append("In-time missed")
            if not row["check_out"]:
                reasons.append("Punch-Out missed")
                summary["missed_out"] += 1
            elif row["check_out"] < checkout_start:
                mins = _hm_to_minutes(checkout_start) - _hm_to_minutes(row["check_out"])
                reasons.append(f"Early Out ({mins} min early)")
                summary["early_out"] += 1
            row["status"] = st
            lv_same_day = leave_for(d)
            if lv_same_day:
                paid_frac, lwp_frac = _lwp_note(d)
                half = float(lv_same_day.get("days") or 1) == 0.5 or lv_same_day.get("half_day")
                note = f"{lv_same_day.get('leave_type', 'Leave')}{' (Half Day)' if half else ''} approved this day"
                if lwp_frac > 0:
                    note += f" — {paid_frac:g} paid leave + {lwp_frac:g} LWP (without pay)"
                    summary["lwp"] += lwp_frac
                    row["status"] = "Present + Leave/LWP" if paid_frac > 0 else "Present + LWP"
                elif half:
                    note += " — counts 0.5 worked + 0.5 leave"
                    row["status"] = "Present + Half Day Leave"
                else:
                    note += " — counts as leave"
                reasons.append(note)
            row["reason"] = "; ".join(reasons)
        else:
            lv = leave_for(d)
            if lv:
                paid_frac, lwp_frac = _lwp_note(d)
                extra = " (Half Day)" if float(lv.get("days") or 1) == 0.5 else ""
                if lwp_frac > 0 and paid_frac > 0:
                    row["status"] = "On Leave + LWP"
                    row["reason"] = f"{lv.get('leave_type', 'Leave')}{extra} — {paid_frac:g} paid leave + {lwp_frac:g} LWP (without pay)"
                    summary["on_leave"] += paid_frac
                    summary["lwp"] += lwp_frac
                elif lwp_frac > 0:
                    row["status"] = "Leave Without Pay"
                    row["reason"] = f"{lv.get('leave_type', 'Leave')}{extra} — {lwp_frac:g} day(s) LWP (without pay)"
                    summary["lwp"] += lwp_frac
                else:
                    row["status"] = "On Leave"
                    row["reason"] = f"{lv.get('leave_type', 'Leave')}{extra} — approved"
                    summary["on_leave"] += 1
            elif d in holiday_dates:
                row["status"] = "Holiday"
                row["reason"] = holiday_labels.get(d, "Holiday")
                summary["holiday"] += 1
            elif d in week_off_dates:
                row["status"] = "Week Off"
                summary["week_off"] += 1
            else:
                row["status"] = "Absent"
                row["reason"] = "No check-in & not on approved leave"
                summary["absent"] += 1
        rows.append(row)

    emp_name = full_name(emp)
    if format == "excel":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        import io
        wb = Workbook()
        ws = wb.active
        ws.title = f"Attendance {month}"
        ws.append([f"Monthly Attendance Report — {emp_name} ({employee_id}) — {month}"])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)
        ws["A1"].font = Font(bold=True, size=12)
        headers = ["Date", "Day", "In Time", "Out Time", "Hours", "Status", "Reason / Remarks"]
        ws.append(headers)
        for c in ws[2]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="FDE68A")
        for r in rows:
            ws.append([r["date"], r["day"], r["check_in"] or "—", r["check_out"] or "—",
                       r["work_hours"] if r["work_hours"] is not None else "—", r["status"], r["reason"]])
        ws.append([])
        ws.append(["Summary", f"Present: {summary['present']}", f"Half Day: {summary['half_day']}",
                   f"Late: {summary['late']}", f"Early Out: {summary['early_out']}",
                   f"On Leave: {summary['on_leave']}", f"Absent: {summary['absent']}"])
        for col, w in zip("ABCDEFG", [12, 11, 9, 9, 8, 14, 44]):
            ws.column_dimensions[col].width = w
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        from fastapi.responses import StreamingResponse
        return StreamingResponse(
            buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=attendance_{employee_id}_{month}.xlsx"})

    return {"employee_id": employee_id, "employee_name": emp_name,
            "department": emp.get("department"), "month": month,
            "rows": rows, "summary": summary}




_LT_ABBR = {
    "casual leave": "CL", "medical leave": "ML", "sick leave": "SL",
    "on-duty": "DL", "on duty": "DL", "duty leave": "DL", "on duty leave": "DL",
    "compensatory off": "CO", "comp off": "CO", "compensatory leave": "CO",
    "compensatory off leave": "CO", "earned leave": "EL", "privilege leave": "PL",
    "privileged leave": "PL", "religious leave": "RL", "bereavement leave": "BL",
    "maternity leave": "MTL", "paternity leave": "PTL", "half day": "HD",
    "special leave": "SPL", "study leave": "STL", "vacation leave": "VL",
}


def _leave_abbr(name: str) -> str:
    """Short code for a leave type, e.g. 'Casual Leave' -> 'CL', 'On-Duty' -> 'DL'."""
    import re as _re
    key = _re.sub(r"\s+", " ", (name or "").strip().lower())
    if key in _LT_ABBR:
        return _LT_ABBR[key]
    words = [w for w in _re.split(r"[\s\-/]+", key) if w]
    if not words:
        return "L"
    if len(words) == 1:
        return words[0][:2].upper()
    return "".join(w[0] for w in words).upper()


@router.get("/attendance/status-report")
async def monthly_status_report(
    month: str,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    category: Optional[str] = None,   # Teaching / Non-Teaching
    format: str = "json",
    current_user: dict = Depends(get_current_user),
):
    """Monthly Status Report (Basic Work Duration) — department-wise matrix:
    for every employee four rows (Status / InTime / OutTime / Total) across the
    days of the month. Mirrors the biometric machine's printed report."""
    import calendar as _cal
    role = (current_user.get("role") or "").lower()
    if role not in ("super_admin", "admin", "hr", "principal", "dean", "director", "branch_admin", "hod"):
        raise HTTPException(status_code=403, detail="Not authorised to view the status report")
    try:
        year, mon = int(month[:4]), int(month[5:7])
        last_day = _cal.monthrange(year, mon)[1]
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail="month must be YYYY-MM")

    ent_ids = None
    scope_entity = entity_id or current_user.get("entity_id")
    if scope_entity and role != "super_admin":
        ent_ids = await get_descendant_entity_ids(scope_entity)
    elif scope_entity:
        ent_ids = await get_descendant_entity_ids(scope_entity)

    q = {"is_active": {"$ne": False}}
    if ent_ids:
        q["entity_id"] = {"$in": ent_ids}
    if department and department != "all":
        q["department"] = department
    if category and category != "all":
        q["category"] = category
    if role == "hod":
        depts = await _hod_departments(current_user)
        if not depts:
            return {"departments": [], "message": "No department mapped to your login"}
        q["department"] = {"$in": depts} if not department or department == "all" else department

    emps = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
            "department": 1, "designation": 1, "display_order": 1, "emp_code": 1,
            "biometric_code": 1, "entity_id": 1}).to_list(5000)
    if not emps:
        return {"month": month, "departments": []}
    emps.sort(key=lambda e: (e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
                             full_name(e).lower()))
    emp_ids = [e["employee_id"] for e in emps]

    m_start, m_end = f"{month}-01", f"{month}-{last_day:02d}"
    att_rows = await db.attendance.find(
        {"employee_id": {"$in": emp_ids}, "date": {"$gte": m_start, "$lte": m_end}},
        {"_id": 0, "employee_id": 1, "date": 1, "check_in": 1, "check_out": 1,
         "status": 1, "half_day": 1, "work_hours": 1}).to_list(200000)
    att = {}
    for r in att_rows:
        att[(r["employee_id"], r["date"])] = r
    leaves = await db.leave_requests.find(
        {"employee_id": {"$in": emp_ids}, "status": "approved",
         "start_date": {"$lte": m_end}, "end_date": {"$gte": m_start}},
        {"_id": 0, "employee_id": 1, "start_date": 1, "end_date": 1, "days": 1,
         "total_days": 1, "lwp": 1, "paid_days": 1, "leave_type": 1}).to_list(20000)
    leave_by_emp = {}
    for lv in leaves:
        leave_by_emp.setdefault(lv["employee_id"], []).append(lv)
    holiday_cals = {}
    for _eid in {e.get("entity_id") for e in emps}:
        holiday_cals[_eid] = await month_calendar(_eid, month)

    def hm(hours) -> str:
        try:
            h = float(hours or 0)
        except (TypeError, ValueError):
            h = 0.0
        return f"{int(h)}:{int(round((h - int(h)) * 60)):02d}"

    day_labels = []
    for d in range(1, last_day + 1):
        wd = _cal.day_name[_cal.weekday(year, mon, d)]
        day_labels.append({"day": d, "label": f"{d} {wd[:2] if wd != 'Thursday' else 'Th'}", "weekday": wd})

    groups = {}
    for e in emps:
        rows = {"status": [], "in": [], "out": [], "total": []}
        summary = {"present": 0.0, "lwp": 0.0, "week_off": 0, "holiday": 0,
                   "leave_types": {}, "hours": 0.0}
        emp_leaves = leave_by_emp.get(e["employee_id"], [])
        ecal = holiday_cals.get(e.get("entity_id")) or {"holiday_dates": set(), "week_off_dates": set()}

        def _frac_tag(lbl, fr):
            if fr >= 1.0:
                return lbl
            if abs(fr - 0.5) < 0.01:
                return "½" + lbl
            return f"{fr:g}{lbl}"

        for d in range(1, last_day + 1):
            ds = f"{month}-{d:02d}"
            rec = att.get((e["employee_id"], ds))
            day_lv = [x for x in emp_leaves if x.get("start_date", "") <= ds <= x.get("end_date", "")]
            is_hol = ds in ecal["holiday_dates"]
            is_wo = ds in ecal["week_off_dates"]
            # Worked portion from the attendance record. A punch-in with no punch-out
            # counts as half-day present (HR reviews the remaining half later). A manual
            # 'absent' mark means no worked portion, so it is not shown as present.
            present_frac = 0.0
            if rec:
                st = (rec.get("status") or "present").lower()
                ci, co = rec.get("check_in"), rec.get("check_out")
                if "absent" not in st:
                    if "half" in st or rec.get("half_day"):
                        present_frac = 0.5
                    elif ci and co:
                        present_frac = 1.0
                    elif ci or co:
                        present_frac = 0.5
                    elif float(rec.get("work_hours") or 0) > 0:
                        present_frac = 1.0
            # Leave / LWP portions, split by leave type. A partial approval (HR paid only
            # some days) divides the day into its paid (leave) and without-pay (LWP) shares.
            leave_parts = {}
            lwp_frac = 0.0
            for lv in day_lv:
                single = lv.get("start_date") == lv.get("end_date")
                portion = 0.5 if (single and float(lv.get("days") or 1) == 0.5) else 1.0
                if lv.get("lwp"):
                    lwp_frac += portion
                    continue
                total = float(lv.get("total_days") or lv.get("days") or 0) or portion
                paid = lv.get("paid_days")
                ratio = 1.0 if paid is None else max(0.0, min(1.0, (float(paid) / total) if total else 1.0))
                abbr = _leave_abbr(lv.get("leave_type"))
                leave_parts[abbr] = leave_parts.get(abbr, 0.0) + portion * ratio
                lwp_frac += portion * (1.0 - ratio)
            # Fit the worked portion into the room left by approved leave: an approved
            # half-day leave always claims its half, so a full punch on such a day is
            # capped to the other half (½P½leave) instead of hiding the leave.
            leave_frac = sum(leave_parts.values())
            tot_lv = leave_frac + lwp_frac
            if tot_lv > 1.0 and tot_lv > 0:
                scale = 1.0 / tot_lv
                for _k in list(leave_parts):
                    leave_parts[_k] = round(leave_parts[_k] * scale, 2)
                lwp_frac = round(lwp_frac * scale, 2)
                leave_frac = sum(leave_parts.values())
                tot_lv = leave_frac + lwp_frac
            present_frac = min(present_frac, max(0.0, 1.0 - tot_lv))
            covered = present_frac + leave_frac + lwp_frac
            # A staff member who works on a weekly-off / holiday is counted present for
            # that day (the off / holiday is not tallied). An empty off / holiday stays a
            # paid weekly-off / holiday.
            if covered <= 0 and (is_hol or is_wo):
                summary["holiday" if is_hol else "week_off"] += 1
                rows["status"].append("HO" if is_hol else "WO")
                rows["in"].append((rec.get("check_in") or "")[:5] if rec else "")
                rows["out"].append((rec.get("check_out") or "")[:5] if rec else "")
                rows["total"].append(hm(rec.get("work_hours")) if rec else "00:00")
                if rec:
                    summary["hours"] += float(rec.get("work_hours") or 0)
                continue
            summary["present"] += present_frac
            for abbr, fr in leave_parts.items():
                summary["leave_types"][abbr] = summary["leave_types"].get(abbr, 0.0) + fr
            summary["lwp"] += lwp_frac
            if present_frac > 0 and rec:
                summary["hours"] += float(rec.get("work_hours") or 0)
            # Build the day cell. The uncovered remainder (if any) is left for HR to
            # decide; a fully-empty working day shows '–' (pending) and is NOT counted as
            # LWP, so it does not reduce payable days until HR acts.
            comps = [("P", present_frac)]
            comps += [(abbr, fr) for abbr, fr in leave_parts.items()]
            comps += [("LWP", lwp_frac)]
            comps = [(l, f) for l, f in comps if f > 0]
            if not comps:
                comps = [("–", 1.0)]
            code = _frac_tag(*comps[0]) if len(comps) == 1 else "".join(_frac_tag(l, f) for l, f in comps)
            rows["status"].append(code)
            rows["in"].append((rec.get("check_in") or "")[:5] if rec and present_frac > 0 else "")
            rows["out"].append((rec.get("check_out") or "")[:5] if rec and present_frac > 0 else "")
            rows["total"].append(hm(rec.get("work_hours")) if rec and present_frac > 0 else "00:00")
        summary["total_hours"] = hm(summary.pop("hours"))
        summary["present"] = round(summary["present"], 1)
        summary["lwp"] = round(summary["lwp"], 1)
        summary["leave_types"] = {k: round(v, 1) for k, v in summary["leave_types"].items() if v > 0}
        summary["leave"] = round(sum(summary["leave_types"].values()), 1)
        # Total days = calendar days of the month; Payable days = Total − LWP.
        summary["total_days"] = last_day
        summary["payable_days"] = round(last_day - summary["lwp"], 1)
        dept = e.get("department") or "Unassigned"
        groups.setdefault(dept, []).append({
            "employee_id": e["employee_id"],
            "emp_code": e.get("emp_code") or e.get("biometric_code") or e["employee_id"],
            "name": full_name(e), "designation": e.get("designation") or "",
            "rows": rows, "summary": summary,
        })

    entity = await db.entities.find_one({"entity_id": scope_entity}, {"_id": 0, "name": 1, "code": 1}) or {}
    payload = {
        "company": entity.get("code") or entity.get("name") or "SGI",
        "company_name": entity.get("name") or "Sanjay Ghodawat Institute",
        "month": month, "from": m_start, "to": m_end,
        "printed_on": now_ist().strftime("%b %d %Y %H:%M"),
        "days": day_labels,
        "legend": {"P": "Present", "WO": "Weekly Off", "HO": "Holiday",
                   "CL": "Casual", "ML": "Medical", "DL": "Duty", "CO": "Comp-Off",
                   "LWP": "Leave Without Pay", "–": "Pending (HR decides)",
                   "PAY": "Payable (Total − LWP)", "Dur": "Total Duration"},
        "departments": [{"name": k, "employees": v} for k, v in sorted(groups.items())],
    }
    if format == "excel":
        return _status_report_excel(payload)
    return payload


def _status_report_excel(p: dict):
    """Excel twin of the printed Monthly Status Report."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
    from openpyxl.utils import get_column_letter
    from fastapi.responses import StreamingResponse

    wb = Workbook()
    ws = wb.active
    ws.title = "Status Report"
    thin = Side(border_style="thin", color="000000")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    ndays = len(p["days"])
    total_cols = 2 + ndays

    ws.append(["Monthly Status Report (Basic Work Duration)"])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    ws["A1"].font = Font(bold=True, size=13)
    ws["A1"].alignment = center
    ws.append([f"{p['from']}  To  {p['to']}"])
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    ws["A2"].alignment = center
    ws.append([f"Company: {p['company']}", "", f"Printed On : {p['printed_on']}"])
    ws.append([])

    hdr = ["Days", ""] + [d["label"] for d in p["days"]]
    ws.append(hdr)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True, size=9)
        c.alignment = center
        c.fill = PatternFill("solid", fgColor="EFEFEF")
        c.border = box

    for dept in p["departments"]:
        ws.append([f"Department: {dept['name']}"])
        ws[f"A{ws.max_row}"].font = Font(bold=True)
        for emp in dept["employees"]:
            ws.append([f"Emp. Code: {emp['emp_code']}", f"Emp. Name: {emp['name']}"])
            ws[f"A{ws.max_row}"].font = Font(bold=True, size=9)
            ws[f"B{ws.max_row}"].font = Font(bold=True, size=9)
            for label, key in (("Status", "status"), ("InTime", "in"), ("OutTime", "out"), ("Total", "total")):
                ws.append([label, ""] + emp["rows"][key])
                for c in ws[ws.max_row]:
                    c.font = Font(size=8)
                    c.alignment = center
                    c.border = box
                ws[f"A{ws.max_row}"].font = Font(size=8, bold=True)
            s = emp["summary"]
            cells = [f"P: {s['present']}"]
            cells += [f"L({k}): {v}" for k, v in (s.get("leave_types") or {}).items()]
            cells += [f"LWP: {s.get('lwp', 0)}", f"WO: {s['week_off']}", f"H: {s['holiday']}",
                      f"TOT: {s.get('total_days')}", f"PAY: {s['payable_days']}", f"Dur: {s['total_hours']}"]
            ws.append(cells)
            ws[f"A{ws.max_row}"].font = Font(bold=True, size=8)
            for c in ws[ws.max_row][:len(cells)]:
                c.font = Font(bold=True, size=8)
            ws.append([])

    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 24
    for i in range(3, total_cols + 1):
        ws.column_dimensions[get_column_letter(i)].width = 7
    ws.freeze_panes = "C6"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=status_report_{p['month']}.xlsx"})


@router.get("/attendance/decided-approvals")
async def get_decided_attendance_approvals(entity_id: Optional[str] = None,
                                           current_user: dict = Depends(get_current_user)):
    """History of HR-decided attendance approvals (late in / early out etc.)."""
    if current_user.get("role") not in ATT_APPROVAL_ROLES:
        raise HTTPException(status_code=403, detail="Only HR/Admin can view attendance approvals")
    q = {"hr_decision": {"$exists": True}}
    ent = entity_id or (current_user.get("entity_id") if current_user.get("role") != "super_admin" else None)
    if ent:
        q["entity_id"] = {"$in": await get_descendant_entity_ids(ent)}
    records = await db.attendance.find(q, {"_id": 0}).sort("hr_decision.decided_at", -1).to_list(5000)
    emp_ids = list({r.get("employee_id") for r in records if r.get("employee_id")})
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}},
                                   {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1, "department": 1}).to_list(len(emp_ids) + 5)
    emap = {e["employee_id"]: e for e in emps}
    for r in records:
        e = emap.get(r.get("employee_id"), {})
        r["employee_name"] = full_name(e) or r.get("employee_id")
        r["department"] = e.get("department", "")
        r["flags"] = _flag_reasons(r)
    return records


@router.post("/attendance/{attendance_id}/revert-decision")
async def revert_attendance_decision(attendance_id: str,
                                     current_user: dict = Depends(get_current_user)):
    """Undo an HR decision so the record goes back to Pending for re-deciding.
    If the decision had deducted a leave, that leave is deleted and the balance restored."""
    if current_user.get("role") not in ATT_APPROVAL_ROLES:
        raise HTTPException(status_code=403, detail="Only HR/Admin can revert attendance decisions")
    rec = await db.attendance.find_one({"attendance_id": attendance_id}, {"_id": 0})
    if not rec or not rec.get("hr_decision"):
        raise HTTPException(status_code=404, detail="No decided record found")
    hd = rec["hr_decision"]
    # Undo leave deduction if the reject created one
    if hd.get("leave_id"):
        lv = await db.leave_requests.find_one({"leave_id": hd["leave_id"]}, {"_id": 0})
        if lv:
            days = float(lv.get("days") or 0)
            await db.leave_balances.update_one(
                {"employee_id": lv["employee_id"], "leave_type": lv["leave_type"]},
                {"$inc": {"used": -days, "balance": days}})
            await db.leave_requests.delete_one({"leave_id": hd["leave_id"]})
    await db.attendance.update_one(
        {"attendance_id": attendance_id},
        {"$set": {"status": "pending_approval", "requires_approval": True},
         "$unset": {"hr_decision": ""}})
    await log_audit(current_user, "revert", "attendance", attendance_id,
                    f"Reverted HR decision on {rec.get('employee_id')} {rec.get('date')} — back to pending")
    return {"message": "Decision reverted — record is back in Pending for re-deciding"}


@router.get("/attendance/duplicates")
async def find_duplicate_attendance(from_date: Optional[str] = None, to_date: Optional[str] = None,
                                    employee_id: Optional[str] = None,
                                    current_user: dict = Depends(get_current_user)):
    """List days where an employee has MORE THAN ONE attendance row.
    Duplicates were created when a slow/timed-out check-in was retried."""
    if current_user.get("role") not in ("hr", "admin", "super_admin", "institute_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view duplicate attendance")

    match: dict = {}
    if employee_id:
        match["employee_id"] = employee_id
    if from_date or to_date:
        match["date"] = {}
        if from_date:
            match["date"]["$gte"] = from_date
        if to_date:
            match["date"]["$lte"] = to_date
    if current_user.get("role") in ("institute_admin", "branch_admin") and current_user.get("entity_id"):
        match["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}

    pipeline = [
        {"$match": match} if match else {"$match": {}},
        {"$group": {"_id": {"employee_id": "$employee_id", "date": "$date"},
                    "count": {"$sum": 1},
                    "rows": {"$push": {"attendance_id": "$attendance_id", "check_in": "$check_in",
                                       "check_out": "$check_out", "work_hours": "$work_hours",
                                       "attendance_type": "$attendance_type",
                                       "created_at": "$created_at"}}}},
        {"$match": {"count": {"$gt": 1}}},
        {"$sort": {"_id.date": -1}},
        {"$limit": 2000},
    ]
    groups = await db.attendance.aggregate(pipeline).to_list(2000)
    emp_ids = list({g["_id"]["employee_id"] for g in groups})
    names = {e["employee_id"]: full_name(e)
             for e in await db.employees.find({"employee_id": {"$in": emp_ids}},
                                              {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1}).to_list(5000)}
    rows = [{"employee_id": g["_id"]["employee_id"],
             "employee_name": names.get(g["_id"]["employee_id"], g["_id"]["employee_id"]),
             "date": g["_id"]["date"], "count": g["count"],
             "rows": sorted(g["rows"], key=lambda r: r.get("created_at") or "")} for g in groups]
    return {"groups": rows, "total_days": len(rows),
            "extra_rows": sum(r["count"] - 1 for r in rows)}


@router.post("/attendance/duplicates/merge")
async def merge_duplicate_attendance(body: dict = None, current_user: dict = Depends(get_current_user)):
    """Merge duplicate rows for the same employee+date into one: earliest check-in,
    latest check-out, work hours recomputed. Body: {employee_id?, from_date?, to_date?}."""
    if current_user.get("role") not in ("hr", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can merge duplicate attendance")
    body = body or {}
    found = await find_duplicate_attendance(from_date=body.get("from_date"), to_date=body.get("to_date"),
                                            employee_id=body.get("employee_id"), current_user=current_user)
    merged = removed = 0
    for grp in found["groups"]:
        rows = grp["rows"]
        keep = rows[0]
        check_ins = sorted([r["check_in"] for r in rows if r.get("check_in")])
        check_outs = sorted([r["check_out"] for r in rows if r.get("check_out")])
        update = {"check_in": check_ins[0] if check_ins else None,
                  "check_out": check_outs[-1] if check_outs else None,
                  "merged_from": [r["attendance_id"] for r in rows[1:]],
                  "merged_at": datetime.now(timezone.utc).isoformat()}
        if update["check_in"] and update["check_out"]:
            try:
                ci = datetime.strptime(update["check_in"], "%H:%M:%S")
                co = datetime.strptime(update["check_out"], "%H:%M:%S")
                update["work_hours"] = round((co - ci).seconds / 3600, 2)
            except Exception:
                pass
        await db.attendance.update_one({"attendance_id": keep["attendance_id"]}, {"$set": update})
        r = await db.attendance.delete_many(
            {"attendance_id": {"$in": [x["attendance_id"] for x in rows[1:]]}})
        merged += 1
        removed += r.deleted_count
    await log_audit(current_user, "attendance_dedupe", "attendance", body.get("employee_id"),
                    f"Merged duplicates on {merged} day(s), removed {removed} extra row(s)")
    # With the data clean, enforce one-row-per-day at the database level
    index_created = False
    try:
        await db.attendance.create_index([("employee_id", 1), ("date", 1)],
                                         unique=True, name="uniq_employee_date", background=True)
        index_created = True
    except Exception as e:
        logger.warning(f"Unique attendance index still not possible: {e}")
    return {"days_merged": merged, "rows_removed": removed, "duplicate_guard_enabled": index_created,
            "message": f"Merged duplicate attendance on {merged} day(s) and removed {removed} extra row(s)"
                       + (" — duplicates are now blocked at the database level." if index_created else "")}
