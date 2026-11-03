from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging
import pandas as pd
import io
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from helpers.lookup import find_employee_by_email
from helpers.entity_tree import get_descendant_entity_ids
from config import LEAVE_TYPES
from models import Employee, EmployeeCreate
from pydantic import BaseModel
from helpers.audit import log_audit
from helpers.names import full_name
from helpers.salary_master import compute_master_salary
from helpers.master_data import enforce_and_normalize, get_master_map
from helpers import objstore

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/employees/exits")
async def get_exit_records(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get employee exit records"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    exits = await db.employee_exits.find(query, {"_id": 0}).sort("created_at", -1).to_list(100)
    return exits



async def _assert_employee_in_scope(current_user: dict, employee_id: str):
    """Branch / institute admins (and HOD / principal / dean) can only mutate
    employees that fall inside their entity subtree. Super admin / admin / hr
    bypass this check — they manage everyone.

    Raises 403 if the target employee is outside the caller's scope.
    Raises 404 if the employee doesn't exist.
    """
    role = current_user.get("role")
    if role in ("super_admin", "admin", "hr"):
        return
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "entity_id": 1, "department": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    caller_entity = current_user.get("entity_id")
    if not caller_entity:
        raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
    if role == "branch_admin":
        allowed_ids = await get_descendant_entity_ids(caller_entity)
        if emp.get("entity_id") not in allowed_ids:
            raise HTTPException(status_code=403, detail="This employee is outside your institute/branch scope.")
    elif role in ("principal", "dean"):
        if emp.get("entity_id") != caller_entity:
            raise HTTPException(status_code=403, detail="This employee is outside your institute scope.")
    elif role == "hod":
        if emp.get("entity_id") != caller_entity:
            raise HTTPException(status_code=403, detail="This employee is outside your institute scope.")
        if emp.get("department") != current_user.get("department"):
            raise HTTPException(status_code=403, detail="This employee is outside your department scope.")


def parse_excel_date(value) -> Optional[str]:
    """Robustly parse a date from an Excel/CSV cell into ISO YYYY-MM-DD.
    Handles: pandas Timestamp / datetime, ISO strings, Indian DD-MM-YYYY,
    DD/MM/YYYY, DD.MM.YYYY, and serial numbers. Returns None for blanks/NaT."""
    import re
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass

    # pandas Timestamp / datetime
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%Y-%m-%d")
        except Exception:
            pass

    s = str(value).strip()
    if not s or s.lower() in ("nan", "nat", "none", "null"):
        return None

    # Already ISO?  "2024-01-15" or "2024-01-15 00:00:00"
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            return None

    # Indian format DD-MM-YYYY / DD/MM/YYYY / DD.MM.YYYY (preferred for HRMS data)
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        try:
            # If day > 12 we know it's DD-MM, otherwise prefer Indian DD-MM as default
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            # Fallback: maybe MM-DD-YYYY
            try:
                return datetime(y, d, mo).strftime("%Y-%m-%d")
            except ValueError:
                return None

    # Try pandas parser as last resort with dayfirst=True (Indian convention)
    try:
        ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
        if pd.notna(ts):
            return ts.strftime("%Y-%m-%d")
    except Exception:
        pass
    return None


# ==================== EMPLOYEE ENDPOINTS ====================

@router.post("/employees")
async def create_employee(emp_data: EmployeeCreate, current_user: dict = Depends(require_permission("employees.add"))):
    # Branch admin / principal / dean / hod can only create employees inside their entity scope
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr"):
        caller_entity = current_user.get("entity_id")
        target_entity = emp_data.entity_id or caller_entity
        if not caller_entity:
            raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
        if role == "branch_admin":
            allowed = await get_descendant_entity_ids(caller_entity)
            if target_entity not in allowed:
                raise HTTPException(status_code=403, detail="Cannot add employee to an institute/branch outside your scope.")
        else:  # principal / dean / hod — own entity only
            if target_entity != caller_entity:
                raise HTTPException(status_code=403, detail="Cannot add employee to an institute/branch outside your scope.")
        # Force the target entity so the caller can't spoof another scope
        emp_data.entity_id = target_entity

    emp = Employee(**emp_data.model_dump())
    emp_dict = emp.model_dump()
    emp_dict["created_at"] = emp_dict["created_at"].isoformat()
    emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
    # Normalize email to lowercase so login matching never breaks on case mismatch
    if emp_dict.get("email"):
        emp_dict["email"] = emp_dict["email"].strip().lower()

    # Enforce campus master data — Department / Designation / Category / Appointment Type
    # must come from the configured master list for this institute (when one exists).
    mv_updates, mv_errors = await enforce_and_normalize(emp_dict.get("entity_id") or "", emp_dict)
    if mv_errors:
        raise HTTPException(status_code=400, detail=" ".join(mv_errors))
    emp_dict.update(mv_updates)

    await db.employees.insert_one(emp_dict)

    # ---- Auto-create linked user account ----
    # When HR adds a new employee with an email, automatically create a matching
    # login account so the employee can immediately use the app. Without this,
    # users see "Your account is not linked to an employee profile" after their
    # first login because no user record exists at all.
    default_password = None
    auto_user_created = False
    auto_user_skipped_reason = None
    if emp_dict.get("email"):
        login_email = emp_dict["email"]
        existing_user = await db.users.find_one(
            {"email": {"$regex": f"^{login_email}$", "$options": "i"}},
            {"_id": 0}
        )
        if existing_user:
            # Link user_id to the new employee record
            await db.employees.update_one(
                {"employee_id": emp.employee_id},
                {"$set": {"user_id": existing_user["user_id"]}}
            )
            auto_user_skipped_reason = "user_already_exists"
        else:
            # Default password = first 4 chars of first_name (lowercase) + last 4 of employee_id
            first_name = (emp_dict.get("first_name") or "emp").strip()
            default_password = (first_name[:4].lower() + emp.employee_id[-4:]).replace(" ", "")
            if len(default_password) < 4:
                default_password = "emp" + emp.employee_id[-4:]
            user_id = f"user_{uuid.uuid4().hex[:12]}"
            await db.users.insert_one({
                "user_id": user_id,
                "email": login_email,
                "name": f"{emp_dict.get('first_name','')} {emp_dict.get('last_name','')}".strip(),
                "role": "employee",
                "entity_id": emp_dict.get("entity_id", ""),
                "department": emp_dict.get("department", ""),
                "password_hash": hash_password(default_password),
                "is_active": True,
                "is_approved": True,
                "approval_status": "approved",
                "must_change_password": True,
                "custom_permissions": [],
                "revoked_permissions": [],
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
            await db.employees.update_one(
                {"employee_id": emp.employee_id},
                {"$set": {"user_id": user_id}}
            )
            auto_user_created = True

    # Initialize leave balances — new staff start at ZERO for every leave type.
    # HR assigns the actual allotment later in Leave Policy > All Balances.
    leave_balances = []
    for leave_type in LEAVE_TYPES:
        balance = {
            "employee_id": emp.employee_id,
            "leave_type": leave_type,
            "total": 0,
            "used": 0,
            "balance": 0
        }
        leave_balances.append(balance)
    await db.leave_balances.insert_many(leave_balances)
    
    await log_audit(current_user, "create", "employee", emp.employee_id,
                    f"Created employee: {emp.first_name} {emp.last_name} ({emp.email}); auto_user_created={auto_user_created}")

    # Echo back the auto-credentials so HR sees them in the UI without an extra step
    result = dict(emp_dict)  # use the normalized email-storing dict, not the original Pydantic model
    # Strip Mongo-internal field if present
    result.pop("_id", None)
    if auto_user_created and default_password:
        result["auto_user_created"] = True
        result["default_password"] = default_password
        result["login_email"] = emp_dict["email"]
    elif auto_user_skipped_reason:
        result["auto_user_created"] = False
        result["auto_user_skipped_reason"] = auto_user_skipped_reason
    return result

@router.get("/employees")
async def get_employees(
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    category: Optional[str] = None,
    is_active: Optional[bool] = True,
    status: Optional[str] = None,
    include_descendants: bool = False,
    month: Optional[str] = None,
    current_user: dict = Depends(require_permission("employees.view"))
):
    query = {}
    user_role = current_user.get("role")
    
    # Role-based filtering
    if user_role == "hod":
        # HOD can only see their department employees
        user_dept = current_user.get("department")
        if user_dept:
            query["department"] = user_dept
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role in ["principal", "dean"]:
        # Principal sees all departments in their entity
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role == "branch_admin":
        # Branch admin sees their own entity AND all descendant branches
        if current_user.get("entity_id"):
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(current_user["entity_id"])
            query["entity_id"] = {"$in": ids}
    elif user_role not in ["super_admin", "admin"]:
        # Other roles see only their entity
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif entity_id:
        if include_descendants:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(entity_id)
            query["entity_id"] = {"$in": ids}
        else:
            query["entity_id"] = entity_id
    
    # Additional filters (only if not already restricted by role)
    if department and "department" not in query:
        query["department"] = department
    if category:
        query["category"] = category
    # `status` ('active' | 'inactive' | 'all') overrides is_active so HR can view exited /
    # deactivated staff directly in the directory.
    if status in ("active", "inactive", "all"):
        is_active = {"active": True, "inactive": False, "all": None}[status]
    leaver_month = None
    if is_active is not None:
        if month and is_active:
            # Payroll view: defer to a format-tolerant Python filter below so mid-month leavers
            # (whose leaving date may be DD-MM-YYYY / DD/MM/YYYY / a datetime) are still included.
            leaver_month = month
        else:
            query["is_active"] = is_active

    employees = await db.employees.find(query, {"_id": 0}).to_list(10000)
    if leaver_month:
        from routes.monthly_approval import _leaving_date
        ms = f"{leaver_month}-01"
        employees = [
            e for e in employees
            if e.get("is_active") is not False
            or (_leaving_date(e) and _leaving_date(e) >= ms)
        ]
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))
    return employees


# Fields that must never leave the server, and huge/binary blobs nobody wants in a sheet
_EXPORT_SKIP_FIELDS = {
    "_id", "password", "password_hash", "photo", "photo_base64", "photo_data",
    "face_descriptor", "descriptor", "face_snapshot", "documents_base64",
    "profile_picture", "profile_photo",
}

# Preferred column order — anything else found on the documents is appended after these
_EXPORT_FIELD_ORDER = [
    "employee_id", "first_name", "middle_name", "last_name", "email", "personal_email",
    "phone", "alternate_phone", "emergency_contact_name", "emergency_contact_phone",
    "date_of_birth", "gender", "blood_group", "marital_status", "nationality", "religion",
    "caste_category", "aadhaar_number", "pan_number", "passport_number",
    "address", "permanent_address", "city", "state", "pincode",
    "entity_id", "entity_name", "department", "designation", "category", "staff_type",
    "wing", "appointment_type", "employment_status", "date_of_joining", "date_of_confirmation",
    "probation_end_date", "date_of_leaving", "exit_reason", "reports_to", "display_order",
    "experience_years", "previous_experience", "highest_qualification", "specialization",
    "salary_type", "consolidated_salary", "pay", "agp", "gross_basic", "basic_salary",
    "da", "hra", "ta", "cla", "allowance", "special_allowance", "medical_allowance",
    "conveyance_allowance", "other_allowances", "gross_salary", "ctc",
    "pf_number", "pf_deduction", "esi_number", "esi_deduction", "professional_tax",
    "tds", "lic_deduction", "bus_charges", "staff_quarters", "electricity",
    "local_mart_deduction", "advance", "other_deductions",
    "bank_name", "bank_branch", "bank_account_number", "bank_ifsc", "uan_number",
    "leave_policy_id", "leave_policy_name", "late_check_in_after", "morning_half_day_after",
    "face_registered", "face_exempt", "face_exempt_reason", "face_match_tolerance",
    "biometric_id", "is_active", "created_at", "updated_at",
    "user_account_exists", "user_role", "user_is_active", "user_last_login",
    "user_must_change_password", "user_custom_permissions",
]


def _flatten_export_value(value):
    """Turn nested qualification/employment/document lists into readable cell text."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return " | ".join(f"{k}: {v}" for k, v in value.items() if v not in (None, "", []))
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append("; ".join(f"{k}={v}" for k, v in item.items() if v not in (None, "", [])))
            else:
                parts.append(str(item))
        return " || ".join(p for p in parts if p)
    return str(value)


@router.get("/employees/full-export")
async def full_export_employees(
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    category: Optional[str] = None,
    appointment_type: Optional[str] = None,
    status: str = "active",  # active | inactive | all
    include_descendants: bool = True,
    current_user: dict = Depends(get_current_user),
):
    """Complete employee master download — every stored field, one row per employee.
    HR / Admin / Super Admin only."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR / Admin / Super Admin can download the full employee master")

    query: Dict[str, Any] = {}
    if entity_id:
        if include_descendants:
            query["entity_id"] = {"$in": await get_descendant_entity_ids(entity_id)}
        else:
            query["entity_id"] = entity_id
    if department:
        query["department"] = department
    if category:
        query["category"] = category
    if appointment_type:
        query["appointment_type"] = appointment_type
    if status == "active":
        query["is_active"] = True
    elif status == "inactive":
        query["is_active"] = False

    employees = await db.employees.find(query, {"_id": 0}).to_list(10000)
    if not employees:
        raise HTTPException(status_code=404, detail="No employees found for the selected filters")

    entities = {e["entity_id"]: e.get("name") for e in
                await db.entities.find({}, {"_id": 0, "entity_id": 1, "name": 1}).to_list(2000)}
    policies = {p["policy_id"]: p.get("name") for p in
                await db.leave_policies.find({}, {"_id": 0, "policy_id": 1, "name": 1}).to_list(500)}
    users = await db.users.find(
        {}, {"_id": 0, "user_id": 1, "email": 1, "role": 1, "is_active": 1,
             "last_login": 1, "must_change_password": 1, "custom_permissions": 1}
    ).to_list(10000)
    users_by_id = {u.get("user_id"): u for u in users}
    users_by_email = {(u.get("email") or "").lower(): u for u in users}

    rows: List[Dict[str, Any]] = []
    for emp in employees:
        row = {k: v for k, v in emp.items() if k not in _EXPORT_SKIP_FIELDS}
        row["entity_name"] = entities.get(emp.get("entity_id"), "")
        row["leave_policy_name"] = policies.get(emp.get("leave_policy_id"), "")
        user = users_by_id.get(emp.get("user_id")) or users_by_email.get((emp.get("email") or "").lower())
        row["user_account_exists"] = "Yes" if user else "No"
        row["user_role"] = (user or {}).get("role", "")
        row["user_is_active"] = (user or {}).get("is_active", "")
        row["user_last_login"] = (user or {}).get("last_login", "")
        row["user_must_change_password"] = (user or {}).get("must_change_password", "")
        row["user_custom_permissions"] = len((user or {}).get("custom_permissions") or [])
        rows.append(row)

    rows.sort(key=lambda r: (
        r.get("display_order") if isinstance(r.get("display_order"), (int, float)) else 999999,
        (r.get("department") or "").lower(),
        (r.get("first_name") or "").lower(),
    ))

    present = set().union(*(set(r.keys()) for r in rows))
    ordered = [f for f in _EXPORT_FIELD_ORDER if f in present]
    extras = sorted(f for f in present if f not in _EXPORT_FIELD_ORDER)
    fields = ordered + extras
    headers = [f.replace("_", " ").title() for f in fields]
    data = [[_flatten_export_value(r.get(f)) for f in fields] for r in rows]

    await log_audit(current_user, "employee_full_export", "employees", None,
                    f"Downloaded full employee master ({len(rows)} employees, {len(fields)} fields)")

    from helpers.excel import rows_to_xlsx
    return rows_to_xlsx(
        "Employee Master", headers, data,
        f"employee_master_full_{datetime.now().strftime('%Y-%m-%d')}.xlsx",
    )



@router.put("/employees/reorder")
async def reorder_employees(body: dict, current_user: dict = Depends(require_permission("employees.edit"))):
    """Save a custom display sequence. Body: {"orders": [{"employee_id": "...", "display_order": 1}, ...]}
    This sequence drives the Employees list, attendance snapshot and salary statement ordering."""
    orders = body.get("orders") or []
    if not orders:
        raise HTTPException(status_code=400, detail="orders list is required")
    # Respect the sequence lock — must be explicitly unlocked before changing
    first_emp = await db.employees.find_one({"employee_id": orders[0].get("employee_id")}, {"_id": 0, "entity_id": 1})
    seq_entity = (first_emp or {}).get("entity_id")
    if seq_entity:
        lock = await db.employee_sequence_locks.find_one({"entity_id": seq_entity}, {"_id": 0})
        if lock and lock.get("locked"):
            raise HTTPException(status_code=409,
                                detail=f"Sequence is LOCKED (by {lock.get('locked_by_name')}). Unlock it first to rearrange.")
    updated = 0
    for o in orders:
        eid = o.get("employee_id")
        try:
            pos = int(o.get("display_order"))
        except (TypeError, ValueError):
            continue
        if not eid:
            continue
        r = await db.employees.update_one({"employee_id": eid}, {"$set": {"display_order": pos}})
        updated += r.modified_count
    await log_audit(current_user, "update", "employee", "bulk", f"Reordered {updated} employees")
    # Auto-lock the sequence after saving — protects against accidental changes
    if seq_entity:
        await db.employee_sequence_locks.update_one(
            {"entity_id": seq_entity},
            {"$set": {"entity_id": seq_entity, "locked": True,
                      "locked_by": current_user.get("user_id"), "locked_by_name": current_user.get("name"),
                      "locked_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True)
    return {"updated": updated, "locked": bool(seq_entity)}

# ==================== EDITABLE EMPLOYEE MASTER GRID ====================
#
# One spreadsheet-style table where HR can edit every master field, see the salary
# calculations update live (same formulas as payroll) and then Save & Lock.
# Two levels of lock: the whole table per institute, and a padlock per employee row.

# Fields the grid may write. employee_id / user_id / entity_id / photos stay out.
MASTER_NUMERIC = {
    "basic_salary", "gross_salary", "agp", "da", "hra", "cla", "hod_allowance",
    "special_allowance", "other_allowance", "consolidated_salary", "provident_fund",
    "esic", "profession_tax", "bus", "accommodation", "tds", "localmart",
    "other_deduction", "da_percentage", "experience_years", "api_score",
    "face_match_tolerance",
}
MASTER_INT = {"display_order"}
MASTER_BOOL = {
    "pf_applicable", "pt_applicable", "local_mart_applicable", "esic_applicable",
    "is_handicapped", "is_senior_citizen", "is_active",
}
MASTER_TEXT = {
    "first_name", "middle_name", "last_name", "email", "phone", "date_of_birth",
    "gender", "address", "aadhaar_number", "aadhar_number", "pan_number", "category",
    "department", "designation", "date_of_joining", "appointment_type", "pay_scale",
    "salary_type", "highest_qualification", "specialization", "ugc_approval_status",
    "aicte_approval_status", "bank_name", "bank_account", "ifsc_code", "reports_to",
    "emergency_contact", "blood_group", "late_check_in_after", "morning_half_day_after",
}
MASTER_EDITABLE = MASTER_NUMERIC | MASTER_INT | MASTER_BOOL | MASTER_TEXT
MASTER_SALARY_FIELDS = {
    "basic_salary", "pay_scale", "gross_salary", "agp", "da", "hra", "cla",
    "hod_allowance", "special_allowance", "other_allowance", "consolidated_salary",
    "provident_fund", "profession_tax", "bus", "accommodation", "tds", "localmart",
    "other_deduction", "esic", "da_percentage", "salary_type",
    "pf_applicable", "pt_applicable", "local_mart_applicable", "esic_applicable",
}


def _is_hr_role(current_user: dict) -> bool:
    return current_user.get("role") in ("super_admin", "admin", "hr", "branch_admin")


async def _master_lock(entity_id: str) -> dict:
    doc = await db.employee_master_locks.find_one({"entity_id": entity_id}, {"_id": 0})
    return doc or {"entity_id": entity_id, "locked": False}


async def _assert_master_unlocked(emp: dict, changes: dict):
    """Raise 409 when the row or the whole table is locked. `changes` may unlock a row."""
    if set(changes or {}) <= {"master_locked", "updated_at", "gross_salary"}:
        return
    if emp.get("master_locked"):
        raise HTTPException(
            status_code=409,
            detail=f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip()
                   + " is locked. Unlock that row before editing.")
    lock = await _master_lock(emp.get("entity_id") or "")
    if lock.get("locked"):
        raise HTTPException(
            status_code=409,
            detail="The employee master table is LOCKED"
                   + (f" by {lock.get('locked_by_name')}" if lock.get("locked_by_name") else "")
                   + ". Unlock it to make changes.")


def _coerce_master_value(field: str, value):
    if field in MASTER_BOOL:
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes", "y")
        return bool(value)
    if field in MASTER_INT:
        if value in (None, ""):
            return None
        return int(float(value))
    if field in MASTER_NUMERIC:
        if value in (None, ""):
            return 0.0
        return float(value)
    if value is None:
        return None
    return str(value).strip()


@router.get("/employees/master-grid")
async def get_master_grid(
    entity_id: Optional[str] = None,
    include_inactive: bool = False,
    current_user: dict = Depends(require_permission("employees.view")),
):
    """Every master field of every employee + the live salary calculation + lock state."""
    q = {}
    scope = entity_id or current_user.get("entity_id")
    if scope:
        ent_ids = await get_descendant_entity_ids(scope)
        q["entity_id"] = {"$in": ent_ids} if ent_ids else scope
    elif current_user.get("role") != "super_admin":
        raise HTTPException(status_code=400, detail="Select an institute / branch first")
    if not include_inactive:
        q["is_active"] = {"$ne": False}

    emps = await db.employees.find(q, {"_id": 0, "profile_picture": 0}).to_list(5000)
    emps.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))
    from routes.payroll import cla_cfg_map
    _cmap = await cla_cfg_map([e.get("entity_id") for e in emps])
    rows = [{**e, "calc": compute_master_salary(e, None, _cmap.get(e.get("entity_id")))} for e in emps]
    lock = await _master_lock(scope) if scope else {"locked": False}
    md = await get_master_map(scope) if scope else {}

    def _merge(key, existing):
        return sorted({*(md.get(key) or []), *existing})

    return {
        "entity_id": scope,
        "count": len(rows),
        "rows": rows,
        "lock": lock,
        "can_edit": await check_permission(current_user, "employees.edit"),
        "can_edit_salary": await check_permission(current_user, "employees.edit_salary"),
        "master_data": md,
        "options": {
            "categories": _merge("category", {e.get("category") for e in emps if e.get("category")}),
            "departments": _merge("department", {e.get("department") for e in emps if e.get("department")}),
            "designations": _merge("designation", {e.get("designation") for e in emps if e.get("designation")}),
            "appointment_types": _merge("appointment_type", {e.get("appointment_type") for e in emps if e.get("appointment_type")}),
            "pay_scales": _merge("pay_scale", {e.get("pay_scale") for e in emps if e.get("pay_scale")}),
            "qualifications": _merge("qualification", {e.get("highest_qualification") for e in emps if e.get("highest_qualification")}),
            "banks": _merge("bank", {e.get("bank_name") for e in emps if e.get("bank_name")}),
        },
    }


@router.post("/employees/master-grid/save")
async def save_master_grid(body: dict, current_user: dict = Depends(require_permission("employees.edit"))):
    """Save every edited cell in one request.

    Body: {"changes": [{"employee_id": "...", "fields": {...}}, ...], "lock_after": false}
    Only changed fields are sent. `gross_salary` is always recomputed from the saved
    values so the master never disagrees with payroll.
    """
    changes = body.get("changes") or []
    if not isinstance(changes, list) or not changes:
        raise HTTPException(status_code=400, detail="Nothing to save")
    can_salary = await check_permission(current_user, "employees.edit_salary")

    updated, failed, touched_entities = 0, [], set()
    for item in changes:
        emp_id = (item or {}).get("employee_id")
        fields = (item or {}).get("fields") or {}
        if not emp_id or not isinstance(fields, dict) or not fields:
            continue
        emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
        if not emp:
            failed.append({"employee_id": emp_id, "reason": "Employee not found"})
            continue
        try:
            await _assert_employee_in_scope(current_user, emp_id)
            await _assert_master_unlocked(emp, fields)
        except HTTPException as e:
            failed.append({"employee_id": emp_id, "name": full_name(emp), "reason": e.detail})
            continue

        payload, rejected = {}, []
        for k, v in fields.items():
            if k not in MASTER_EDITABLE:
                rejected.append(k)
                continue
            if k in MASTER_SALARY_FIELDS and not can_salary:
                rejected.append(k)
                continue
            try:
                payload[k] = _coerce_master_value(k, v)
            except (TypeError, ValueError):
                failed.append({"employee_id": emp_id, "name": full_name(emp),
                               "reason": f"{k}: '{v}' is not a valid value"})
                payload = {}
                break
        if not payload:
            if rejected and not any(f["employee_id"] == emp_id for f in failed):
                failed.append({"employee_id": emp_id, "name": full_name(emp),
                               "reason": f"Not allowed to edit: {', '.join(rejected)}"})
            continue

        # Enforce master data on any changed Department / Designation / Category /
        # Appointment Type — keeps every staff record consistent with the master lists.
        if any(k in payload for k in ("department", "designation", "category", "appointment_type")):
            mv_updates, mv_errors = await enforce_and_normalize(
                emp.get("entity_id") or "", {**emp, **payload})
            if mv_errors:
                failed.append({"employee_id": emp_id, "name": full_name(emp),
                               "reason": " ".join(mv_errors)})
                continue
            payload.update(mv_updates)

        if payload.get("email") and payload["email"] != emp.get("email"):
            clash = await db.employees.find_one(
                {"email": payload["email"], "employee_id": {"$ne": emp_id}}, {"_id": 0, "employee_id": 1})
            if clash:
                failed.append({"employee_id": emp_id, "name": full_name(emp),
                               "reason": f"Email {payload['email']} already belongs to another employee"})
                continue
            await db.users.update_one({"email": emp["email"]}, {"$set": {"email": payload["email"]}})

        merged = {**emp, **payload}
        from routes.payroll import get_cla_cfg
        payload["gross_salary"] = compute_master_salary(merged, None, await get_cla_cfg(merged.get("entity_id")))["gross_salary"]
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        await db.employees.update_one({"employee_id": emp_id}, {"$set": payload})
        updated += 1
        touched_entities.add(emp.get("entity_id"))
        diff = "; ".join(
            f"{k}: {emp.get(k)} → {v}" for k, v in payload.items()
            if k not in ("updated_at",) and emp.get(k) != v)
        await log_audit(current_user, "master_grid_update", "employee", emp_id,
                        f"{full_name(emp)} — {diff}" if diff else f"{full_name(emp)} — no change")

    if body.get("lock_after") and updated and not failed:
        for ent in touched_entities:
            if ent:
                await db.employee_master_locks.update_one(
                    {"entity_id": ent},
                    {"$set": {"entity_id": ent, "locked": True,
                              "locked_by": current_user.get("user_id"),
                              "locked_by_name": current_user.get("name"),
                              "locked_at": datetime.now(timezone.utc).isoformat()}},
                    upsert=True)
        await log_audit(current_user, "lock", "employee_master", ",".join(sorted(filter(None, touched_entities))),
                        "Employee master table locked after save")

    msg = f"{updated} employee(s) saved"
    if failed:
        msg += f", {len(failed)} could not be saved"
    if body.get("lock_after") and updated and not failed:
        msg += " and the table is now LOCKED"
    return {"message": msg, "updated": updated, "failed": failed,
            "locked": bool(body.get("lock_after") and updated and not failed)}


@router.get("/employees/master-lock")
async def get_master_lock(entity_id: str, current_user: dict = Depends(require_permission("employees.view"))):
    return await _master_lock(entity_id)


@router.post("/employees/master-lock")
async def set_master_lock(body: dict, current_user: dict = Depends(get_current_user)):
    """Lock / unlock the whole employee master table. Body: {entity_id, action: lock|unlock}"""
    if not _is_hr_role(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can lock the employee master")
    entity_id = body.get("entity_id")
    action = (body.get("action") or "lock").lower()
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")
    if action not in ("lock", "unlock"):
        raise HTTPException(status_code=400, detail="action must be 'lock' or 'unlock'")
    await db.employee_master_locks.update_one(
        {"entity_id": entity_id},
        {"$set": {"entity_id": entity_id, "locked": action == "lock",
                  "locked_by": current_user.get("user_id"),
                  "locked_by_name": current_user.get("name"),
                  "locked_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    await log_audit(current_user, action, "employee_master", entity_id,
                    f"Employee master table {action}ed for {entity_id}")
    return {"message": f"Employee master table {'LOCKED' if action == 'lock' else 'unlocked'}",
            "locked": action == "lock"}


@router.post("/employees/{employee_id}/row-lock")
async def set_employee_row_lock(employee_id: str, body: dict,
                                current_user: dict = Depends(get_current_user)):
    """Lock / unlock ONE employee's master record. Body: {locked: true|false}"""
    if not _is_hr_role(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can lock an employee record")
    await _assert_employee_in_scope(current_user, employee_id)
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    locked = bool(body.get("locked", True))
    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"master_locked": locked,
                  "master_locked_by": current_user.get("name") if locked else None,
                  "master_locked_at": datetime.now(timezone.utc).isoformat() if locked else None,
                  "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_audit(current_user, "row_lock" if locked else "row_unlock", "employee", employee_id,
                    f"{full_name(emp)} master record {'locked' if locked else 'unlocked'}")
    return {"message": f"{full_name(emp)} {'locked' if locked else 'unlocked'}", "locked": locked}


@router.get("/employees/{employee_id}")
async def get_employee(employee_id: str, current_user: dict = Depends(require_permission("employees.view"))):
    await _assert_employee_in_scope(current_user, employee_id)
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return emp

@router.put("/employees/{employee_id}")
async def update_employee(employee_id: str, emp_data: dict, current_user: dict = Depends(require_permission("employees.edit"))):
    await _assert_employee_in_scope(current_user, employee_id)
    existing = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Employee not found")
    await _assert_master_unlocked(existing, emp_data)
    # Check salary edit permission if ANY salary/deduction field is being modified
    salary_fields = [
        "basic_salary", "pay_scale", "gross_salary", "agp", "da", "hra", "cla",
        "hod_allowance", "special_allowance", "other_allowance", "consolidated_salary",
        "provident_fund", "profession_tax", "bus", "accommodation", "tds",
        "localmart", "other_deduction", "esic",
        "pf_applicable", "pt_applicable", "local_mart_applicable",
    ]
    # Attendance-override fields (late_check_in_after, morning_half_day_after) are non-salary — gated by employees.edit only
    if any(f in emp_data for f in salary_fields):
        if not await check_permission(current_user, "employees.edit_salary"):
            raise HTTPException(status_code=403, detail="Cannot modify salary fields")

    emp_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    from routes.payroll import get_cla_cfg
    _merged_emp = {**existing, **emp_data}
    emp_data["gross_salary"] = compute_master_salary(_merged_emp, None, await get_cla_cfg(_merged_emp.get("entity_id")))["gross_salary"]
    result = await db.employees.update_one({"employee_id": employee_id}, {"$set": emp_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    # Branch/entity move — keep the linked user account's entity in sync
    if "entity_id" in emp_data and emp and emp.get("email"):
        await db.users.update_one(
            {"email": emp["email"]},
            {"$set": {"entity_id": emp_data["entity_id"]}}
        )
    await log_audit(current_user, "update", "employee", employee_id, f"Updated employee fields: {list(emp_data.keys())}")
    return emp

@router.delete("/employees/{employee_id}")
async def delete_employee(employee_id: str, permanent: bool = False, current_user: dict = Depends(require_permission("employees.delete"))):
    await _assert_employee_in_scope(current_user, employee_id)
    if permanent and current_user.get("role") == "super_admin":
        # Permanent delete - remove from all collections
        emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
        if not emp:
            raise HTTPException(status_code=404, detail="Employee not found")
        await db.employees.delete_one({"employee_id": employee_id})
        # Also remove linked user account
        if emp.get("email"):
            await db.users.delete_one({"email": emp["email"], "role": "employee"})
        # Remove related records
        await db.attendance.delete_many({"employee_id": employee_id})
        await db.leave_requests.delete_many({"employee_id": employee_id})
        await db.face_registrations.delete_many({"employee_id": employee_id})
        await log_audit(current_user, "permanent_delete", "employee", employee_id, f"Permanently deleted employee {employee_id} and all related records")
        return {"message": "Employee permanently deleted"}
    else:
        result = await db.employees.update_one(
            {"employee_id": employee_id},
            {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
        )
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Employee not found")
        await log_audit(current_user, "deactivate", "employee", employee_id, f"Deactivated employee {employee_id}")
        return {"message": "Employee deactivated"}

# ==================== BULK EMPLOYEE UPLOAD ====================

@router.get("/employees/bulk-upload/template")
async def get_bulk_upload_template(current_user: dict = Depends(require_permission("employees.add"))):
    """Download Excel template for bulk employee upload.

    Includes a `branch_code` column so an institute admin can assign each row to
    a specific descendant branch. A "Branches" sheet is appended listing every
    branch under the caller's scope (entity_id + name + code) — copy the `code`
    into the `branch_code` column of each row. Leave blank to use the caller's
    own scope (the institute itself).
    """
    template_data = {
        'first_name': ['John', 'Jane'],
        'middle_name': ['Kumar', 'Rani'],
        'last_name': ['Doe', 'Smith'],
        'email': ['john.doe@sgi.edu', 'jane.smith@sgi.edu'],
        'phone': ['9876543210', '9876543211'],
        'gender': ['Male', 'Female'],
        'date_of_birth': ['1990-01-15', '1992-05-20'],
        'category': ['Assistant Professor', 'Lecturer'],
        'department': ['Computer Science', 'Electronics'],
        'designation': ['Assistant Professor', 'Senior Lecturer'],
        'date_of_joining': ['2023-01-01', '2023-06-15'],
        'appointment_type': ['Permanent', 'Contract'],
        'branch_code': ['', ''],                       # ← NEW: copy from "Branches" sheet
        'salary_type': ['breakdown', 'consolidated'],
        'consolidated_salary': [0, 75000],
        'gross_salary': [120000, 90000],
        'basic_salary': [80000, 60000],
        'agp': [7000, 6000],
        'da': [12000, 9000],
        'hra': [10000, 8000],
        'cla': [3000, 2000],
        'other_allowance': [8000, 5000],
        'provident_fund': [9600, 7200],
        'profession_tax': [200, 200],
        'bus': [0, 500],
        'accommodation': [0, 0],
        'tds': [5000, 3000],
        'localmart': [0, 0],
        'other': [0, 0],
        'highest_qualification': ['M.Tech', 'M.Sc'],
        'experience_years': [5, 3],
        'address': ['123 Main St, City', '456 Oak Ave, Town'],
        'bank_name': ['SBI', 'HDFC'],
        'bank_account': ['1234567890', '0987654321'],
        'ifsc_code': ['SBIN0001234', 'HDFC0001234']
    }

    df = pd.DataFrame(template_data)

    # Build the list of branches available to this caller (super_admin/admin/hr see all,
    # branch_admin sees only their subtree).
    role = current_user.get("role")
    if role in ("super_admin", "admin", "hr"):
        branches_q = {}
    else:
        scope_root = current_user.get("entity_id")
        allowed = await get_descendant_entity_ids(scope_root) if scope_root else []
        branches_q = {"entity_id": {"$in": list(allowed)}}
    branches = await db.entities.find(
        branches_q, {"_id": 0, "entity_id": 1, "name": 1, "code": 1, "type": 1, "parent_entity_id": 1}
    ).sort("name", 1).to_list(500)

    branches_sheet = pd.DataFrame([
        {"branch_code": (b.get("code") or ""), "branch_name": b.get("name"),
         "type": b.get("type"), "entity_id": b.get("entity_id"),
         "parent_entity_id": b.get("parent_entity_id") or ""}
        for b in branches
    ])

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name='Employees', index=False)

        instructions = pd.DataFrame({
            'Field': list(template_data.keys()),
            'Required': ['Yes', 'No', 'Yes', 'Yes', 'No', 'No', 'No', 'Yes', 'Yes', 'Yes', 'Yes', 'Yes',
                         'No (defaults to your scope)',
                         'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No', 'No',
                         'No', 'No', 'No', 'No', 'No', 'No'],
            'Description': [
                'Employee first name', 'Middle name', 'Employee last name',
                'Valid email address (must be unique)', '10-digit phone number', 'Male/Female/Other',
                'Format: YYYY-MM-DD or DD-MM-YYYY', 'Professor/Associate Professor/Assistant Professor/Lecturer/etc.',
                'Department name (e.g., Computer Science)', 'Job designation', 'Format: YYYY-MM-DD or DD-MM-YYYY',
                'Permanent/Contract/Adhoc/Guest',
                'Copy "branch_code" from the Branches sheet to assign this employee to a specific branch. Leave blank to use your default scope.',
                'breakdown OR consolidated', 'For consolidated salary staff: flat monthly amount in INR',
                'Monthly gross salary in INR', 'Monthly basic salary in INR',
                'Academic Grade Pay', 'Dearness Allowance', 'House Rent Allowance',
                'City Living Allowance', 'Other allowances',
                'Provident Fund deduction', 'Professional Tax', 'Bus transport deduction',
                'Accommodation deduction', 'Tax Deducted at Source', 'Localmart deduction',
                'Other deductions',
                'PhD/M.Tech/M.Sc/MBA/B.Tech/etc.', 'Years of experience (number)',
                'Full address', 'Bank name', 'Bank account number', 'Bank IFSC code'
            ]
        })
        instructions.to_excel(writer, sheet_name='Instructions', index=False)
        branches_sheet.to_excel(writer, sheet_name='Branches', index=False)

    output.seek(0)
    return StreamingResponse(
        output,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename=employee_upload_template.xlsx'}
    )

@router.post("/employees/bulk-generate-credentials")
async def bulk_generate_credentials(
    entity_id: Optional[str] = None,
    only_missing: bool = True,
    current_user: dict = Depends(require_permission("employees.add")),
):
    """Generate login credentials (UID + password) for every employee in scope that does
    NOT already have a linked user account. Returns an Excel file with the new credentials
    so HR can hand them out manually.

    Args:
        entity_id: optional override scope. Defaults to caller's entity.
        only_missing: if True (default), skip employees that already have a user_id linked.
                      Set False to ALSO reset passwords for everyone in scope and download
                      the full sheet.
    """
    import secrets
    import string

    role = (current_user.get("role") or "").lower()
    if role not in ("super_admin", "admin", "hr", "institute_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can bulk-generate credentials")

    # Scope: which entity sub-tree are we working on?
    scope_entity = entity_id or current_user.get("entity_id")
    query: dict = {"is_active": {"$ne": False}}
    if role == "super_admin" and entity_id:
        ids = await get_descendant_entity_ids(entity_id)
        query["entity_id"] = {"$in": ids}
    elif role == "super_admin":
        pass  # no restriction
    else:
        if not scope_entity:
            raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
        ids = await get_descendant_entity_ids(scope_entity)
        query["entity_id"] = {"$in": ids}

    if only_missing:
        query["$or"] = [{"user_id": {"$exists": False}}, {"user_id": None}, {"user_id": ""}]

    employees = await db.employees.find(query, {"_id": 0}).to_list(20000)
    if not employees:
        msg = "No employees without login credentials found in your scope." if only_missing else "No employees found in your scope."
        raise HTTPException(status_code=404, detail=msg)

    import re as _re
    alphabet = string.ascii_letters + string.digits + "@#$%"
    rows = []
    created = 0
    reset = 0
    skipped_existing = 0
    skipped_no_email = 0
    errors = []

    for emp in employees:
        login_email = (emp.get("email") or "").strip().lower()
        if not login_email:
            skipped_no_email += 1
            continue
        try:
            # Generate a strong 10-char password
            new_password = ''.join(secrets.choice(alphabet) for _ in range(10))
            # Case-insensitive lookup — legacy users may have been stored with mixed case
            existing_user = await db.users.find_one(
                {"email": {"$regex": f"^{_re.escape(login_email)}$", "$options": "i"}},
                {"_id": 0}
            )
            if existing_user:
                if only_missing:
                    # SAFETY: only_missing must NEVER overwrite an existing account's password.
                    # If a users row already exists for this email, we only backfill the
                    # missing employees.user_id link (so future queries know they're linked)
                    # and skip password generation entirely.
                    if not emp.get("user_id"):
                        await db.employees.update_one(
                            {"employee_id": emp["employee_id"]},
                            {"$set": {"user_id": existing_user["user_id"]}},
                        )
                    skipped_existing += 1
                    continue
                # Force-reset mode (only_missing=False) — deliberate password reset
                await db.users.update_one(
                    {"user_id": existing_user["user_id"]},
                    {"$set": {
                        "password_hash": hash_password(new_password),
                        "must_change_password": True,
                        "is_active": True,
                        "is_approved": True,
                        "approval_status": "approved",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }},
                )
                await db.employees.update_one(
                    {"employee_id": emp["employee_id"]},
                    {"$set": {"user_id": existing_user["user_id"]}},
                )
                rows.append({
                    "Employee ID": emp["employee_id"],
                    "Name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                    "Department": emp.get("department", ""),
                    "Designation": emp.get("designation", ""),
                    "Email (Username)": login_email,
                    "Password": new_password,
                    "Action": "Password reset",
                })
                reset += 1
            else:
                new_user_id = f"user_{uuid.uuid4().hex[:12]}"
                await db.users.insert_one({
                    "user_id": new_user_id,
                    "email": login_email,
                    "name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                    "role": "employee",
                    "entity_id": emp.get("entity_id", ""),
                    "department": emp.get("department", ""),
                    "password_hash": hash_password(new_password),
                    "is_active": True,
                    "is_approved": True,
                    "approval_status": "approved",
                    "must_change_password": True,
                    "custom_permissions": [],
                    "revoked_permissions": [],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                })
                await db.employees.update_one(
                    {"employee_id": emp["employee_id"]},
                    {"$set": {"user_id": new_user_id}},
                )
                rows.append({
                    "Employee ID": emp["employee_id"],
                    "Name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                    "Department": emp.get("department", ""),
                    "Designation": emp.get("designation", ""),
                    "Email (Username)": login_email,
                    "Password": new_password,
                    "Action": "User created",
                })
                created += 1
        except Exception as e:
            errors.append({"employee_id": emp.get("employee_id"), "email": login_email, "error": str(e)})

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No credentials generated. Created={created}, Reset={reset}, "
                f"Skipped (existing account)={skipped_existing}, "
                f"Skipped (no email)={skipped_no_email}, Errors={len(errors)}."
            ),
        )

    # Build Excel response
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df = pd.DataFrame(rows)
        df.to_excel(writer, sheet_name="Credentials", index=False)
        # Auto-size columns
        ws = writer.book["Credentials"]
        for col_idx, col_name in enumerate(df.columns, start=1):
            max_len = max(len(str(col_name)), df[col_name].astype(str).str.len().max() if not df.empty else 0)
            ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = min(40, max_len + 2)

        # Summary sheet
        summary = pd.DataFrame([
            {"Metric": "Users Created", "Count": created},
            {"Metric": "Passwords Reset", "Count": reset},
            {"Metric": "Skipped (already has account)", "Count": skipped_existing},
            {"Metric": "Skipped (no email)", "Count": skipped_no_email},
            {"Metric": "Errors", "Count": len(errors)},
            {"Metric": "Generated By", "Count": current_user.get("email") or current_user.get("user_id")},
            {"Metric": "Generated At", "Count": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")},
        ])
        summary.to_excel(writer, sheet_name="Summary", index=False)

    output.seek(0)
    await log_audit(
        current_user, "bulk_generate_credentials", "employee", None,
        f"Generated credentials for {created} new users + {reset} resets "
        f"({skipped_existing} skipped existing, {skipped_no_email} skipped no-email, {len(errors)} errors)",
    )
    filename = f"employee_credentials_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Created": str(created),
            "X-Reset": str(reset),
            "X-Skipped-Existing": str(skipped_existing),
            "X-Skipped-No-Email": str(skipped_no_email),
            "X-Errors": str(len(errors)),
        },
    )


class ResetPasswordsRequest(BaseModel):
    employee_ids: List[str]
    inline: bool = False  # if True → return JSON payload with plaintext passwords instead of an Excel file


@router.post("/employees/reset-passwords")
async def reset_passwords(
    payload: ResetPasswordsRequest,
    current_user: dict = Depends(require_permission("employees.add")),
):
    """Reset (or create) login credentials for a specific set of employees.
    Always overwrites the existing password. Works for a single employee_id (as a
    one-item list) or many — same code path.

    - `inline=false` (default): returns an Excel file to distribute
    - `inline=true`: returns JSON with the plaintext passwords so the UI can
      display them + provide a Copy button (used for the single-employee flow)

    Scope: each employee_id is enforced against the caller's entity subtree via
    `_assert_employee_in_scope`. Any employee outside scope short-circuits with 403.
    """
    import secrets
    import string
    import re as _re

    role = (current_user.get("role") or "").lower()
    if role not in ("super_admin", "admin", "hr", "institute_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can reset passwords")

    if not payload.employee_ids:
        raise HTTPException(status_code=400, detail="At least one employee_id is required.")

    # Enforce scope for each requested employee
    for eid in payload.employee_ids:
        await _assert_employee_in_scope(current_user, eid)

    employees = await db.employees.find(
        {"employee_id": {"$in": payload.employee_ids}}, {"_id": 0}
    ).to_list(len(payload.employee_ids) + 10)
    if not employees:
        raise HTTPException(status_code=404, detail="No matching employees found.")

    alphabet = string.ascii_letters + string.digits + "@#$%"
    rows = []
    reset = 0
    created = 0
    skipped_no_email = 0
    errors = []

    for emp in employees:
        login_email = (emp.get("email") or "").strip().lower()
        if not login_email:
            skipped_no_email += 1
            continue
        try:
            new_password = ''.join(secrets.choice(alphabet) for _ in range(10))
            # Case-insensitive user lookup so mixed-case stored emails still resolve
            existing_user = await db.users.find_one(
                {"email": {"$regex": f"^{_re.escape(login_email)}$", "$options": "i"}},
                {"_id": 0}
            )
            action_label = "Password reset"
            if existing_user:
                update_result = await db.users.update_one(
                    {"user_id": existing_user["user_id"]},
                    {"$set": {
                        "password_hash": hash_password(new_password),
                        "must_change_password": True,
                        "is_active": True,
                        "is_approved": True,
                        "approval_status": "approved",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }},
                )
                if update_result.matched_count == 0:
                    errors.append({"employee_id": emp.get("employee_id"), "email": login_email, "error": "user update no-op"})
                    continue
                # Backfill dangling employees.user_id if missing
                if not emp.get("user_id"):
                    await db.employees.update_one(
                        {"employee_id": emp["employee_id"]},
                        {"$set": {"user_id": existing_user["user_id"]}},
                    )
                reset += 1
            else:
                new_user_id = f"user_{uuid.uuid4().hex[:12]}"
                await db.users.insert_one({
                    "user_id": new_user_id,
                    "email": login_email,
                    "name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                    "role": "employee",
                    "entity_id": emp.get("entity_id", ""),
                    "department": emp.get("department", ""),
                    "password_hash": hash_password(new_password),
                    "is_active": True,
                    "is_approved": True,
                    "approval_status": "approved",
                    "must_change_password": True,
                    "custom_permissions": [],
                    "revoked_permissions": [],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                })
                await db.employees.update_one(
                    {"employee_id": emp["employee_id"]},
                    {"$set": {"user_id": new_user_id}},
                )
                action_label = "User created"
                created += 1

            rows.append({
                "Employee ID": emp["employee_id"],
                "Name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                "Department": emp.get("department", ""),
                "Designation": emp.get("designation", ""),
                "Email (Username)": login_email,
                "Password": new_password,
                "Action": action_label,
            })
        except Exception as e:
            errors.append({"employee_id": emp.get("employee_id"), "email": login_email, "error": str(e)})

    if not rows:
        raise HTTPException(
            status_code=400,
            detail=(
                f"No passwords reset. Reset={reset}, Created={created}, "
                f"Skipped (no email)={skipped_no_email}, Errors={len(errors)}."
            ),
        )

    await log_audit(
        current_user, "reset_passwords", "employee", None,
        f"Reset passwords for {reset} users + {created} newly-created "
        f"({skipped_no_email} skipped no-email, {len(errors)} errors)",
    )

    # Inline JSON path — return plaintext passwords so the UI can display them
    if payload.inline:
        return {
            "reset": reset,
            "created": created,
            "skipped_no_email": skipped_no_email,
            "errors": errors,
            "credentials": [
                {
                    "employee_id": r["Employee ID"],
                    "name": r["Name"],
                    "email": r["Email (Username)"],
                    "password": r["Password"],
                    "action": r["Action"],
                }
                for r in rows
            ],
        }

    # Build Excel
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df = pd.DataFrame(rows)
        df.to_excel(writer, sheet_name="Credentials", index=False)
        ws = writer.book["Credentials"]
        for col_idx, col_name in enumerate(df.columns, start=1):
            max_len = max(len(str(col_name)), df[col_name].astype(str).str.len().max() if not df.empty else 0)
            ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = min(40, max_len + 2)

        summary = pd.DataFrame([
            {"Metric": "Passwords Reset", "Count": reset},
            {"Metric": "Users Created", "Count": created},
            {"Metric": "Skipped (no email)", "Count": skipped_no_email},
            {"Metric": "Errors", "Count": len(errors)},
            {"Metric": "Requested Count", "Count": len(payload.employee_ids)},
            {"Metric": "Generated By", "Count": current_user.get("email") or current_user.get("user_id")},
            {"Metric": "Generated At", "Count": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")},
        ])
        summary.to_excel(writer, sheet_name="Summary", index=False)

    output.seek(0)
    filename = f"password_reset_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Reset": str(reset),
            "X-Created": str(created),
            "X-Skipped-No-Email": str(skipped_no_email),
            "X-Errors": str(len(errors)),
        },
    )


@router.post("/employees/bulk-upload")
async def bulk_upload_employees(
    file: UploadFile = File(...),
    entity_id: Optional[str] = None,
    current_user: dict = Depends(require_permission("employees.add"))
):
    """Bulk upload employees from Excel file"""
    
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=400, detail="Please upload an Excel file (.xlsx or .xls)")
    
    # Determine entity_id
    upload_entity_id = entity_id or current_user.get("entity_id")
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr"):
        caller_entity = current_user.get("entity_id")
        if not caller_entity:
            raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch.")
        if role == "branch_admin":
            allowed = await get_descendant_entity_ids(caller_entity)
            if upload_entity_id not in allowed:
                raise HTTPException(status_code=403, detail="Cannot bulk-upload to an institute/branch outside your scope.")
        else:
            if upload_entity_id != caller_entity:
                raise HTTPException(status_code=403, detail="Cannot bulk-upload to an institute/branch outside your scope.")
    if not upload_entity_id:
        # Get first entity as default
        first_entity = await db.entities.find_one({}, {"_id": 0, "entity_id": 1})
        if first_entity:
            upload_entity_id = first_entity["entity_id"]
        else:
            raise HTTPException(status_code=400, detail="No entity found. Please specify entity_id.")
    
    try:
        # Read Excel file
        contents = await file.read()
        df = pd.read_excel(io.BytesIO(contents), sheet_name='Employees')

        # Validate required columns
        required_cols = ['first_name', 'last_name', 'email', 'category', 'department', 'designation', 'date_of_joining', 'appointment_type']
        missing_cols = [col for col in required_cols if col not in df.columns]
        if missing_cols:
            raise HTTPException(status_code=400, detail=f"Missing required columns: {', '.join(missing_cols)}")

        # Pre-resolve branch_code → entity_id so each row can pick its own branch.
        # Only branches inside the caller's scope are allowed; out-of-scope codes error the row.
        if role in ("super_admin", "admin", "hr"):
            allowed_ids_set = None  # None = no restriction
        else:
            allowed_ids_set = set(await get_descendant_entity_ids(current_user.get("entity_id")))
        branch_lookup_query = (
            {"entity_id": {"$in": list(allowed_ids_set)}} if allowed_ids_set is not None else {}
        )
        branch_docs = await db.entities.find(
            branch_lookup_query, {"_id": 0, "entity_id": 1, "code": 1, "name": 1}
        ).to_list(2000)
        code_to_entity = {(b.get("code") or "").strip().lower(): b["entity_id"] for b in branch_docs if b.get("code")}

        results = {
            "success": [],
            "errors": [],
            "total_rows": len(df)
        }

        for idx, row in df.iterrows():
            try:
                # Skip empty rows
                if pd.isna(row.get('email')):
                    continue

                # Resolve branch_code (if provided) into a target entity_id.
                # If empty/missing → use upload_entity_id (the caller's default scope).
                row_branch_code = row.get('branch_code')
                row_entity_id = upload_entity_id
                if pd.notna(row_branch_code) and str(row_branch_code).strip():
                    code_key = str(row_branch_code).strip().lower()
                    if code_key not in code_to_entity:
                        results["errors"].append({
                            "row": idx + 2,
                            "email": str(row.get('email', '')),
                            "error": f"Branch code '{row_branch_code}' not found in your scope. See the 'Branches' sheet for valid codes.",
                        })
                        continue
                    row_entity_id = code_to_entity[code_key]
                elif allowed_ids_set is not None and row_entity_id not in allowed_ids_set:
                    # Defensive: caller's default scope must still be inside allowed set
                    results["errors"].append({"row": idx + 2, "email": str(row.get('email', '')),
                                              "error": "Default scope is outside your allowed branches."})
                    continue

                # Check for duplicate email
                existing = await db.employees.find_one({"email": str(row['email']).strip()}, {"_id": 0})
                if existing:
                    results["errors"].append({
                        "row": idx + 2,
                        "email": str(row['email']),
                        "error": "Email already exists"
                    })
                    continue

                # Create employee
                emp_data = {
                    "entity_id": row_entity_id,
                    "first_name": str(row['first_name']).strip(),
                    "middle_name": str(row.get('middle_name', '')).strip() if pd.notna(row.get('middle_name')) else None,
                    "last_name": str(row['last_name']).strip(),
                    "email": str(row['email']).strip().lower(),
                    "phone": str(row.get('phone', '')).strip() if pd.notna(row.get('phone')) else None,
                    "gender": str(row.get('gender', '')).strip() if pd.notna(row.get('gender')) else None,
                    "date_of_birth": parse_excel_date(row.get('date_of_birth')),
                    "category": str(row['category']).strip(),
                    "department": str(row['department']).strip(),
                    "designation": str(row['designation']).strip(),
                    "date_of_joining": parse_excel_date(row['date_of_joining']) or str(row['date_of_joining']).split()[0],
                    "appointment_type": str(row['appointment_type']).strip(),
                    "salary_type": str(row.get('salary_type', 'breakdown')).strip().lower() if pd.notna(row.get('salary_type')) else "breakdown",
                    "consolidated_salary": float(row.get('consolidated_salary', 0)) if pd.notna(row.get('consolidated_salary')) else 0,
                    "basic_salary": float(row.get('basic_salary', 0)) if pd.notna(row.get('basic_salary')) else 0,
                    "gross_salary": float(row.get('gross_salary', 0)) if pd.notna(row.get('gross_salary')) else 0,
                    "agp": float(row.get('agp', 0)) if pd.notna(row.get('agp')) else 0,
                    "da": float(row.get('da', 0)) if pd.notna(row.get('da')) else 0,
                    "hra": float(row.get('hra', 0)) if pd.notna(row.get('hra')) else 0,
                    "cla": float(row.get('cla', 0)) if pd.notna(row.get('cla')) else 0,
                    "other_allowance": float(row.get('other_allowance', 0)) if pd.notna(row.get('other_allowance')) else 0,
                    "provident_fund": float(row.get('provident_fund', 0)) if pd.notna(row.get('provident_fund')) else 0,
                    "profession_tax": float(row.get('profession_tax', 0)) if pd.notna(row.get('profession_tax')) else 0,
                    "bus": float(row.get('bus', 0)) if pd.notna(row.get('bus')) else 0,
                    "accommodation": float(row.get('accommodation', 0)) if pd.notna(row.get('accommodation')) else 0,
                    "tds": float(row.get('tds', 0)) if pd.notna(row.get('tds')) else 0,
                    "localmart": float(row.get('localmart', 0)) if pd.notna(row.get('localmart')) else 0,
                    "other_deduction": float(row.get('other', 0)) if pd.notna(row.get('other')) else 0,
                    "highest_qualification": str(row.get('highest_qualification', '')).strip() if pd.notna(row.get('highest_qualification')) else None,
                    "experience_years": int(row.get('experience_years', 0)) if pd.notna(row.get('experience_years')) else 0,
                    "address": str(row.get('address', '')).strip() if pd.notna(row.get('address')) else None,
                    "bank_name": str(row.get('bank_name', '')).strip() if pd.notna(row.get('bank_name')) else None,
                    "bank_account": str(row.get('bank_account', '')).strip() if pd.notna(row.get('bank_account')) else None,
                    "ifsc_code": str(row.get('ifsc_code', '')).strip() if pd.notna(row.get('ifsc_code')) else None,
                }
                
                mv_updates, mv_errors = await enforce_and_normalize(row_entity_id, emp_data)
                if mv_errors:
                    results["errors"].append({"row": idx + 2, "email": str(row.get('email', '')),
                                              "error": " ".join(mv_errors)})
                    continue
                emp_data.update(mv_updates)

                emp = Employee(**emp_data)
                emp_dict = emp.model_dump()
                emp_dict["created_at"] = emp_dict["created_at"].isoformat()
                emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
                await db.employees.insert_one(emp_dict)
                
                # Initialize leave balances — new staff start at ZERO (HR assigns later)
                leave_balances = []
                for leave_type in LEAVE_TYPES:
                    balance = {
                        "employee_id": emp.employee_id,
                        "leave_type": leave_type,
                        "total": 0,
                        "used": 0,
                        "balance": 0
                    }
                    leave_balances.append(balance)
                await db.leave_balances.insert_many(leave_balances)
                
                results["success"].append({
                    "row": idx + 2,
                    "employee_id": emp.employee_id,
                    "name": f"{emp.first_name} {emp.last_name}",
                    "email": emp.email
                })
                
            except Exception as e:
                # Turn Pydantic ValidationError into a readable per-field message
                err_msg = str(e)
                try:
                    from pydantic import ValidationError
                    if isinstance(e, ValidationError):
                        parts = []
                        for err in e.errors()[:3]:  # First 3 issues per row keep the message compact
                            loc = ".".join(str(x) for x in err.get("loc", []))
                            parts.append(f"{loc}: {err.get('msg')}")
                        err_msg = "; ".join(parts) or err_msg
                except Exception:
                    pass
                # Add a friendly hint for common issues
                lower = err_msg.lower()
                if "duplicate key" in lower and "email" in lower:
                    err_msg = "Email already exists in the system"
                elif "date_of_joining" in lower and "invalid" in lower:
                    err_msg = "Invalid date_of_joining — use DD-MM-YYYY or YYYY-MM-DD format"
                elif "date_of_birth" in lower and "invalid" in lower:
                    err_msg = "Invalid date_of_birth — use DD-MM-YYYY or YYYY-MM-DD format"
                results["errors"].append({
                    "row": idx + 2,
                    "email": str(row.get('email', 'N/A')),
                    "error": err_msg,
                })
        
        await log_audit(current_user, "bulk_upload", "employee", None, f"Bulk uploaded {len(results['success'])} employees, {len(results['errors'])} errors")
        return {
            "message": f"Bulk upload completed. {len(results['success'])} employees added, {len(results['errors'])} errors.",
            "results": results
        }
        
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to process file: {str(e)}")


@router.post("/employees/bulk-correct-dates")
async def bulk_correct_employee_dates(
    file: UploadFile = File(...),
    current_user: dict = Depends(require_permission("employees.edit"))
):
    """Bulk correct date_of_birth / date_of_joining for existing employees.
    Excel must contain a unique key column ('email' or 'employee_id') and one or
    both of: date_of_birth, date_of_joining. Indian DD-MM-YYYY format supported."""
    if not file.filename.endswith(('.xlsx', '.xls', '.csv')):
        raise HTTPException(status_code=400, detail="Upload .xlsx / .xls / .csv file")
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can run bulk correction")

    contents = await file.read()
    try:
        if file.filename.endswith('.csv'):
            df = pd.read_csv(io.BytesIO(contents))
        else:
            df = pd.read_excel(io.BytesIO(contents))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {e}")

    cols = [c.strip().lower() for c in df.columns]
    df.columns = cols
    key_col = "employee_id" if "employee_id" in cols else ("email" if "email" in cols else None)
    if not key_col:
        raise HTTPException(status_code=400, detail="File must contain 'email' or 'employee_id' column")
    if not any(c in cols for c in ["date_of_birth", "dob", "date_of_joining", "doj"]):
        raise HTTPException(status_code=400, detail="File must contain date_of_birth and/or date_of_joining column")

    updated, skipped, errors = 0, 0, []
    for idx, row in df.iterrows():
        try:
            key_value = row.get(key_col)
            if pd.isna(key_value):
                continue
            query = {key_col: str(key_value).strip().lower() if key_col == "email" else str(key_value).strip()}
            existing = await db.employees.find_one(query, {"_id": 0, "employee_id": 1})
            if not existing:
                errors.append({"row": idx + 2, "key": str(key_value), "error": "Employee not found"})
                continue

            updates = {}
            dob_val = row.get("date_of_birth", row.get("dob"))
            if pd.notna(dob_val):
                parsed = parse_excel_date(dob_val)
                if parsed:
                    updates["date_of_birth"] = parsed
            doj_val = row.get("date_of_joining", row.get("doj"))
            if pd.notna(doj_val):
                parsed = parse_excel_date(doj_val)
                if parsed:
                    updates["date_of_joining"] = parsed
            if not updates:
                skipped += 1
                continue
            updates["updated_at"] = datetime.now(timezone.utc).isoformat()
            await db.employees.update_one({"employee_id": existing["employee_id"]}, {"$set": updates})
            updated += 1
        except Exception as e:
            errors.append({"row": idx + 2, "key": str(row.get(key_col, "")), "error": str(e)})

    await log_audit(current_user, "bulk_correct_dates", "employee", None,
                    f"Corrected dates for {updated} employees, {len(errors)} errors")
    return {"message": f"Updated {updated} records, skipped {skipped}, errors {len(errors)}",
            "updated": updated, "skipped": skipped, "errors": errors}


# ==================== EMPLOYEE PHOTO UPLOAD ====================

@router.post("/employees/{employee_id}/photo")
async def upload_employee_photo(employee_id: str, file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    """Upload employee profile photo - employees can upload their own"""
    user_role = current_user.get("role")
    if user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Can only upload your own photo")
    elif user_role not in ["hr", "admin", "super_admin", "finance", "principal", "hod"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    if file.content_type not in ["image/jpeg", "image/png", "image/webp"]:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG, WEBP images allowed")
    
    contents = await file.read()
    if len(contents) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size must be less than 2MB")

    ext = file.filename.split(".")[-1].lower() if "." in file.filename else "jpg"
    storage_path = f"{objstore.APP_NAME}/photos/employees/{employee_id}.{ext}"
    try:
        objstore.put_object(storage_path, contents, file.content_type)
    except Exception as e:
        logger.error(f"photo upload failed for {employee_id}: {e}")
        raise HTTPException(status_code=502, detail="Could not save the photo right now. Please try again.")

    photo_url = f"/api/employees/{employee_id}/photo"
    await db.employees.update_one({"employee_id": employee_id},
                                  {"$set": {"profile_picture": photo_url,
                                            "photo_storage_path": storage_path,
                                            "photo_content_type": file.content_type}})
    return {"message": "Photo uploaded", "photo_url": photo_url}

@router.get("/employees/{employee_id}/photo")
async def get_employee_photo(employee_id: str):
    """Get employee profile photo"""
    emp = await db.employees.find_one({"employee_id": employee_id},
                                      {"_id": 0, "photo_storage_path": 1, "photo_content_type": 1})
    path = (emp or {}).get("photo_storage_path")
    if path:
        try:
            data, ctype = objstore.get_object(path)
            return Response(content=data, media_type=(emp.get("photo_content_type") or ctype))
        except Exception as e:
            logger.error(f"photo fetch failed for {employee_id}: {e}")
    # Legacy photos captured before object storage (preview / pre-deploy pods)
    photos_dir = Path("uploads/photos")
    for ext in ["jpg", "jpeg", "png", "webp"]:
        filepath = photos_dir / f"{employee_id}.{ext}"
        if filepath.exists():
            media_type = f"image/{'jpeg' if ext in ['jpg','jpeg'] else ext}"
            return StreamingResponse(open(filepath, "rb"), media_type=media_type)
    raise HTTPException(status_code=404, detail="Photo not found")

@router.post("/users/me/photo")
async def upload_user_photo(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    """Upload photo for current user (works for all roles including those without employee records)"""
    if file.content_type not in ["image/jpeg", "image/png", "image/webp"]:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG, WEBP images allowed")

    contents = await file.read()
    if len(contents) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size must be less than 2MB")

    user_id = current_user.get("user_id")
    ext = file.filename.split(".")[-1].lower() if "." in file.filename else "jpg"
    storage_path = f"{objstore.APP_NAME}/photos/users/{user_id}.{ext}"
    try:
        objstore.put_object(storage_path, contents, file.content_type)
    except Exception as e:
        logger.error(f"user photo upload failed for {user_id}: {e}")
        raise HTTPException(status_code=502, detail="Could not save the photo right now. Please try again.")

    photo_url = f"/api/users/{user_id}/photo"
    await db.users.update_one({"user_id": user_id},
                              {"$set": {"profile_picture": photo_url,
                                        "photo_storage_path": storage_path,
                                        "photo_content_type": file.content_type}})

    # Mirror onto the linked employee record so both photo routes resolve
    emp = await find_employee_by_email(current_user.get("email"))
    if emp:
        emp_path = f"{objstore.APP_NAME}/photos/employees/{emp['employee_id']}.{ext}"
        try:
            objstore.put_object(emp_path, contents, file.content_type)
            await db.employees.update_one(
                {"employee_id": emp["employee_id"]},
                {"$set": {"profile_picture": f"/api/employees/{emp['employee_id']}/photo",
                          "photo_storage_path": emp_path,
                          "photo_content_type": file.content_type}})
        except Exception as e:
            logger.error(f"employee photo mirror failed for {emp['employee_id']}: {e}")

    return {"message": "Photo uploaded", "photo_url": photo_url}

@router.get("/users/{user_id}/photo")
async def get_user_photo(user_id: str):
    """Get user profile photo"""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "photo_storage_path": 1, "photo_content_type": 1})
    path = (user or {}).get("photo_storage_path")
    if path:
        try:
            data, ctype = objstore.get_object(path)
            return Response(content=data, media_type=(user.get("photo_content_type") or ctype))
        except Exception as e:
            logger.error(f"user photo fetch failed for {user_id}: {e}")
    photos_dir = Path("uploads/photos")
    for ext in ["jpg", "jpeg", "png", "webp"]:
        filepath = photos_dir / f"user_{user_id}.{ext}"
        if filepath.exists():
            media_type = f"image/{'jpeg' if ext in ['jpg','jpeg'] else ext}"
            return StreamingResponse(open(filepath, "rb"), media_type=media_type)
    raise HTTPException(status_code=404, detail="Photo not found")


# ==================== EMPLOYEE EXIT MANAGEMENT ====================

@router.post("/employees/{employee_id}/exit")
async def exit_employee(employee_id: str, exit_date: str, reason: str = "Resignation", remarks: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Exit/offboard an employee - HR only"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can exit employees")
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    exit_record = {
        "exit_id": f"exit_{uuid.uuid4().hex[:10]}",
        "employee_id": employee_id, "entity_id": emp.get("entity_id"),
        "exit_date": exit_date, "reason": reason, "remarks": remarks,
        "processed_by": current_user.get("user_id"),
        "relieving_letter_generated": False, "experience_letter_generated": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.employee_exits.insert_one(exit_record)
    await db.employees.update_one({"employee_id": employee_id}, {"$set": {"is_active": False, "exit_date": exit_date, "exit_reason": reason}})
    await db.users.update_one({"email": emp.get("email")}, {"$set": {"is_active": False}})
    exit_record.pop("_id", None)
    await log_audit(current_user, "exit", "employee", employee_id, f"Processed exit for employee {employee_id}: {reason}")
    return exit_record

@router.post("/employees/{employee_id}/reactivate")
async def reactivate_employee(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Re-activate a previously exited / deactivated employee — restores both the employee record
    and its linked login, and clears the exit fields so they return to the active directory."""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can reactivate employees")
    await _assert_employee_in_scope(current_user, employee_id)
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"is_active": True, "updated_at": datetime.now(timezone.utc).isoformat()},
         "$unset": {"exit_date": "", "date_of_leaving": "", "exit_reason": ""}},
    )
    if emp.get("email"):
        await db.users.update_one({"email": emp["email"]}, {"$set": {"is_active": True}})
    # Drop any recorded exit so they don't linger in the exits report
    await db.employee_exits.delete_many({"employee_id": employee_id})
    await log_audit(current_user, "reactivate", "employee", employee_id,
                    f"Reactivated employee {employee_id}")
    return {"message": "Employee reactivated", "employee_id": employee_id}


@router.get("/employees/{employee_id}/relieving-letter")
async def generate_relieving_letter(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Generate relieving letter PDF"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    entity = await db.entities.find_one({"entity_id": emp.get("entity_id")}, {"_id": 0}) or {}
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=50, bottomMargin=50)
    styles = getSampleStyleSheet()
    elements = []
    
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], alignment=1, fontSize=18, spaceAfter=10, textColor=colors.HexColor('#DC2626'))
    body_style = ParagraphStyle('Body', parent=styles['Normal'], fontSize=12, leading=18, spaceBefore=10)
    
    elements.append(Paragraph(entity.get('name', 'Sanjay Ghodawat Institute'), title_style))
    elements.append(Paragraph("RELIEVING LETTER", ParagraphStyle('Sub', alignment=1, fontSize=14, spaceAfter=30)))
    elements.append(Paragraph(f"Date: {datetime.now().strftime('%d %B %Y')}", body_style))
    elements.append(Paragraph(f"Ref: SGI/HR/RL/{datetime.now().strftime('%Y')}/{employee_id}", body_style))
    elements.append(Spacer(1, 20))
    
    name = f"{emp.get('first_name', '')} {emp.get('last_name', '')}"
    elements.append(Paragraph(f"To,<br/><b>{name}</b><br/>{emp.get('designation', '')}<br/>Department: {emp.get('department', '')}", body_style))
    elements.append(Spacer(1, 20))
    elements.append(Paragraph(f"Dear {name},", body_style))
    elements.append(Paragraph(
        f"This is to certify that <b>{name}</b> was employed with <b>{entity.get('name', 'SGI')}</b> "
        f"as <b>{emp.get('designation', '')}</b> in the <b>{emp.get('department', '')}</b> department "
        f"from <b>{emp.get('date_of_joining', 'N/A')}</b> to <b>{emp.get('exit_date', datetime.now().strftime('%Y-%m-%d'))}</b>.", body_style))
    elements.append(Paragraph(
        f"We confirm that {name} has been relieved from duties and all dues have been settled. "
        f"We wish all the best in future endeavors.", body_style))
    elements.append(Spacer(1, 50))
    elements.append(Paragraph("For " + entity.get('name', 'SGI'), body_style))
    elements.append(Spacer(1, 30))
    elements.append(Paragraph("_________________________", body_style))
    elements.append(Paragraph("Authorized Signatory (HR)", body_style))
    
    doc.build(elements)
    buffer.seek(0)
    await db.employee_exits.update_one({"employee_id": employee_id}, {"$set": {"relieving_letter_generated": True}})
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename=Relieving_Letter_{name.replace(' ','_')}.pdf"})

@router.get("/employees/{employee_id}/experience-letter")
async def generate_experience_letter(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Generate experience letter PDF"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    entity = await db.entities.find_one({"entity_id": emp.get("entity_id")}, {"_id": 0}) or {}
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=50, bottomMargin=50)
    styles = getSampleStyleSheet()
    elements = []
    
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], alignment=1, fontSize=18, spaceAfter=10, textColor=colors.HexColor('#DC2626'))
    body_style = ParagraphStyle('Body', parent=styles['Normal'], fontSize=12, leading=18, spaceBefore=10)
    
    elements.append(Paragraph(entity.get('name', 'Sanjay Ghodawat Institute'), title_style))
    elements.append(Paragraph("EXPERIENCE CERTIFICATE", ParagraphStyle('Sub', alignment=1, fontSize=14, spaceAfter=30)))
    elements.append(Paragraph(f"Date: {datetime.now().strftime('%d %B %Y')}", body_style))
    elements.append(Paragraph(f"Ref: SGI/HR/EXP/{datetime.now().strftime('%Y')}/{employee_id}", body_style))
    elements.append(Spacer(1, 20))
    elements.append(Paragraph("TO WHOM IT MAY CONCERN", ParagraphStyle('ToWhom', alignment=1, fontSize=12, spaceAfter=20)))
    
    name = f"{emp.get('first_name', '')} {emp.get('last_name', '')}"
    join_date = emp.get('date_of_joining', 'N/A')
    exit_date = emp.get('exit_date', datetime.now().strftime('%Y-%m-%d'))
    
    elements.append(Paragraph(
        f"This is to certify that <b>{name}</b> has worked with <b>{entity.get('name', 'SGI')}</b> "
        f"as <b>{emp.get('designation', '')}</b> in the <b>{emp.get('department', '')}</b> department "
        f"from <b>{join_date}</b> to <b>{exit_date}</b>.", body_style))
    
    exp = emp.get('experience_years', 0)
    elements.append(Paragraph(
        f"During the tenure of <b>{exp} year(s)</b>, {name} has demonstrated excellent professional skills "
        f"and was found to be sincere, hardworking, and dedicated. The conduct and character has been satisfactory.", body_style))
    elements.append(Paragraph(
        f"We wish {name} all the best in future professional pursuits.", body_style))
    elements.append(Spacer(1, 50))
    elements.append(Paragraph("For " + entity.get('name', 'SGI'), body_style))
    elements.append(Spacer(1, 30))
    elements.append(Paragraph("_________________________", body_style))
    elements.append(Paragraph("Authorized Signatory (HR)", body_style))
    
    doc.build(elements)
    buffer.seek(0)
    await db.employee_exits.update_one({"employee_id": employee_id}, {"$set": {"experience_letter_generated": True}})
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename=Experience_Letter_{name.replace(' ','_')}.pdf"})



# ==================== EMPLOYEE SEQUENCE LOCK ====================

@router.get("/employee-sequence-lock")
async def get_sequence_lock(entity_id: str, current_user: dict = Depends(require_permission("employees.view"))):
    doc = await db.employee_sequence_locks.find_one({"entity_id": entity_id}, {"_id": 0})
    return doc or {"entity_id": entity_id, "locked": False}


@router.post("/employee-sequence-lock")
async def set_sequence_lock(body: dict, current_user: dict = Depends(get_current_user)):
    """Lock/unlock the employee display sequence. Body: {entity_id, action: 'lock'|'unlock'}"""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can lock or unlock the sequence")
    entity_id = body.get("entity_id")
    action = (body.get("action") or "lock").lower()
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")
    await db.employee_sequence_locks.update_one(
        {"entity_id": entity_id},
        {"$set": {"entity_id": entity_id, "locked": action == "lock",
                  "locked_by": current_user.get("user_id"), "locked_by_name": current_user.get("name"),
                  "locked_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    await log_audit(current_user, action, "employee_sequence", entity_id, f"Sequence {action}ed for {entity_id}")
    return {"message": f"Employee sequence {'LOCKED' if action == 'lock' else 'unlocked'}", "locked": action == "lock"}
