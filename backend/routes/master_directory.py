"""Master Employee Directory — Super Admin universal view + CRUD.

Single source of truth for every employee in the entire system:
  • Cross-entity listing (all institutes, all branches)
  • Inline edit of department / designation / role / entity / status
  • Bulk edit across many employees in one call
  • Soft-delete (default) or Hard-delete with history wipe
  • Auto-propagates changes to: users, employees, attendance, leaves, payroll,
    recruitment_applications, leave_balances, audit log.

All endpoints are Super Admin only.
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Any, Dict, List, Optional
from datetime import datetime, timezone
import re as _re

from database import db
from auth import get_current_user
from helpers.audit import log_audit

router = APIRouter()


def _require_super(current_user: dict):
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")


# Fields the Super Admin can mass-update for an employee
_EMP_EDITABLE = {
    "first_name", "last_name", "email", "phone",
    "department", "designation", "category", "appointment_type",
    "entity_id", "is_active",
    "date_of_joining", "address",
}
# Fields propagated to the linked user document
_USER_EDITABLE = {"email", "name", "entity_id", "department", "role", "is_active", "custom_permissions"}


@router.post("/admin/master-directory")
async def md_create(request: Request, current_user: dict = Depends(get_current_user)):
    """Create a brand-new employee (and matching user account) from the Master Directory.

    Body: {
      "first_name", "last_name", "email", "phone"?,
      "department"?, "designation"?, "category"?, "appointment_type"?,
      "entity_id"?, "date_of_joining"?, "role"? (default 'employee'),
      "password"? (auto-generated if omitted), "custom_permissions"?: [...]
    }
    Returns: { employee_id, user_id, email, temp_password }
    Super Admin only.
    """
    _require_super(current_user)
    body = await request.json() if request.headers.get("content-length") else {}

    first = (body.get("first_name") or "").strip()
    last = (body.get("last_name") or "").strip()
    email = (body.get("email") or "").strip().lower()
    if not first or not email:
        raise HTTPException(status_code=400, detail="first_name and email are required")
    if not _re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        raise HTTPException(status_code=400, detail="Invalid email format")

    # Duplicate check on email or employee_id
    existing_user = await db.users.find_one(
        {"email": {"$regex": f"^{_re.escape(email)}$", "$options": "i"}}, {"_id": 0}
    )
    if existing_user:
        raise HTTPException(status_code=409, detail=f"User with email {email} already exists")
    existing_emp = await db.employees.find_one(
        {"email": {"$regex": f"^{_re.escape(email)}$", "$options": "i"}}, {"_id": 0}
    )
    if existing_emp:
        raise HTTPException(status_code=409, detail=f"Employee with email {email} already exists")

    import uuid as _uu
    import secrets
    import string as _s
    from auth import hash_password
    from config import LEAVE_TYPES

    role = (body.get("role") or "employee").strip().lower()
    employee_id = body.get("employee_id") or f"EMP{_uu.uuid4().hex[:8].upper()}"
    user_id = f"user_{_uu.uuid4().hex[:12]}"

    alpha = _s.ascii_letters + _s.digits
    temp_password = body.get("password") or ("Emp@" + "".join(secrets.choice(alpha) for _ in range(8)))

    now = datetime.now(timezone.utc).isoformat()
    emp_doc = {
        "employee_id": employee_id,
        "user_id": user_id,
        "first_name": first,
        "last_name": last,
        "email": email,
        "phone": (body.get("phone") or "").strip(),
        "department": (body.get("department") or "").strip(),
        "designation": (body.get("designation") or "").strip(),
        "category": (body.get("category") or "Teaching").strip(),
        "appointment_type": (body.get("appointment_type") or "Permanent").strip(),
        "entity_id": (body.get("entity_id") or "").strip() or None,
        "date_of_joining": (body.get("date_of_joining") or datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        "salary_type": "breakdown",
        "consolidated_salary": 0,
        "basic_salary": 0,
        "gross_salary": 0,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": now,
    }
    await db.employees.insert_one(emp_doc)
    emp_doc.pop("_id", None)

    user_doc = {
        "user_id": user_id,
        "employee_id": employee_id,
        "email": email,
        "name": f"{first} {last}".strip(),
        "role": role,
        "entity_id": emp_doc["entity_id"],
        "department": emp_doc["department"],
        "password_hash": hash_password(temp_password),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "must_change_password": True,
        "custom_permissions": list(body.get("custom_permissions") or []),
        "revoked_permissions": [],
        "created_at": now,
    }
    await db.users.insert_one(user_doc)

    # Seed leave balances
    try:
        bals = [{"employee_id": employee_id, "leave_type": lt, "total": 0, "used": 0, "balance": 0} for lt in LEAVE_TYPES]
        if bals:
            await db.leave_balances.insert_many(bals)
    except Exception:
        pass

    await log_audit(current_user, "create", "employee", employee_id,
                    f"Created employee {first} {last} ({email}) via Master Directory")

    return {
        "employee_id": employee_id,
        "user_id": user_id,
        "email": email,
        "temp_password": temp_password,
        "role": role,
    }


@router.get("/admin/master-directory")
async def md_list(
    search: Optional[str] = None,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    designation: Optional[str] = None,
    category: Optional[str] = None,
    appointment_type: Optional[str] = None,
    role: Optional[str] = None,
    status: Optional[str] = None,  # active | inactive | all
    current_user: dict = Depends(get_current_user),
):
    """Returns every employee enriched with user role + custom_permissions + entity name."""
    _require_super(current_user)

    q: Dict[str, Any] = {}
    if entity_id:
        q["entity_id"] = entity_id
    if department:
        q["department"] = department
    if designation:
        q["designation"] = designation
    if category:
        q["category"] = category
    if appointment_type:
        q["appointment_type"] = appointment_type
    if status == "active":
        q["is_active"] = True
    elif status == "inactive":
        q["is_active"] = False
    # 'all' or None → no filter

    if search:
        rx = {"$regex": _re.escape(search.strip()), "$options": "i"}
        q["$or"] = [
            {"first_name": rx}, {"last_name": rx}, {"email": rx},
            {"employee_id": rx}, {"designation": rx}, {"department": rx},
        ]

    employees = await db.employees.find(q, {"_id": 0}).to_list(5000)

    # Build user / entity lookup tables
    emails = [(e.get("email") or "").lower() for e in employees if e.get("email")]
    users: Dict[str, Dict[str, Any]] = {}
    if emails:
        cursor = db.users.find(
            {"email": {"$in": emails}},
            {"_id": 0, "user_id": 1, "email": 1, "role": 1, "is_active": 1, "custom_permissions": 1, "last_login": 1}
        )
        async for u in cursor:
            users[(u.get("email") or "").lower()] = u

    entity_ids = list({e.get("entity_id") for e in employees if e.get("entity_id")})
    entities: Dict[str, str] = {}
    if entity_ids:
        cursor = db.entities.find({"entity_id": {"$in": entity_ids}}, {"_id": 0, "entity_id": 1, "name": 1})
        async for ent in cursor:
            entities[ent["entity_id"]] = ent.get("name", "")

    out: List[Dict[str, Any]] = []
    for e in employees:
        u = users.get((e.get("email") or "").lower(), {})
        emp_role = u.get("role") or "employee"
        if role and emp_role != role:
            continue
        out.append({
            "employee_id": e.get("employee_id"),
            "user_id": u.get("user_id", ""),
            "first_name": e.get("first_name", ""),
            "last_name": e.get("last_name", ""),
            "email": e.get("email", ""),
            "phone": e.get("phone", ""),
            "department": e.get("department", ""),
            "designation": e.get("designation", ""),
            "category": e.get("category", ""),
            "appointment_type": e.get("appointment_type", ""),
            "entity_id": e.get("entity_id", ""),
            "entity_name": entities.get(e.get("entity_id", ""), ""),
            "role": emp_role,
            "custom_permissions": u.get("custom_permissions") or [],
            "is_active": e.get("is_active", True),
            "last_login": u.get("last_login", ""),
            "date_of_joining": e.get("date_of_joining", ""),
        })
    out.sort(key=lambda r: ((r.get("entity_name") or "").lower(), (r.get("department") or "").lower(),
                            (r.get("last_name") or r.get("first_name") or "").lower()))
    return {"count": len(out), "rows": out}


async def _propagate_employee_change(emp_old: dict, emp_new: dict):
    """When an employee's identity-bearing fields change, refresh cached copies in
    attendance, leaves, payroll, leave_balances, recruitment_applications."""
    emp_id = emp_new["employee_id"]
    cache_updates: Dict[str, Any] = {}
    full_name_old = f"{emp_old.get('first_name','')} {emp_old.get('last_name','')}".strip()
    full_name_new = f"{emp_new.get('first_name','')} {emp_new.get('last_name','')}".strip()

    if full_name_old != full_name_new:
        cache_updates["employee_name"] = full_name_new
    if emp_old.get("department") != emp_new.get("department"):
        cache_updates["department"] = emp_new.get("department", "")
    if emp_old.get("entity_id") != emp_new.get("entity_id"):
        cache_updates["entity_id"] = emp_new.get("entity_id", "")

    if not cache_updates:
        return

    # Apply to caches (silent failure is fine — these are denormalised mirrors)
    for coll in ("attendance", "leaves", "payroll", "leave_balances"):
        try:
            await db[coll].update_many({"employee_id": emp_id}, {"$set": cache_updates})
        except Exception:
            pass

    # Recruitment_applications often store applicant data, but they're keyed by candidate
    # email/application_id — only sync if the applicant was previously hired into THIS employee.
    if emp_old.get("email") and emp_old.get("email") == emp_new.get("email"):
        try:
            await db.recruitment_applications.update_many(
                {"email": emp_new["email"], "status": "hired"},
                {"$set": {k: v for k, v in cache_updates.items() if k in ("department", "entity_id")}}
            )
        except Exception:
            pass


@router.put("/admin/master-directory/{employee_id}")
async def md_update(employee_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Update one employee + propagate to linked user + cached mirrors."""
    _require_super(current_user)
    body = await request.json()

    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    emp_updates = {k: v for k, v in body.items() if k in _EMP_EDITABLE}
    user_updates_in = {k: v for k, v in body.items() if k in _USER_EDITABLE}

    if not emp_updates and not user_updates_in:
        raise HTTPException(status_code=400, detail="Nothing to update")

    if "entity_id" in emp_updates and emp_updates["entity_id"]:
        ent = await db.entities.find_one({"entity_id": emp_updates["entity_id"]}, {"_id": 0, "entity_id": 1})
        if not ent:
            raise HTTPException(status_code=400, detail="entity_id does not exist")

    emp_updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    if emp_updates:
        await db.employees.update_one({"employee_id": employee_id}, {"$set": emp_updates})
    emp_new = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})

    # Sync the linked user (by email or user_id)
    user_doc = None
    target_email = (emp.get("email") or "").lower()
    if emp.get("user_id"):
        user_doc = await db.users.find_one({"user_id": emp["user_id"]}, {"_id": 0})
    if not user_doc and target_email:
        user_doc = await db.users.find_one(
            {"email": {"$regex": f"^{_re.escape(target_email)}$", "$options": "i"}}, {"_id": 0}
        )

    if user_doc:
        u_set: Dict[str, Any] = {}
        # Mirror identity from employee unless caller explicitly provided overrides
        if "first_name" in emp_updates or "last_name" in emp_updates:
            u_set["name"] = f"{emp_new.get('first_name','')} {emp_new.get('last_name','')}".strip()
        for k, v in user_updates_in.items():
            u_set[k] = v
        # Cascade department / entity / email / active automatically
        if "department" in emp_updates and "department" not in u_set:
            u_set["department"] = emp_updates["department"]
        if "entity_id" in emp_updates and "entity_id" not in u_set:
            u_set["entity_id"] = emp_updates["entity_id"]
        if "email" in emp_updates and "email" not in u_set:
            u_set["email"] = (emp_updates["email"] or "").lower()
        if "is_active" in emp_updates and "is_active" not in u_set:
            u_set["is_active"] = bool(emp_updates["is_active"])
        if u_set:
            u_set["updated_at"] = datetime.now(timezone.utc).isoformat()
            await db.users.update_one({"user_id": user_doc["user_id"]}, {"$set": u_set})

    # Propagate to denormalised caches
    await _propagate_employee_change(emp, emp_new)

    await log_audit(current_user, "update", "employee", employee_id,
                    f"Master-directory update: {sorted(set(list(emp_updates.keys()) + list(user_updates_in.keys())))}")

    # Return the freshly enriched row
    fresh = await md_list(search=None, current_user=current_user)
    row = next((r for r in fresh["rows"] if r["employee_id"] == employee_id), None)
    return row or {"employee_id": employee_id, "ok": True}


@router.post("/admin/master-directory/bulk-update")
async def md_bulk_update(request: Request, current_user: dict = Depends(get_current_user)):
    """Apply a single patch to many employees.

    Body: { "employee_ids": [...], "changes": { "department"?, "designation"?,
            "role"?, "entity_id"?, "category"?, "appointment_type"?, "is_active"? } }
    """
    _require_super(current_user)
    body = await request.json()
    ids: List[str] = body.get("employee_ids") or []
    changes: Dict[str, Any] = body.get("changes") or {}

    if not ids:
        raise HTTPException(status_code=400, detail="employee_ids is required")
    if not changes:
        raise HTTPException(status_code=400, detail="changes payload is required")

    # Build per-collection update doc
    emp_set = {k: v for k, v in changes.items() if k in _EMP_EDITABLE}
    user_set = {k: v for k, v in changes.items() if k in _USER_EDITABLE}

    if "entity_id" in emp_set and emp_set["entity_id"]:
        ent = await db.entities.find_one({"entity_id": emp_set["entity_id"]}, {"_id": 0, "entity_id": 1})
        if not ent:
            raise HTTPException(status_code=400, detail="entity_id does not exist")

    if not emp_set and not user_set:
        raise HTTPException(status_code=400, detail="No editable fields supplied")

    # Snapshot before updates so we can propagate cache changes
    before = await db.employees.find({"employee_id": {"$in": ids}}, {"_id": 0}).to_list(len(ids) + 1)
    before_map = {e["employee_id"]: e for e in before}

    if emp_set:
        emp_set["updated_at"] = datetime.now(timezone.utc).isoformat()
        await db.employees.update_many({"employee_id": {"$in": ids}}, {"$set": emp_set})

    # Refresh users — match by employee_id linkage OR by email
    if user_set or emp_set:
        # iterate employees one-by-one for user sync because each has its own email
        after = await db.employees.find({"employee_id": {"$in": ids}}, {"_id": 0}).to_list(len(ids) + 1)
        for emp_new in after:
            emp_old = before_map.get(emp_new["employee_id"], {})
            target_email = (emp_new.get("email") or "").lower()
            user_doc = None
            if emp_new.get("user_id"):
                user_doc = await db.users.find_one({"user_id": emp_new["user_id"]}, {"_id": 0})
            if not user_doc and target_email:
                user_doc = await db.users.find_one(
                    {"email": {"$regex": f"^{_re.escape(target_email)}$", "$options": "i"}}, {"_id": 0}
                )
            if user_doc:
                u_set: Dict[str, Any] = dict(user_set)
                if emp_set.get("department") is not None:
                    u_set.setdefault("department", emp_set["department"])
                if emp_set.get("entity_id") is not None:
                    u_set.setdefault("entity_id", emp_set["entity_id"])
                if "is_active" in emp_set:
                    u_set.setdefault("is_active", bool(emp_set["is_active"]))
                if u_set:
                    u_set["updated_at"] = datetime.now(timezone.utc).isoformat()
                    await db.users.update_one({"user_id": user_doc["user_id"]}, {"$set": u_set})
            await _propagate_employee_change(emp_old, emp_new)

    await log_audit(current_user, "bulk_update", "employee", "MANY",
                    f"Bulk-updated {len(ids)} employees: changes={list(changes.keys())}")
    return {"updated": len(ids), "changes_applied": list(changes.keys())}


@router.delete("/admin/master-directory/{employee_id}")
async def md_delete(
    employee_id: str,
    hard: bool = False,
    delete_history: bool = False,
    current_user: dict = Depends(get_current_user),
):
    """Soft (default) or hard delete an employee.

    Soft: sets `is_active=False` on both employee and linked user.
    Hard: deletes the employee + user documents. If `delete_history=true`, also
    deletes related rows in attendance, leaves, leave_balances, payroll. Recruitment
    applications and audit logs are preserved for compliance.
    """
    _require_super(current_user)
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    target_email = (emp.get("email") or "").lower()
    user_doc = None
    if emp.get("user_id"):
        user_doc = await db.users.find_one({"user_id": emp["user_id"]}, {"_id": 0})
    if not user_doc and target_email:
        user_doc = await db.users.find_one(
            {"email": {"$regex": f"^{_re.escape(target_email)}$", "$options": "i"}}, {"_id": 0}
        )

    if not hard:
        # Soft delete
        await db.employees.update_one(
            {"employee_id": employee_id},
            {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
        )
        if user_doc:
            await db.users.update_one({"user_id": user_doc["user_id"]}, {"$set": {"is_active": False}})
        await log_audit(current_user, "soft_delete", "employee", employee_id,
                        f"Soft-deleted employee {emp.get('email','')}")
        return {"deleted": "soft", "employee_id": employee_id}

    # Hard delete
    removed = {"employee": 0, "user": 0, "attendance": 0, "leaves": 0, "leave_balances": 0, "payroll": 0}
    res = await db.employees.delete_one({"employee_id": employee_id})
    removed["employee"] = res.deleted_count
    if user_doc:
        ru = await db.users.delete_one({"user_id": user_doc["user_id"]})
        removed["user"] = ru.deleted_count

    if delete_history:
        for coll in ("attendance", "leaves", "leave_balances", "payroll"):
            try:
                r = await db[coll].delete_many({"employee_id": employee_id})
                removed[coll] = r.deleted_count
            except Exception:
                pass

    await log_audit(current_user, "hard_delete", "employee", employee_id,
                    f"Hard-deleted employee {emp.get('email','')} | history={delete_history} | removed={removed}")
    return {"deleted": "hard", "employee_id": employee_id, "removed": removed}


@router.post("/admin/master-directory/bulk-delete")
async def md_bulk_delete(request: Request, current_user: dict = Depends(get_current_user)):
    """Bulk soft- or hard-delete employees.

    Body: { "employee_ids": [...], "hard": bool, "delete_history": bool }
    """
    _require_super(current_user)
    body = await request.json()
    ids: List[str] = body.get("employee_ids") or []
    if not ids:
        raise HTTPException(status_code=400, detail="employee_ids is required")
    hard = bool(body.get("hard"))
    delete_history = bool(body.get("delete_history"))

    if not hard:
        await db.employees.update_many(
            {"employee_id": {"$in": ids}},
            {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
        )
        # Mirror to users by collecting their emails
        emps = await db.employees.find({"employee_id": {"$in": ids}}, {"_id": 0, "email": 1, "user_id": 1}).to_list(len(ids) + 1)
        u_ids = [e["user_id"] for e in emps if e.get("user_id")]
        u_emails = [(e.get("email") or "").lower() for e in emps if e.get("email")]
        if u_ids:
            await db.users.update_many({"user_id": {"$in": u_ids}}, {"$set": {"is_active": False}})
        if u_emails:
            await db.users.update_many({"email": {"$in": u_emails}}, {"$set": {"is_active": False}})
        await log_audit(current_user, "bulk_soft_delete", "employee", "MANY", f"Soft-deleted {len(ids)} employees")
        return {"deleted": "soft", "count": len(ids)}

    # Hard
    emps = await db.employees.find({"employee_id": {"$in": ids}}, {"_id": 0, "email": 1, "user_id": 1}).to_list(len(ids) + 1)
    u_ids = [e["user_id"] for e in emps if e.get("user_id")]
    u_emails = [(e.get("email") or "").lower() for e in emps if e.get("email")]
    res_e = await db.employees.delete_many({"employee_id": {"$in": ids}})
    res_u_a = await db.users.delete_many({"user_id": {"$in": u_ids}}) if u_ids else None
    res_u_b = await db.users.delete_many({"email": {"$in": u_emails}}) if u_emails else None
    removed_u = (res_u_a.deleted_count if res_u_a else 0) + (res_u_b.deleted_count if res_u_b else 0)
    removed_hist = {}
    if delete_history:
        for coll in ("attendance", "leaves", "leave_balances", "payroll"):
            try:
                r = await db[coll].delete_many({"employee_id": {"$in": ids}})
                removed_hist[coll] = r.deleted_count
            except Exception:
                pass
    await log_audit(current_user, "bulk_hard_delete", "employee", "MANY",
                    f"Hard-deleted {len(ids)} employees | history={delete_history} | hist_removed={removed_hist}")
    return {
        "deleted": "hard",
        "count": res_e.deleted_count,
        "users_removed": removed_u,
        "history_removed": removed_hist,
    }


@router.get("/admin/master-directory/meta")
async def md_meta(current_user: dict = Depends(get_current_user)):
    """Distinct department / designation / category / role lists for the bulk-edit form."""
    _require_super(current_user)
    depts = [d for d in (await db.employees.distinct("department")) if d]
    desigs = [d for d in (await db.employees.distinct("designation")) if d]
    cats = [d for d in (await db.employees.distinct("category")) if d]
    appt_types = [d for d in (await db.employees.distinct("appointment_type")) if d]
    roles = [d for d in (await db.users.distinct("role")) if d]
    entities = await db.entities.find({}, {"_id": 0, "entity_id": 1, "name": 1, "type": 1, "level": 1}).to_list(2000)
    entities.sort(key=lambda x: ((x.get("level", 99)), (x.get("name") or "").lower()))
    return {
        "departments": sorted(depts, key=str.lower),
        "designations": sorted(desigs, key=str.lower),
        "categories": sorted(cats, key=str.lower),
        "appointment_types": sorted(appt_types, key=str.lower),
        "roles": sorted(roles, key=str.lower),
        "entities": entities,
    }
