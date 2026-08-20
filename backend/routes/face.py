from fastapi import APIRouter, HTTPException, Depends
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel
import uuid
import math
import logging

from database import db
from auth import get_current_user, require_permission
from helpers.lookup import find_employee_by_email
from helpers.audit import log_audit
from helpers.entity_tree import get_descendant_entity_ids

HR_ROLES = ("super_admin", "admin", "hr", "institute_admin", "branch_admin")


async def _assert_face_target_in_scope(current_user: dict, employee_id: str):
    """For institute_admin / branch_admin, verify the target face-registration's
    employee is within their entity subtree. Super_admin / admin / hr bypass."""
    role = current_user.get("role")
    if role in ("super_admin", "admin", "hr"):
        return
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "entity_id": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    caller_entity = current_user.get("entity_id")
    if not caller_entity:
        raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
    allowed_ids = await get_descendant_entity_ids(caller_entity)
    if emp.get("entity_id") not in allowed_ids:
        raise HTTPException(status_code=403, detail="This employee is outside your institute/branch scope.")

logger = logging.getLogger(__name__)
router = APIRouter()

IST = timezone(timedelta(hours=5, minutes=30))


class FaceRegisterRequest(BaseModel):
    employee_id: str
    descriptor: List[float]  # 128-dim face embedding
    face_snapshot: Optional[str] = None  # base64 encoded face image for HR review


class FaceVerifyRequest(BaseModel):
    # Optional: employees flagged face_exempt mark attendance with GPS only
    descriptor: Optional[List[float]] = None  # 128-dim face embedding from camera
    latitude: float
    longitude: float
    accuracy: Optional[float] = None  # GPS accuracy radius in meters (iOS often 50-150m)
    action: Optional[str] = None  # 'check_in' or 'check_out' — employee selects


class FaceApproveRequest(BaseModel):
    registration_id: str
    action: str  # approve / reject


def cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def euclidean_distance(a: List[float], b: List[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


# ==================== FACE REGISTRATION ====================

@router.post("/face/register")
async def register_face(data: FaceRegisterRequest, current_user: dict = Depends(get_current_user)):
    """Register face embedding for an employee. HR registers directly, employee self-registers (needs approval)."""
    user_role = current_user.get("role", "employee")
    is_hr = user_role in ("super_admin", "admin", "hr")

    if not is_hr:
        # Employee self-registration: must match their own profile
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != data.employee_id:
            raise HTTPException(status_code=403, detail="You can only register your own face")

    emp = await db.employees.find_one({"employee_id": data.employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    if len(data.descriptor) != 128:
        raise HTTPException(status_code=400, detail="Invalid face descriptor. Expected 128-dimension vector.")

    # Block duplicate submissions: if there's already a pending registration for this employee,
    # reject with a clear message instead of creating multiple requests.
    existing_pending = await db.face_registrations.find_one(
        {"employee_id": data.employee_id, "status": "pending"}, {"_id": 0}
    )
    if existing_pending and not is_hr:
        raise HTTPException(
            status_code=409,
            detail="A face registration request is already submitted. Please wait for HR approval."
        )

    registration = {
        "registration_id": f"face_{uuid.uuid4().hex[:12]}",
        "employee_id": data.employee_id,
        "descriptor": data.descriptor,
        "face_snapshot": data.face_snapshot,
        "registered_by": current_user["user_id"],
        "status": "approved" if is_hr else "pending",
        "created_at": datetime.now(IST).isoformat(),
    }
    await db.face_registrations.insert_one(registration)

    if is_hr:
        # HR direct registration is auto-approved. Replace any prior approved records
        # for this employee so we keep exactly ONE approved face descriptor on file.
        # (Prevents the stale-descriptor bug after re-registration.)
        await db.face_registrations.delete_many({
            "employee_id": data.employee_id,
            "registration_id": {"$ne": registration["registration_id"]},
            "status": {"$in": ["approved", "pending"]}
        })
        await db.employees.update_one(
            {"employee_id": data.employee_id},
            {"$set": {"face_registered": True, "face_registration_id": registration["registration_id"]}}
        )

    await log_audit(current_user, "face_register", "face", data.employee_id,
                    f"Face registered for {data.employee_id} ({'auto-approved' if is_hr else 'pending approval'})")

    return {
        "registration_id": registration["registration_id"],
        "status": registration["status"],
        "message": "Face registered successfully" if is_hr else "Face registration request submitted. Please wait for HR approval."
    }


@router.post("/face/approve")
async def approve_face_registration(data: FaceApproveRequest, current_user: dict = Depends(get_current_user)):
    """HR / Admin / Institute-Admin approves or rejects employee self-registered face.
    Institute-admin / branch-admin can only approve for employees inside their subtree."""
    if current_user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Institute-Admin can approve face registrations")

    reg = await db.face_registrations.find_one({"registration_id": data.registration_id}, {"_id": 0})
    if not reg:
        raise HTTPException(status_code=404, detail="Registration not found")

    await _assert_face_target_in_scope(current_user, reg["employee_id"])

    if data.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'")

    if data.action == "approve":
        # Replace any older approved registrations for this employee so there's exactly ONE approved face on file.
        # This is critical: stale approved descriptors cause attendance "face mismatch" failures after re-registration.
        await db.face_registrations.delete_many({
            "employee_id": reg["employee_id"],
            "registration_id": {"$ne": data.registration_id},
            "status": "approved"
        })

    await db.face_registrations.update_one(
        {"registration_id": data.registration_id},
        {"$set": {"status": "approved" if data.action == "approve" else "rejected",
                  "approved_by": current_user["user_id"],
                  "approved_at": datetime.now(IST).isoformat()}}
    )

    if data.action == "approve":
        await db.employees.update_one(
            {"employee_id": reg["employee_id"]},
            {"$set": {"face_registered": True, "face_registration_id": data.registration_id}}
        )

    await log_audit(current_user, f"face_{data.action}", "face", reg["employee_id"],
                    f"Face registration {data.action}d for {reg['employee_id']}")
    return {"message": f"Face registration {data.action}d"}


@router.get("/face/registrations")
async def get_face_registrations(entity_id: Optional[str] = None, status: Optional[str] = None,
                                  current_user: dict = Depends(get_current_user)):
    """Get face registrations for admin view.
    Institute-admin / branch-admin see only their subtree. HR / Admin / Super-Admin see all."""
    role = current_user.get("role")
    if role not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}
    if status:
        query["status"] = status

    regs = await db.face_registrations.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)

    # Enrich with employee names
    for reg in regs:
        emp = await db.employees.find_one({"employee_id": reg["employee_id"]}, {"_id": 0, "first_name": 1, "last_name": 1, "department": 1, "entity_id": 1})
        if emp:
            reg["employee_name"] = f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip()
            reg["department"] = emp.get("department", "")
            reg["entity_id"] = emp.get("entity_id", "")

    # Scope-filter for institute/branch admins — only their subtree
    if role in ("institute_admin", "branch_admin"):
        caller_entity = current_user.get("entity_id")
        if caller_entity:
            allowed = set(await get_descendant_entity_ids(caller_entity))
            regs = [r for r in regs if r.get("entity_id") in allowed]

    if entity_id:
        regs = [r for r in regs if r.get("entity_id") == entity_id]

    # Remove descriptors from list view (large arrays), keep face_snapshot
    for r in regs:
        r.pop("descriptor", None)

    return regs


@router.get("/face/status/{employee_id}")
async def get_face_status(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Check if an employee has a registered face, and whether a pending request exists."""
    approved = await db.face_registrations.find_one(
        {"employee_id": employee_id, "status": "approved"},
        {"_id": 0, "registration_id": 1, "status": 1, "created_at": 1}
    )
    pending = None
    if not approved:
        pending = await db.face_registrations.find_one(
            {"employee_id": employee_id, "status": "pending"},
            {"_id": 0, "registration_id": 1, "status": 1, "created_at": 1}
        )
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "face_exempt": 1, "face_exempt_reason": 1})
    return {
        "registered": bool(approved),
        "registration": approved,
        "pending": bool(pending),
        "pending_request": pending,
        "face_exempt": bool((emp or {}).get("face_exempt")),
        "face_exempt_reason": (emp or {}).get("face_exempt_reason"),
    }


class FaceExemptionRequest(BaseModel):
    exempt: bool
    reason: Optional[str] = None


@router.get("/face/my-exemption")
async def get_my_face_exemption(current_user: dict = Depends(get_current_user)):
    """Whether the logged-in employee may mark attendance with GPS only (no face)."""
    employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "face_exempt": 1})
    if not employee:
        employee = await find_employee_by_email(current_user.get("email"))
    return {"face_exempt": bool((employee or {}).get("face_exempt"))}


@router.put("/face/exemption/{employee_id}")
async def set_face_exemption(employee_id: str, data: FaceExemptionRequest,
                             current_user: dict = Depends(get_current_user)):
    """HR flags an employee as exempt from face verification (GPS-only attendance).
    Used for staff whose devices cannot run browser face detection."""
    if current_user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Institute-Admin can change face exemption")
    await _assert_face_target_in_scope(current_user, employee_id)

    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "employee_id": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    if data.exempt:
        update = {"$set": {"face_exempt": True, "face_exempt_reason": data.reason or "",
                           "face_exempt_by": current_user["user_id"],
                           "face_exempt_at": datetime.now(IST).isoformat()}}
    else:
        update = {"$set": {"face_exempt": False},
                  "$unset": {"face_exempt_reason": "", "face_exempt_by": "", "face_exempt_at": ""}}
    await db.employees.update_one({"employee_id": employee_id}, update)
    await log_audit(current_user, "face_exemption_change", "face", employee_id,
                    f"face_exempt={data.exempt} reason={data.reason or '-'}")
    return {"message": "Face verification exemption enabled — this employee can now mark attendance with GPS only."
                       if data.exempt else
                       "Face verification is now required again for this employee.",
            "face_exempt": data.exempt}


@router.get("/face/exemptions")
async def list_face_exemptions(current_user: dict = Depends(get_current_user)):
    """List every employee currently exempt from face verification."""
    if current_user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Institute-Admin can view face exemptions")
    q = {"face_exempt": True}
    role = current_user.get("role")
    if role in ("institute_admin", "branch_admin"):
        caller_entity = current_user.get("entity_id")
        if not caller_entity:
            raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
        q["entity_id"] = {"$in": await get_descendant_entity_ids(caller_entity)}
    rows = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1, "department": 1,
            "face_exempt_reason": 1, "face_exempt_at": 1}
    ).to_list(2000)
    return rows


@router.delete("/face/registration/{employee_id}")
async def delete_face_registration(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Delete face registration for an employee (HR / Admin / Institute-Admin)."""
    if current_user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Institute-Admin can delete face registrations")
    await _assert_face_target_in_scope(current_user, employee_id)

    await db.face_registrations.delete_many({"employee_id": employee_id})
    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"face_registered": False}, "$unset": {"face_registration_id": ""}}
    )
    await log_audit(current_user, "face_delete", "face", employee_id, f"Face registration deleted for {employee_id}")
    return {"message": "Face registration deleted"}


@router.delete("/face/registration/by-id/{registration_id}")
async def delete_face_registration_by_id(registration_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a single face registration record by its registration_id.
    Useful for HR/Admin/Institute-Admin to remove a specific approved/pending entry from the management list."""
    if current_user.get("role") not in HR_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Institute-Admin can delete face registrations")

    reg = await db.face_registrations.find_one({"registration_id": registration_id}, {"_id": 0})
    if not reg:
        raise HTTPException(status_code=404, detail="Face registration not found")
    await _assert_face_target_in_scope(current_user, reg["employee_id"])

    await db.face_registrations.delete_one({"registration_id": registration_id})

    # If the deleted record was approved AND the employee had it linked, clear/refresh employee link
    emp_id = reg["employee_id"]
    remaining_approved = await db.face_registrations.count_documents(
        {"employee_id": emp_id, "status": "approved"}
    )
    if remaining_approved == 0:
        await db.employees.update_one(
            {"employee_id": emp_id},
            {"$set": {"face_registered": False}, "$unset": {"face_registration_id": ""}}
        )
    else:
        # Point employee to the most recent remaining approved record
        latest = await db.face_registrations.find(
            {"employee_id": emp_id, "status": "approved"}, {"_id": 0}
        ).sort("created_at", -1).limit(1).to_list(1)
        if latest:
            await db.employees.update_one(
                {"employee_id": emp_id},
                {"$set": {"face_registered": True, "face_registration_id": latest[0]["registration_id"]}}
            )

    await log_audit(current_user, "face_delete", "face", emp_id,
                    f"Deleted face registration {registration_id} for {emp_id}")
    return {"message": "Face registration deleted"}


@router.post("/face/cleanup-duplicates")
async def cleanup_duplicate_face_records(current_user: dict = Depends(get_current_user)):
    """One-time cleanup: for each employee, keep ONLY the latest approved face record.
    Removes stale duplicate descriptors that cause attendance face mismatch failures.
    Super Admin / Admin only."""
    if current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="Super Admin / Admin only")

    pipeline = [
        {"$match": {"status": "approved"}},
        {"$group": {"_id": "$employee_id", "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}}
    ]
    duplicates = await db.face_registrations.aggregate(pipeline).to_list(10000)

    removed = 0
    affected_employees = []
    for dup in duplicates:
        emp_id = dup["_id"]
        # Keep only the latest approved record
        records = await db.face_registrations.find(
            {"employee_id": emp_id, "status": "approved"}, {"_id": 0}
        ).sort("created_at", -1).to_list(100)
        keep_id = records[0]["registration_id"]
        result = await db.face_registrations.delete_many({
            "employee_id": emp_id,
            "status": "approved",
            "registration_id": {"$ne": keep_id}
        })
        removed += result.deleted_count
        affected_employees.append(emp_id)
        # Sync employee.face_registration_id
        await db.employees.update_one(
            {"employee_id": emp_id},
            {"$set": {"face_registered": True, "face_registration_id": keep_id}}
        )

    await log_audit(current_user, "face_cleanup", "face", None,
                    f"Cleaned up {removed} duplicate approved face records across {len(affected_employees)} employees")
    return {
        "message": f"Cleanup complete: removed {removed} duplicate approved face records",
        "duplicate_count": removed,
        "affected_employees": affected_employees
    }


# ==================== FACE + GEO ATTENDANCE ====================

@router.post("/attendance/face-geo-checkin")
async def face_geo_check_in(data: FaceVerifyRequest, current_user: dict = Depends(get_current_user)):
    """Combined face + geo-fence check-in/out with timing rules."""
    employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not employee:
        employee = await find_employee_by_email(current_user.get("email"))
    if not employee:
        raise HTTPException(status_code=404, detail="Employee profile not found. Please contact HR to link your account.")

    entity_id = employee["entity_id"]
    emp_id = employee["employee_id"]

    # Step 1: Verify geo-fence — walk up entity hierarchy so that sub-entities
    # (e.g. "CSE Diploma") inherit the parent institute's geofence when they
    # don't have their own. This fixes the "distance not matched" issue for
    # staff mapped to sub-entities.
    from routes.attendance import haversine
    from helpers.entity_tree import find_effective_geofence
    geofence = await find_effective_geofence(entity_id)
    distance = None
    inside = True

    if geofence and geofence.get("enabled"):
        distance = haversine(data.latitude, data.longitude, geofence["latitude"], geofence["longitude"])
        radius = geofence.get("radius", 300)
        # GPS-accuracy buffer: iPhones (Safari) frequently report 50-150m position
        # uncertainty even when standing on campus, while Androids report ~10-20m.
        # Give benefit of the doubt up to 150m of the DEVICE-REPORTED accuracy.
        acc_buffer = min(max(float(data.accuracy or 0), 0), 150)
        inside = max(0.0, distance - acc_buffer) <= radius
        if geofence.get("strict_mode") and not inside:
            raise HTTPException(
                status_code=403,
                detail=f"You are {int(distance)}m away from campus (GPS accuracy ±{int(acc_buffer)}m considered). "
                       f"Please move within {radius}m range, step outdoors for better GPS signal, and try again."
            )

    # Step 2: Verify face — SKIPPED entirely for employees HR has flagged as
    # face_exempt (their device cannot run browser face detection). Those staff
    # mark attendance on GPS alone.
    face_exempt = bool(employee.get("face_exempt"))
    dist = None
    similarity = None
    if face_exempt:
        await log_audit(current_user, "attendance_face_exempt", "attendance", emp_id,
                        "Attendance marked without face verification (HR-approved exemption)")
        return await _finalize_geo_attendance(
            data, current_user, employee, emp_id, entity_id, geofence,
            distance, inside, None, None, face_exempt=True,
        )

    if not data.descriptor:
        raise HTTPException(status_code=400, detail="Face data missing. Please allow camera access and try again.")

    # always use the most recently approved descriptor
    # (sort by created_at desc so re-registered faces take precedence over stale ones)
    reg_cursor = db.face_registrations.find(
        {"employee_id": emp_id, "status": "approved"}, {"_id": 0}
    ).sort("created_at", -1).limit(1)
    reg_list = await reg_cursor.to_list(1)
    reg = reg_list[0] if reg_list else None
    if not reg:
        raise HTTPException(status_code=400, detail="Face not registered. Please register your face first via Settings > Security.")

    stored_desc = reg["descriptor"]
    if len(data.descriptor) != 128:
        raise HTTPException(status_code=400, detail="Invalid face data. Please try again.")

    dist = euclidean_distance(data.descriptor, stored_desc)
    similarity = cosine_similarity(data.descriptor, stored_desc)
    # Global default 0.5 (strict) — face-api.js recommends 0.5 for security.
    # Per-employee override allowed for edge cases where face captures inconsistently
    # (poor lighting at registration, unique features, etc.). Backend clamps at 0.55
    # to prevent HR from accidentally weakening security across the board.
    MATCH_THRESHOLD = 0.5
    emp_override = employee.get("face_match_tolerance")
    if emp_override is not None:
        try:
            emp_override = float(emp_override)
            if 0.5 <= emp_override <= 0.55:
                MATCH_THRESHOLD = emp_override
        except (TypeError, ValueError):
            pass

    if dist > MATCH_THRESHOLD:
        await log_audit(current_user, "face_mismatch", "attendance", emp_id,
                        f"Face mismatch: distance={dist:.3f}, similarity={similarity:.3f}")
        raise HTTPException(
            status_code=403,
            detail=(
                f"Face does not match your registered profile (similarity {similarity*100:.0f}%). "
                "Please ensure good lighting, remove sunglasses/mask, look straight at the camera, and try again. "
                "If this keeps happening, re-register your face via Settings."
            ),
        )

    # SECURITY — reverse match: make sure the live face is NOT a closer match to
    # someone else in the SAME entity. Prevents User A from marking attendance using
    # User B's face while logged in as A.
    others_cursor = db.face_registrations.find(
        {"employee_id": {"$ne": emp_id}, "status": "approved"},
        {"_id": 0, "employee_id": 1, "descriptor": 1},
    )
    closest_other_id = None
    closest_other_dist = float("inf")
    async for other in others_cursor:
        try:
            d = euclidean_distance(data.descriptor, other["descriptor"])
        except Exception:
            continue
        if d < closest_other_dist:
            closest_other_dist = d
            closest_other_id = other["employee_id"]
    # If someone else's face is a CLOSER match than the logged-in user, deny.
    if closest_other_id and closest_other_dist < dist:
        await log_audit(
            current_user, "face_impersonation_attempt", "attendance", emp_id,
            f"Live face matched other employee {closest_other_id} (dist {closest_other_dist:.3f}) more closely than self (dist {dist:.3f})",
        )
        raise HTTPException(
            status_code=403,
            detail=(
                "Face verification failed: the captured face matches a different registered employee more closely than your own profile. "
                "Attendance can only be marked using your own face. This incident has been logged."
            ),
        )

    return await _finalize_geo_attendance(
        data, current_user, employee, emp_id, entity_id, geofence,
        distance, inside, dist, similarity, face_exempt=False,
    )


async def _finalize_geo_attendance(data, current_user, employee, emp_id, entity_id, geofence,
                                   distance, inside, dist, similarity, face_exempt: bool):
    """Shared timing-rules + record-write path for face-verified and GPS-only (exempt) check-ins."""
    # Step 3: Determine action and apply timing rules
    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    now_time = now.strftime("%H:%M:%S")
    now_hm = now.strftime("%H:%M")

    # Get timing config — geofence provides institute defaults, employee overrides win.
    checkin_start = geofence.get("checkin_start", "07:00") if geofence else "07:00"
    checkin_end = geofence.get("checkin_end", "11:00") if geofence else "11:00"
    checkout_start = geofence.get("checkout_start", "16:00") if geofence else "16:00"
    checkout_end = geofence.get("checkout_end", "20:00") if geofence else "20:00"
    late_mark_after = geofence.get("late_mark_after", "09:15") if geofence else "09:15"
    morning_half_day_after = geofence.get("morning_half_day_after", "11:00") if geofence else "11:00"
    evening_half_day_before = geofence.get("evening_half_day_before", "13:00") if geofence else "13:00"

    # Per-employee overrides (allows some staff to check-in till 10:30 without a late mark)
    if employee.get("late_check_in_after"):
        late_mark_after = employee["late_check_in_after"]
    if employee.get("morning_half_day_after"):
        morning_half_day_after = employee["morning_half_day_after"]

    # Determine action
    action = data.action
    if not action:
        # Auto-determine based on existing records
        existing_checkin = await db.attendance.find_one({
            "employee_id": emp_id, "date": today,
            "check_in": {"$exists": True, "$ne": None},
            "$or": [{"check_out": None}, {"check_out": {"$exists": False}}]
        }, {"_id": 0})
        action = "check_out" if existing_checkin else "check_in"

    # Check timing window
    requires_approval = False
    if action == "check_in" and (now_hm < checkin_start or now_hm > checkin_end):
        requires_approval = True
    elif action == "check_out" and (now_hm < checkout_start or now_hm > checkout_end):
        requires_approval = True

    # Determine late mark / half day + compute minutes-late or minutes-early for user-friendly toast
    late = False
    half_day = None
    minutes_late = 0
    minutes_early = 0

    def _hm_to_minutes(hm: str) -> int:
        try:
            h, m = hm.split(":")[:2]
            return int(h) * 60 + int(m)
        except Exception:
            return 0

    now_minutes = _hm_to_minutes(now_hm)
    if action == "check_in":
        if now_hm > morning_half_day_after:
            half_day = "morning_half"
            minutes_late = now_minutes - _hm_to_minutes(morning_half_day_after)
        elif now_hm > late_mark_after:
            late = True
            minutes_late = now_minutes - _hm_to_minutes(late_mark_after)
        elif now_hm < checkin_start:
            minutes_early = _hm_to_minutes(checkin_start) - now_minutes
    elif action == "check_out":
        if now_hm < evening_half_day_before:
            half_day = "evening_half"
            minutes_early = _hm_to_minutes(evening_half_day_before) - now_minutes
        elif now_hm < checkout_start:
            minutes_early = _hm_to_minutes(checkout_start) - now_minutes
        elif now_hm > checkout_end:
            minutes_late = now_minutes - _hm_to_minutes(checkout_end)

    # Execute action
    if action == "check_out":
        existing_checkin = await db.attendance.find_one({
            "employee_id": emp_id, "date": today,
            "check_in": {"$exists": True, "$ne": None},
            "$or": [{"check_out": None}, {"check_out": {"$exists": False}}]
        }, {"_id": 0})
        if not existing_checkin:
            raise HTTPException(status_code=400, detail="No active check-in found for today. Please check in first.")

        work_hours = 0
        try:
            ci = datetime.strptime(existing_checkin["check_in"], "%H:%M:%S")
            co = datetime.strptime(now_time, "%H:%M:%S")
            work_hours = round((co - ci).seconds / 3600, 2)
        except Exception:
            pass

        update_data = {
            "check_out": now_time,
            "work_hours": work_hours,
            "status": "present" if not requires_approval else "pending_approval",
            "checkout_face_verified": not face_exempt,
            "checkout_distance": round(distance, 1) if distance is not None else None,
        }
        if half_day:
            update_data["half_day"] = half_day

        await db.attendance.update_one(
            {"attendance_id": existing_checkin["attendance_id"]},
            {"$set": update_data}
        )
        record = await db.attendance.find_one({"attendance_id": existing_checkin["attendance_id"]}, {"_id": 0})
        # Build human-friendly message
        parts = [f"Checked out at {now_time}"]
        if work_hours:
            parts.append(f"worked {work_hours}h")
        if minutes_early:
            parts.append(f"early by {minutes_early} min")
        if minutes_late:
            parts.append(f"late by {minutes_late} min beyond window")
        if half_day == "evening_half":
            parts.append("counted as evening half-day")
        if requires_approval:
            parts.append("pending HR approval (outside checkout window)")
        message = " · ".join(parts)

        return {"action": "check_out", "record": record, "distance": int(distance) if distance is not None else None,
                "inside_geofence": inside, "face_match": not face_exempt, "face_exempt": face_exempt,
                "requires_approval": requires_approval,
                "work_hours": work_hours, "minutes_early": minutes_early, "minutes_late": minutes_late,
                "half_day": half_day, "message": message}

    # Check-in
    att_id = f"att_{uuid.uuid4().hex[:10]}"
    att_dict = {
        "attendance_id": att_id,
        "employee_id": emp_id,
        "entity_id": entity_id,
        "date": today,
        "check_in": now_time,
        "check_out": None,
        "status": "present" if not requires_approval else "pending_approval",
        "attendance_type": "geo_only" if face_exempt else "face_geo",
        "late_mark": late,
        "half_day": half_day,
        "work_hours": 0,
        "latitude": data.latitude,
        "longitude": data.longitude,
        "distance_from_campus": round(distance, 1) if distance is not None else None,
        "inside_geofence": inside,
        "face_verified": not face_exempt,
        "face_exempt": face_exempt,
        "face_distance": round(dist, 3) if dist is not None else None,
        "face_similarity": round(similarity, 3) if similarity is not None else None,
        "requires_approval": requires_approval,
        "marked_by": current_user["user_id"],
        "created_at": datetime.now(IST).isoformat(),
    }
    await db.attendance.insert_one(att_dict)
    att_dict.pop("_id", None)

    # Friendly check-in message
    parts = [f"Checked in at {now_time}"]
    if minutes_early:
        parts.append(f"early by {minutes_early} min")
    if late and minutes_late:
        parts.append(f"LATE by {minutes_late} min")
    if half_day == "morning_half":
        parts.append("counted as morning half-day")
    if distance is not None:
        parts.append(f"distance {int(distance)}m from campus")
    if requires_approval:
        parts.append("pending HR approval (outside check-in window)")
    message = " · ".join(parts)

    return {"action": "check_in", "record": att_dict, "distance": int(distance) if distance is not None else None,
            "inside_geofence": inside, "late_mark": late, "half_day": half_day,
            "face_match": not face_exempt, "face_exempt": face_exempt,
            "requires_approval": requires_approval,
            "minutes_late": minutes_late, "minutes_early": minutes_early, "message": message}


@router.post("/attendance/auto-checkout")
async def auto_checkout_cron(current_user: dict = Depends(get_current_user)):
    """Auto checkout employees who forgot to checkout. Run by admin/system."""
    if current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="Admin only")

    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")

    # Find all open check-ins for today
    open_records = await db.attendance.find({
        "date": today,
        "check_in": {"$exists": True, "$ne": None},
        "$or": [{"check_out": None}, {"check_out": {"$exists": False}}]
    }, {"_id": 0}).to_list(5000)

    count = 0
    for record in open_records:
        entity_id = record.get("entity_id")
        geofence = await db.geofence_configs.find_one({"entity_id": entity_id}, {"_id": 0})
        auto_time = geofence.get("auto_checkout_time", "18:00") if geofence else "18:00"

        if now.strftime("%H:%M") >= auto_time:
            work_hours = 0
            try:
                ci = datetime.strptime(record["check_in"], "%H:%M:%S")
                co = datetime.strptime(auto_time + ":00", "%H:%M:%S")
                work_hours = round((co - ci).seconds / 3600, 2)
            except Exception:
                pass

            await db.attendance.update_one(
                {"attendance_id": record["attendance_id"]},
                {"$set": {
                    "check_out": auto_time + ":00",
                    "work_hours": work_hours,
                    "status": "present",
                    "auto_checkout": True
                }}
            )
            count += 1

    return {"message": f"Auto checkout completed for {count} employees", "count": count}
