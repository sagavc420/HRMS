"""
Data Integrity & Mapping module.

This module surfaces every employee in the system (regardless of `is_active`) and
highlights records where the linked User account is missing / inactive / has no
role mapping. HR / Super Admin can repair individual records or fix in bulk.
"""

from fastapi import APIRouter, HTTPException, Depends, Request, Query
from fastapi.responses import StreamingResponse
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
import io
import pandas as pd

from config import *  # noqa: F403,F401
from auth import get_current_user, require_permission, hash_password
from helpers.audit import log_audit
from database import db


router = APIRouter()


def _is_hr_or_admin(user: dict) -> bool:
    return user.get("role") in ("hr", "admin", "super_admin")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------- listing with audit flags ----------

@router.get("/data-integrity/employees")
async def list_with_audit(
    department: Optional[str] = None,
    category: Optional[str] = None,
    appointment_type: Optional[str] = None,
    issue: Optional[str] = Query(
        None,
        description="Filter to records with an issue: any|no_user|user_inactive|emp_inactive|no_role|no_entity",
    ),
    current_user: dict = Depends(get_current_user),
):
    """Return ALL employees (no is_active filter) plus audit flags for each.
    HR / Super Admin only."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")

    query: Dict[str, Any] = {}
    if department:
        query["department"] = department
    if category:
        query["category"] = category
    if appointment_type:
        query["appointment_type"] = appointment_type

    employees = await db.employees.find(query, {"_id": 0}).sort("created_at", -1).to_list(2000)

    # Index users by email (case-insensitive)
    user_emails = list({(e.get("email") or "").lower() for e in employees if e.get("email")})
    users = []
    if user_emails:
        users = await db.users.find({"email": {"$in": user_emails}}, {"_id": 0}).to_list(5000)
    user_by_email = {(u.get("email") or "").lower(): u for u in users}

    results = []
    for e in employees:
        email = (e.get("email") or "").lower()
        u = user_by_email.get(email)
        flags = {
            "has_user_account": bool(u),
            "user_is_active": (u.get("is_active") if u else None),
            "user_has_role": bool(u and u.get("role")),
            "user_role": (u.get("role") if u else None),
            "user_id_linked": bool(e.get("user_id")) and e.get("user_id") == (u.get("user_id") if u else None),
            "emp_is_active": bool(e.get("is_active")),
            "entity_id_set": bool(e.get("entity_id")),
            "department_set": bool(e.get("department")),
            "appointment_type_set": bool(e.get("appointment_type")),
        }
        # Derived "issue" summary
        issues: List[str] = []
        if not flags["has_user_account"]:
            issues.append("no_user")
        elif not flags["user_is_active"]:
            issues.append("user_inactive")
        elif not flags["user_has_role"]:
            issues.append("no_role")
        if not flags["emp_is_active"]:
            issues.append("emp_inactive")
        if not flags["entity_id_set"]:
            issues.append("no_entity")
        if not flags["user_id_linked"]:
            issues.append("not_linked")
        flags["issues"] = issues
        flags["has_issues"] = bool(issues)
        rec = {**e, "audit": flags}
        results.append(rec)

    # Filter by `issue`
    if issue:
        issue = issue.lower()
        if issue == "any":
            results = [r for r in results if r["audit"]["has_issues"]]
        else:
            results = [r for r in results if issue in r["audit"]["issues"]]

    return {
        "total": len(results),
        "filters": {"department": department, "category": category, "appointment_type": appointment_type, "issue": issue},
        "employees": results,
    }


@router.get("/data-integrity/employees-export")
async def export_with_audit(
    department: Optional[str] = None,
    category: Optional[str] = None,
    appointment_type: Optional[str] = None,
    issue: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Excel download of the same data-integrity view."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    data = await list_with_audit(department, category, appointment_type, issue, current_user)
    rows = []
    for e in data["employees"]:
        a = e.get("audit") or {}
        rows.append({
            "Employee ID": e.get("employee_id"),
            "First Name": e.get("first_name"),
            "Last Name": e.get("last_name"),
            "Email": e.get("email"),
            "Phone": e.get("phone"),
            "Department": e.get("department"),
            "Designation": e.get("designation"),
            "Category": e.get("category"),
            "Appointment Type": e.get("appointment_type"),
            "Entity ID": e.get("entity_id"),
            "Emp Active": e.get("is_active"),
            "User Account?": a.get("has_user_account"),
            "User Active": a.get("user_is_active"),
            "User Role": a.get("user_role"),
            "User Linked": a.get("user_id_linked"),
            "Issues": ", ".join(a.get("issues") or []) or "—",
            "Created At": e.get("created_at"),
        })
    df = pd.DataFrame(rows or [{"info": "No employees match filters"}])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Employees Audit", index=False)
    buf.seek(0)
    fname = f"data_integrity_employees_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------- single-record remap / repair ----------

ALLOWED_REMAP_FIELDS = {"department", "category", "appointment_type", "designation", "entity_id", "is_active"}


@router.put("/data-integrity/employees/{employee_id}/remap")
async def remap_employee(employee_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Update mapping fields for a single employee record."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    body = await request.json()
    updates = {k: v for k, v in body.items() if k in ALLOWED_REMAP_FIELDS}
    if not updates:
        raise HTTPException(status_code=400, detail=f"Provide at least one of: {sorted(ALLOWED_REMAP_FIELDS)}")
    updates["updated_at"] = _now_iso()
    res = await db.employees.update_one({"employee_id": employee_id}, {"$set": updates})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Keep the linked user record's department in sync (if user exists)
    if "department" in updates or "entity_id" in updates:
        emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "email": 1, "department": 1, "entity_id": 1})
        if emp and emp.get("email"):
            user_updates = {k: emp[k] for k in ("department", "entity_id") if emp.get(k)}
            if user_updates:
                await db.users.update_one({"email": emp["email"].lower()}, {"$set": user_updates})

    await log_audit(current_user, "remap", "employee", employee_id, f"Updated mapping: {list(updates.keys())}")
    return await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})


@router.put("/data-integrity/bulk-remap")
async def bulk_remap(request: Request, current_user: dict = Depends(get_current_user)):
    """Bulk-update mapping fields across many employees.
    Body: { "employee_ids": [...], "updates": { "department": "...", "category": "...", ... } }
    """
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    body = await request.json()
    employee_ids = body.get("employee_ids") or []
    raw_updates = body.get("updates") or {}
    if not employee_ids or not isinstance(employee_ids, list):
        raise HTTPException(status_code=400, detail="Provide employee_ids as a non-empty list")
    updates = {k: v for k, v in raw_updates.items() if k in ALLOWED_REMAP_FIELDS and v not in (None, "")}
    if not updates:
        raise HTTPException(status_code=400, detail="Provide at least one valid field to update")
    updates["updated_at"] = _now_iso()
    res = await db.employees.update_many({"employee_id": {"$in": employee_ids}}, {"$set": updates})

    # Keep the linked user records in sync (department/entity_id only)
    if "department" in updates or "entity_id" in updates:
        emps = await db.employees.find({"employee_id": {"$in": employee_ids}}, {"_id": 0, "email": 1, "department": 1, "entity_id": 1}).to_list(5000)
        for e in emps:
            if e.get("email"):
                user_updates = {k: e[k] for k in ("department", "entity_id") if e.get(k)}
                if user_updates:
                    await db.users.update_one({"email": e["email"].lower()}, {"$set": user_updates})

    await log_audit(current_user, "bulk_remap", "employee", None,
                    f"Bulk-remapped {res.modified_count}/{len(employee_ids)} employees: {list(updates.keys())}")
    return {"matched": res.matched_count, "modified": res.modified_count, "employee_ids": employee_ids, "updates": updates}


@router.post("/data-integrity/employees/{employee_id}/repair")
async def repair_employee(employee_id: str, current_user: dict = Depends(get_current_user)):
    """One-click repair: activate the employee, create-or-link a User account,
    set sensible role+permissions, ensure department/entity_id sync.
    Returns the temp password ONLY when a brand-new user account was created."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    actions: List[str] = []
    updates: Dict[str, Any] = {}
    # 1. Activate
    if not emp.get("is_active"):
        updates["is_active"] = True
        actions.append("activated employee")

    email = (emp.get("email") or "").lower()
    if not email:
        raise HTTPException(status_code=400, detail="Employee has no email — cannot create login")

    user = await db.users.find_one({"email": email}, {"_id": 0})
    new_temp_password = None
    if not user:
        # create new user with a strong random temp password
        new_temp_password = __import__('secrets').token_urlsafe(9)
        user_id = f"user_{__import__('uuid').uuid4().hex[:12]}"
        new_user = {
            "user_id": user_id,
            "email": email,
            "name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
            "role": "employee",
            "entity_id": emp.get("entity_id", ""),
            "department": emp.get("department", ""),
            "employee_id": employee_id,
            "password_hash": hash_password(new_temp_password),
            "is_active": True,
            "is_approved": True,
            "approval_status": "approved",
            "must_change_password": True,
            "custom_permissions": [],
            "revoked_permissions": [],
            "created_at": _now_iso(),
            "created_by": current_user.get("user_id"),
        }
        await db.users.insert_one(new_user)
        updates["user_id"] = user_id
        actions.append("created new user account (temp password issued)")
    else:
        user_updates: Dict[str, Any] = {}
        if not user.get("is_active"):
            user_updates["is_active"] = True
            actions.append("activated user account")
        if not user.get("role"):
            user_updates["role"] = "employee"
            actions.append("set role=employee")
        if not user.get("is_approved"):
            user_updates["is_approved"] = True
            user_updates["approval_status"] = "approved"
            actions.append("marked approved")
        if user.get("employee_id") != employee_id:
            user_updates["employee_id"] = employee_id
            actions.append("linked user → employee")
        # sync department + entity_id (keep employee record as source of truth)
        if emp.get("department") and user.get("department") != emp.get("department"):
            user_updates["department"] = emp["department"]
        if emp.get("entity_id") and user.get("entity_id") != emp.get("entity_id"):
            user_updates["entity_id"] = emp["entity_id"]
        if user_updates:
            await db.users.update_one({"email": email}, {"$set": user_updates})
        if emp.get("user_id") != user["user_id"]:
            updates["user_id"] = user["user_id"]
            actions.append("linked employee → user")

    if updates:
        updates["updated_at"] = _now_iso()
        await db.employees.update_one({"employee_id": employee_id}, {"$set": updates})

    await log_audit(current_user, "repair", "employee", employee_id, "; ".join(actions) or "no changes needed")
    return {
        "message": "Repair complete" if actions else "No changes needed — record is healthy",
        "employee_id": employee_id,
        "actions": actions,
        "temp_password": new_temp_password,
        "login_email": email if new_temp_password else None,
    }


@router.post("/data-integrity/bulk-repair")
async def bulk_repair(request: Request, current_user: dict = Depends(get_current_user)):
    """Run the repair action on every employee with at least one issue."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    employee_ids = body.get("employee_ids") or []
    if not employee_ids:
        # auto-discover: all employees that currently have issues
        data = await list_with_audit(None, None, None, "any", current_user)
        employee_ids = [e["employee_id"] for e in data["employees"]]
    results = []
    for eid in employee_ids:
        try:
            r = await repair_employee(eid, current_user)
            results.append({"employee_id": eid, "ok": True, "actions": r.get("actions"), "temp_password": r.get("temp_password")})
        except HTTPException as e:
            results.append({"employee_id": eid, "ok": False, "error": e.detail})
    return {"total": len(results), "results": results}


@router.get("/data-integrity/orphan-users")
async def list_orphan_users(current_user: dict = Depends(get_current_user)):
    """Users that have no matching Employee record. Common cause: created via
    Admin Panel → Users without going through the Employees flow."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    users = await db.users.find({"is_active": True, "role": {"$nin": ["super_admin", "admin"]}}, {"_id": 0}).to_list(2000)
    emails = list({(u.get("email") or "").lower() for u in users})
    emps = await db.employees.find({"email": {"$in": emails}}, {"_id": 0, "email": 1}).to_list(5000)
    emp_emails = {(e.get("email") or "").lower() for e in emps}
    orphans = [u for u in users if (u.get("email") or "").lower() not in emp_emails]
    return {"total": len(orphans), "users": orphans}


@router.post("/data-integrity/users/{user_id}/promote-to-employee")
async def promote_user_to_employee(user_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Create an Employee record for an existing User (when only the login account was
    created via Admin Panel → Users). Body may include {department, designation,
    category, appointment_type, date_of_joining, entity_id} overrides."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    email = (user.get("email") or "").lower()
    if not email:
        raise HTTPException(status_code=400, detail="User has no email")
    existing = await db.employees.find_one({"email": email}, {"_id": 0, "employee_id": 1})
    if existing:
        await db.users.update_one({"user_id": user_id}, {"$set": {"employee_id": existing["employee_id"]}})
        return {"message": "User already had a matching employee; linked.", "employee_id": existing["employee_id"], "created": False}

    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    parts = (user.get("name") or "").strip().split()
    first_name = parts[0] if parts else "Staff"
    last_name = " ".join(parts[1:]) if len(parts) > 1 else "—"
    employee_id = f"EMP{__import__('uuid').uuid4().hex[:8].upper()}"
    employee_doc = {
        "employee_id": employee_id,
        "user_id": user_id,
        "entity_id": body.get("entity_id") or user.get("entity_id") or "",
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "phone": "",
        "category": body.get("category") or "Faculty",
        "department": body.get("department") or user.get("department") or "",
        "designation": body.get("designation") or (user.get("role") or "employee").title(),
        "date_of_joining": body.get("date_of_joining") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "appointment_type": body.get("appointment_type") or "Permanent",
        "salary_type": "breakdown",
        "consolidated_salary": 0,
        "basic_salary": 0,
        "gross_salary": 0,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": _now_iso(),
    }
    await db.employees.insert_one(employee_doc)
    # Seed leave balances
    try:
        from config import LEAVE_TYPES as _LT
        bals = [{"employee_id": employee_id, "leave_type": lt, "total": 0, "used": 0, "balance": 0} for lt in _LT]
        if bals:
            await db.leave_balances.insert_many(bals)
    except Exception:
        pass
    await db.users.update_one({"user_id": user_id}, {"$set": {"employee_id": employee_id}})
    await log_audit(current_user, "promote_user_to_employee", "employee", employee_id, f"Promoted user {email} → Employee {employee_id}")
    return {"message": f"Employee record created for {email}", "employee_id": employee_id, "created": True}


@router.get("/data-integrity/orphan-users/{user_id}/suggestions")
async def orphan_user_match_suggestions(user_id: str, current_user: dict = Depends(get_current_user)):
    """Find existing Employee records that LOOK like duplicates of this orphan user
    so the operator can choose to merge instead of delete. Matches on:
      - exact name (case-insensitive)
      - fuzzy first+last name match
      - email local-part (before the @)
      - phone number
    Returns the top 10 candidates sorted by match score.
    """
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    name = (user.get("name") or "").strip().lower()
    parts = name.split()
    first = parts[0] if parts else ""
    last = parts[-1] if len(parts) > 1 else ""
    email = (user.get("email") or "").lower()
    local = email.split("@")[0] if "@" in email else email
    phone = (user.get("phone") or "").strip()

    # Build a broad candidate set first
    candidates = await db.employees.find({"is_active": True}, {"_id": 0}).to_list(5000)

    def score(emp):
        s = 0
        en = f"{(emp.get('first_name') or '').lower()} {(emp.get('last_name') or '').lower()}".strip()
        if name and en == name:
            s += 100
        if first and (emp.get("first_name") or "").lower() == first:
            s += 40
        if last and (emp.get("last_name") or "").lower() == last:
            s += 40
        if local and local in (emp.get("email") or "").lower():
            s += 30
        if phone and emp.get("phone") and phone == emp.get("phone"):
            s += 50
        # Fuzzy: name appears inside emp name or vice versa
        if name and len(name) > 3 and (name in en or en in name):
            s += 20
        return s

    scored = [(score(e), e) for e in candidates]
    top = [e for sc, e in sorted(scored, key=lambda x: -x[0]) if sc > 0][:10]
    return {
        "user": {"user_id": user_id, "name": user.get("name"), "email": user.get("email"), "role": user.get("role")},
        "matches": [
            {
                "employee_id": e.get("employee_id"),
                "first_name": e.get("first_name"),
                "last_name": e.get("last_name"),
                "email": e.get("email"),
                "phone": e.get("phone"),
                "department": e.get("department"),
                "designation": e.get("designation"),
                "entity_id": e.get("entity_id"),
                "match_score": score(e),
            } for e in top
        ],
    }


@router.post("/data-integrity/orphan-users/{user_id}/merge-into/{employee_id}")
async def merge_orphan_into_employee(user_id: str, employee_id: str, current_user: dict = Depends(get_current_user)):
    """Merge an orphan user into an existing employee record. The user's login is
    re-pointed to the target employee_id; the orphan user account is then deleted
    (the existing employee's login is preserved). Use this when the same person has
    two accounts under different emails."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    orphan = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not orphan:
        raise HTTPException(status_code=404, detail="Orphan user not found")
    target = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not target:
        raise HTTPException(status_code=404, detail="Target employee not found")

    # Re-point any historical references from the orphan user_id to the target's user_id
    target_user = await db.users.find_one({"employee_id": employee_id}, {"_id": 0, "user_id": 1})
    target_user_id = target_user.get("user_id") if target_user else None

    moved_counts = {}
    if target_user_id:
        for coll, field in [
            ("attendance", "user_id"), ("leaves", "user_id"),
            ("documents", "user_id"), ("notifications", "user_id"),
            ("notice_reads", "user_id"),
        ]:
            try:
                r = await db[coll].update_many({field: user_id}, {"$set": {field: target_user_id}})
                moved_counts[coll] = r.modified_count
            except Exception:
                moved_counts[coll] = "skipped"

    # Delete the orphan user account
    await db.users.delete_one({"user_id": user_id})
    await log_audit(
        current_user, "merge_orphan_user", "user", user_id,
        f"Merged orphan {orphan.get('email')} into Employee {employee_id} ({target.get('first_name','')} {target.get('last_name','')})",
    )
    return {
        "merged": True,
        "orphan_user_id": user_id,
        "target_employee_id": employee_id,
        "moved_references": moved_counts,
    }


@router.delete("/data-integrity/orphan-users/{user_id}")
async def delete_orphan_user(user_id: str, current_user: dict = Depends(get_current_user)):
    """Hard-delete an orphan user account (no Employee record exists for them).
    Useful when the same person uses multiple email-based logins and one of them
    should be removed. Cascades to user_corrections, password_resets, etc."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    # Safety: refuse if an Employee actually exists with this user's email
    email = (user.get("email") or "").lower()
    if email:
        emp = await db.employees.find_one({"email": email}, {"_id": 0, "employee_id": 1})
        if emp:
            raise HTTPException(
                status_code=409,
                detail=f"This user is linked to Employee {emp['employee_id']}. Use the regular Employee delete flow, not orphan delete.",
            )
    # Wipe orphan account + its corrections/reset tokens
    await db.users.delete_one({"user_id": user_id})
    for coll in ("password_resets", "user_corrections", "user_sessions", "notifications"):
        try:
            await db[coll].delete_many({"user_id": user_id})
        except Exception:
            pass
    await log_audit(current_user, "delete_orphan_user", "user", user_id, f"Deleted orphan user {email or user_id}")
    return {"deleted": True, "user_id": user_id, "email": email}


@router.put("/data-integrity/orphan-users/{user_id}/change-department")
async def change_orphan_user_department(user_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Update the department on an orphan user's account. Body: {department: str}.
    Useful when the orphan should later be promoted-to-employee and you want to
    set their dept first."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    new_dept = (body.get("department") or "").strip()
    if not new_dept:
        raise HTTPException(status_code=400, detail="department is required")
    r = await db.users.update_one({"user_id": user_id}, {"$set": {"department": new_dept}})
    if r.matched_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    await log_audit(current_user, "update_orphan_department", "user", user_id, f"Set department={new_dept}")
    return {"updated": True, "user_id": user_id, "department": new_dept}


# ---------- helper: distinct values for filter dropdowns ----------

@router.get("/data-integrity/lookups")
async def lookups(current_user: dict = Depends(get_current_user)):
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="HR / Super Admin only")
    departments = [d for d in await db.employees.distinct("department") if d]
    categories = [c for c in await db.employees.distinct("category") if c]
    appointment_types = [t for t in await db.employees.distinct("appointment_type") if t]
    return {"departments": sorted(departments), "categories": sorted(categories), "appointment_types": sorted(appointment_types)}
