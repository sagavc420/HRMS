from fastapi import APIRouter, HTTPException, Depends, Request
from typing import List, Optional
from datetime import datetime, timezone, timedelta
import uuid
import math
import logging

from database import db
from auth import get_current_user, require_permission, check_permission
from config import *
from models import *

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
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can configure geo-fence")
    # HR can only edit their own entity's geo-fence
    if current_user.get("role") == "hr" and current_user.get("entity_id") and current_user.get("entity_id") != entity_id:
        raise HTTPException(status_code=403, detail="HR can only configure geo-fence for their own institute")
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

    geofence = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0})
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
    geofence = await db.geofence_configs.find_one({"entity_id": employee["entity_id"]}, {"_id": 0})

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
    if employee_id:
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

    total_records = len(records)
    present = sum(1 for r in records if r.get("status") == "present")
    absent = sum(1 for r in records if r.get("status") == "absent")
    half_day = sum(1 for r in records if r.get("status") == "half_day")
    on_leave = sum(1 for r in records if r.get("status") == "on_leave")
    late_count = sum(1 for r in records if r.get("late_mark"))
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
    analytics["employee_name"] = f"{employee.get('first_name', '')} {employee.get('last_name', '')}"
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
        a["employee_name"] = f"{emp.get('first_name', '')} {emp.get('last_name', '')}"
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
