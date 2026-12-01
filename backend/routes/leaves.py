from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import asyncio
import re
import uuid
import logging
from helpers.email import send_email_notification, get_leave_email_html, get_approval_pending_email_html

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from helpers.lookup import find_employee_by_email
from routes.notifications import push_notification
from config import DEFAULT_LEAVE_APPROVAL_HIERARCHY, ALWAYS_AVAILABLE_LEAVE_TYPES

_ALWAYS_AVAILABLE_LOWER = {t.strip().lower() for t in ALWAYS_AVAILABLE_LEAVE_TYPES}
from models import (ApprovalHierarchy, ApprovalHierarchyCreate, ApprovalHierarchyUpdate,
                    ApprovalLevel, LeaveApprovalAction, LeaveRequest, LeaveRequestCreate)
from pydantic import BaseModel
from helpers.audit import log_audit
from helpers.names import full_name
from helpers import comp_off

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== APPROVAL HIERARCHY MANAGEMENT ====================

async def get_entity_approval_hierarchy(entity_id: str) -> dict:
    """Get the approval hierarchy for an entity, or return default if none exists"""
    hierarchy = await db.approval_hierarchies.find_one(
        {"entity_id": entity_id, "is_default": True, "is_active": True},
        {"_id": 0}
    )
    
    if hierarchy and hierarchy.get("levels"):
        # Convert to the format expected by leave approval logic
        result = {}
        for level in sorted(hierarchy["levels"], key=lambda x: x.get("order", 0)):
            result[level["level_id"]] = level.get("roles", [])
        return result, hierarchy
    
    # Return default hierarchy
    return DEFAULT_LEAVE_APPROVAL_HIERARCHY, None

TOP_APPROVER_ROLES = ("principal", "dean", "director")


async def _institute_scope(entity_id: str):
    """Institute head scope: the entity plus every branch under it, and every
    employee that belongs to them. Leave documents carry a denormalised
    entity_id that drifts when staff are moved between branches, so scoping is
    matched on EITHER the entity subtree OR the employee master — otherwise the
    Principal's list silently comes back empty."""
    from helpers.entity_tree import get_descendant_entity_ids
    entity_ids = await get_descendant_entity_ids(entity_id)
    emps = await db.employees.find(
        {"entity_id": {"$in": entity_ids}}, {"_id": 0, "employee_id": 1}
    ).to_list(20000)
    return entity_ids, [e["employee_id"] for e in emps if e.get("employee_id")]


async def _resolve_user_approval_level(current_user: dict):
    """Which approval level this user handles, per the entity's configured
    hierarchy (falls back to the campus default). Returns (level_id, status)."""
    hierarchy_config, _ = await get_entity_approval_hierarchy(current_user.get("entity_id"))
    role = current_user.get("role")
    for level_id in sorted(hierarchy_config.keys()):
        if role in (hierarchy_config.get(level_id) or []):
            status = "pending" if level_id == "L1" else f"pending_{level_id.lower()}"
            return level_id, status
    return None, None


async def _entity_has_active_approver(entity_id: str, roles: list) -> bool:
    """True when at least one active user with one of `roles` exists for this
    entity (or any of its ancestors — a Principal usually sits at institute level)."""
    roles = [r for r in (roles or []) if r != "super_admin"]
    if not roles:
        return False
    chain = [entity_id] if entity_id else []
    ent = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0, "ancestors": 1}) if entity_id else None
    if ent and ent.get("ancestors"):
        chain += [a for a in ent["ancestors"] if a]
    q = {"role": {"$in": roles}, "is_active": {"$ne": False}}
    if chain:
        q["entity_id"] = {"$in": chain}
    return await db.users.count_documents(q) > 0


async def _hod_department_names(current_user: dict) -> list:
    """All departments this user heads: own department string + every department
    whose hod_id points to them (supports one HOD over Degree + Diploma depts)."""
    names = set()
    if current_user.get("department"):
        names.add(current_user["department"])
    ids = [v for v in (current_user.get("user_id"), current_user.get("employee_id")) if v]
    if ids:
        docs = await db.departments.find({"hod_id": {"$in": ids}}, {"_id": 0, "name": 1}).to_list(100)
        for d in docs:
            if d.get("name"):
                names.add(d["name"])
    return list(names)


async def _leave_in_user_scope(leave: dict, current_user: dict) -> bool:
    """True when the leave belongs to the user's institute (entity subtree or the
    employee master). Super admin (or a user with no entity) is unrestricted."""
    if current_user.get("role") == "super_admin" or not current_user.get("entity_id"):
        return True
    ent_ids, emp_ids = await _institute_scope(current_user["entity_id"])
    return leave.get("entity_id") in ent_ids or leave.get("employee_id") in emp_ids


async def _level_has_approver(entity_id: str, roles: list, department: Optional[str]) -> bool:
    """Is there someone who can act at this level? HOD levels are scoped by the
    applicant's DEPARTMENT (not entity) because HODs are assigned per department;
    all other roles fall back to the entity/ancestor check."""
    roles = [r for r in (roles or []) if r != "super_admin"]
    if not roles:
        return False
    if "hod" in roles and department:
        d = await db.departments.find_one(
            {"name": department, "hod_id": {"$nin": [None, ""]}}, {"_id": 0, "hod_id": 1})
        if d:
            return True
        u = await db.users.find_one(
            {"role": "hod", "is_active": {"$ne": False}, "department": department}, {"_id": 0})
        if u:
            return True
        roles = [r for r in roles if r != "hod"]
        if not roles:
            return False
    return await _entity_has_active_approver(entity_id, roles)


# ==================== LEAVE BALANCE LEDGER HELPERS ====================
# Single source of truth for moving days in/out of db.leave_balances so that an
# approval, an HR edit, a bulk update and a delete can never drift apart.

def leave_paid_days(leave: dict) -> float:
    """Days that actually consume balance: paid_days when a partial approval was
    recorded, else days, else total_days, else derived from the date range."""
    for key in ("paid_days", "days", "total_days"):
        v = leave.get(key)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    try:
        s = datetime.strptime((leave.get("start_date") or "")[:10], "%Y-%m-%d")
        e = datetime.strptime((leave.get("end_date") or "")[:10], "%Y-%m-%d")
        return float((e - s).days + 1)
    except Exception:
        return 0.0


def leave_true_total(leave: dict) -> float:
    """The FULL size of the leave request, ignoring any paid/unpaid split already
    recorded. Used to resolve how many days a partial approval should pay."""
    for key in ("total_days", "days"):
        v = leave.get(key)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    try:
        s = datetime.strptime((leave.get("start_date") or "")[:10], "%Y-%m-%d")
        e = datetime.strptime((leave.get("end_date") or "")[:10], "%Y-%m-%d")
        return float((e - s).days + 1)
    except Exception:
        return 0.0


def norm_type(t: str) -> str:
    """Normalised leave-type key: case and whitespace insensitive."""
    return re.sub(r"\s+", " ", (t or "")).strip().lower()


async def _find_balance_doc(employee_id: str, leave_type: str) -> Optional[dict]:
    """Exact match first, then a case/space-insensitive match so a label like
    'casual leave' vs 'Casual Leave' still hits the same row."""
    doc = await db.leave_balances.find_one({"employee_id": employee_id, "leave_type": leave_type}, {"_id": 0})
    if doc:
        return doc
    wanted = re.sub(r"\s+", " ", (leave_type or "")).strip().lower()
    if not wanted:
        return None
    for d in await db.leave_balances.find({"employee_id": employee_id}, {"_id": 0}).to_list(100):
        if re.sub(r"\s+", " ", (d.get("leave_type") or "")).strip().lower() == wanted:
            return d
    return None


async def _policy_quota(employee_id: str, leave_type: str) -> Optional[float]:
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "leave_policy_id": 1})
    pid = (emp or {}).get("leave_policy_id")
    if not pid:
        return None
    pol = await db.leave_policies.find_one({"policy_id": pid}, {"_id": 0, "leave_quotas": 1})
    q = (pol or {}).get("leave_quotas", {}).get(leave_type)
    try:
        return float(q) if q is not None else None
    except (TypeError, ValueError):
        return None


async def adjust_leave_balance(employee_id: str, leave_type: str, delta_days: float,
                               reason: str = "", leave_id: Optional[str] = None) -> dict:
    """Move `delta_days` of a leave type for an employee.
    delta > 0 consumes (used +, balance -), delta < 0 restores.
    Comp-off is delegated to the credit ledger. Creates the balance row when it is
    missing so an approval can never be silently lost."""
    delta = round(float(delta_days or 0), 2)
    if not employee_id or not leave_type or delta == 0:
        return {"applied": 0.0, "skipped": True}

    if comp_off.is_comp_off(leave_type):
        if delta > 0:
            allocated = await comp_off.consume(employee_id, leave_type, delta, leave_id or reason)
            return {"applied": float(allocated or 0), "comp_off": True}
        await comp_off.release(employee_id, leave_type, -delta, leave_id or reason)
        return {"applied": delta, "comp_off": True}

    doc = await _find_balance_doc(employee_id, leave_type)
    key_type = (doc or {}).get("leave_type") or leave_type
    used = round(max(float((doc or {}).get("used") or 0) + delta, 0), 2)
    if doc and doc.get("total") is not None:
        total = float(doc.get("total") or 0)
    else:
        quota = await _policy_quota(employee_id, leave_type)
        total = float(quota) if quota is not None else used
    set_doc = {"total": total, "used": used, "balance": round(max(total - used, 0), 2),
               "updated_at": datetime.now(timezone.utc).isoformat()}
    if not doc:
        set_doc["auto_created"] = True
        set_doc["auto_created_reason"] = reason or "created on leave approval"
        logger.warning(f"leave_balances row missing for {employee_id}/{leave_type} — created (total={total})")
    await db.leave_balances.update_one(
        {"employee_id": employee_id, "leave_type": key_type},
        {"$set": set_doc, "$setOnInsert": {"employee_id": employee_id, "leave_type": key_type}},
        upsert=True)
    return {"applied": delta, "total": total, "used": used, "balance": set_doc["balance"]}



@router.get("/approval-hierarchies")
async def get_approval_hierarchies(
    entity_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get approval hierarchies - all users can view, only super_admin can manage"""
    query = {"is_active": True}
    
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    hierarchies = await db.approval_hierarchies.find(query, {"_id": 0}).to_list(100)
    return hierarchies

@router.get("/approval-hierarchies/{hierarchy_id}")
async def get_approval_hierarchy(hierarchy_id: str, current_user: dict = Depends(get_current_user)):
    """Get a specific approval hierarchy"""
    hierarchy = await db.approval_hierarchies.find_one({"hierarchy_id": hierarchy_id}, {"_id": 0})
    if not hierarchy:
        raise HTTPException(status_code=404, detail="Approval hierarchy not found")
    return hierarchy

@router.get("/approval-hierarchies/entity/{entity_id}/active")
async def get_active_hierarchy_for_entity(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Get the active (default) approval hierarchy for an entity"""
    hierarchy = await db.approval_hierarchies.find_one(
        {"entity_id": entity_id, "is_default": True, "is_active": True},
        {"_id": 0}
    )
    
    if not hierarchy:
        # Return default hierarchy structure
        entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})
        return {
            "hierarchy_id": "default",
            "entity_id": entity_id,
            "name": "Default Approval Flow",
            "description": "Standard 3-level approval hierarchy",
            "is_default": True,
            "is_active": True,
            "levels": [
                {"level_id": "L1", "level_name": "Department Approval", "roles": ["hod"], "order": 1, "is_required": True, "description": "HOD reviews and approves"},
                {"level_id": "L2", "level_name": "Institution Approval", "roles": ["principal", "dean"], "order": 2, "is_required": True, "description": "Principal/Dean reviews"},
                {"level_id": "L3", "level_name": "HR Final Approval", "roles": ["hr", "admin"], "order": 3, "is_required": True, "description": "HR gives final approval"}
            ],
            "entity_name": entity.get("name") if entity else "Unknown"
        }
    
    return hierarchy

@router.post("/approval-hierarchies")
async def create_approval_hierarchy(
    data: ApprovalHierarchyCreate,
    current_user: dict = Depends(require_permission("settings.system"))
):
    """Create a new approval hierarchy - Super Admin only"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can create approval hierarchies")
    
    # If this is set as default, unset other defaults for this entity
    if data.is_default:
        await db.approval_hierarchies.update_many(
            {"entity_id": data.entity_id, "is_default": True},
            {"$set": {"is_default": False}}
        )
    
    # Create approval levels
    levels = []
    for level_data in data.levels:
        level = ApprovalLevel(
            level_id=level_data.get("level_id", f"L{level_data.get('order', 1)}"),
            level_name=level_data.get("level_name", f"Level {level_data.get('order', 1)}"),
            roles=level_data.get("roles", []),
            order=level_data.get("order", 1),
            is_required=level_data.get("is_required", True),
            description=level_data.get("description")
        )
        levels.append(level.model_dump())
    
    hierarchy = ApprovalHierarchy(
        entity_id=data.entity_id,
        name=data.name,
        description=data.description,
        levels=levels,
        is_default=data.is_default,
        created_by=current_user.get("user_id")
    )
    
    hierarchy_dict = hierarchy.model_dump()
    hierarchy_dict["created_at"] = hierarchy_dict["created_at"].isoformat()
    hierarchy_dict["updated_at"] = hierarchy_dict["updated_at"].isoformat()
    
    await db.approval_hierarchies.insert_one(hierarchy_dict)
    
    return hierarchy

@router.put("/approval-hierarchies/{hierarchy_id}")
async def update_approval_hierarchy(
    hierarchy_id: str,
    data: ApprovalHierarchyUpdate,
    current_user: dict = Depends(require_permission("settings.system"))
):
    """Update an approval hierarchy - Super Admin only"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can update approval hierarchies")
    
    hierarchy = await db.approval_hierarchies.find_one({"hierarchy_id": hierarchy_id}, {"_id": 0})
    if not hierarchy:
        raise HTTPException(status_code=404, detail="Approval hierarchy not found")
    
    update_data = {"updated_at": datetime.now(timezone.utc).isoformat()}
    
    if data.name is not None:
        update_data["name"] = data.name
    if data.description is not None:
        update_data["description"] = data.description
    if data.is_active is not None:
        update_data["is_active"] = data.is_active
    
    if data.is_default is not None:
        if data.is_default:
            # Unset other defaults for this entity
            await db.approval_hierarchies.update_many(
                {"entity_id": hierarchy["entity_id"], "is_default": True},
                {"$set": {"is_default": False}}
            )
        update_data["is_default"] = data.is_default
    
    if data.levels is not None:
        levels = []
        for level_data in data.levels:
            level = ApprovalLevel(
                level_id=level_data.get("level_id", f"L{level_data.get('order', 1)}"),
                level_name=level_data.get("level_name", f"Level {level_data.get('order', 1)}"),
                roles=level_data.get("roles", []),
                order=level_data.get("order", 1),
                is_required=level_data.get("is_required", True),
                description=level_data.get("description")
            )
            levels.append(level.model_dump())
        update_data["levels"] = levels
    
    await db.approval_hierarchies.update_one(
        {"hierarchy_id": hierarchy_id},
        {"$set": update_data}
    )
    
    updated = await db.approval_hierarchies.find_one({"hierarchy_id": hierarchy_id}, {"_id": 0})
    return updated

@router.delete("/approval-hierarchies/{hierarchy_id}")
async def delete_approval_hierarchy(
    hierarchy_id: str,
    current_user: dict = Depends(require_permission("settings.system"))
):
    """Delete (deactivate) an approval hierarchy - Super Admin only"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can delete approval hierarchies")
    
    result = await db.approval_hierarchies.update_one(
        {"hierarchy_id": hierarchy_id},
        {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Approval hierarchy not found")
    
    return {"message": "Approval hierarchy deactivated"}

@router.get("/available-roles")
async def get_available_roles_for_hierarchy(current_user: dict = Depends(get_current_user)):
    """Get list of roles available for approval hierarchy configuration"""
    roles = [
        {"code": "hod", "name": "Head of Department", "description": "Department-level approval"},
        {"code": "principal", "name": "Principal", "description": "Institution head approval"},
        {"code": "dean", "name": "Dean", "description": "Academic dean approval"},
        {"code": "hr", "name": "HR Manager", "description": "Human Resources approval"},
        {"code": "admin", "name": "Administrator", "description": "Admin approval"},
        {"code": "finance", "name": "Finance Manager", "description": "Finance approval"},
    ]
    return roles


# ==================== LEAVE ENDPOINTS WITH DYNAMIC HIERARCHY ====================

@router.post("/leaves")
async def create_leave_request(leave_data: LeaveRequestCreate, current_user: dict = Depends(require_permission("leaves.apply"))):
    # Get entity's approval hierarchy
    entity_id = leave_data.entity_id
    hierarchy_config, hierarchy = await get_entity_approval_hierarchy(entity_id)
    
    # Determine starting approval level — skip levels where the applicant is the
    # approver (self-approval) AND levels that have no one to act on them (e.g. a
    # department with no HOD) so a request never gets stuck with nobody able to act.
    user_role = current_user.get("role")
    first_level = None
    initial_status = "approved"

    # Build the ordered levels + roles (entity's custom hierarchy or campus default)
    if hierarchy and hierarchy.get("levels"):
        sorted_levels = sorted(hierarchy["levels"], key=lambda x: x.get("order", 0))
        _level_order = [l["level_id"] for l in sorted_levels]
        _level_roles = {l["level_id"]: l.get("roles", []) for l in sorted_levels}
    else:
        _level_order = ["L1", "L2", "L3"]
        _level_roles = dict(DEFAULT_LEAVE_APPROVAL_HIERARCHY)

    # Department of the applicant — used to decide whether an HOD step is staffed.
    _applicant_emp = await db.employees.find_one(
        {"employee_id": leave_data.employee_id}, {"_id": 0, "department": 1})
    _applicant_dept = (_applicant_emp or {}).get("department") or current_user.get("department")

    for _lid in _level_order:
        _roles = _level_roles.get(_lid, [])
        if user_role in _roles:
            continue  # skip the applicant's own level (no self-approval)
        # Only auto-skip a level that is an HOD-only step with no HOD for this
        # department (the concrete "dept has no HOD" stuck case). Every other level
        # is kept even if its approver lookup is uncertain — HR can clear it later.
        if _roles and all(r == "hod" for r in _roles):
            if not await _level_has_approver(entity_id, _roles, _applicant_dept):
                continue
        first_level = _lid
        initial_status = "pending" if _lid == "L1" else f"pending_{_lid.lower()}"
        break
    
    # Block duplicate / overlapping leave requests for the same employee & dates
    overlaps = await db.leave_requests.find({
        "employee_id": leave_data.employee_id,
        "status": {"$nin": ["rejected", "cancelled"]},
        "start_date": {"$lte": leave_data.end_date},
        "end_date": {"$gte": leave_data.start_date},
    }, {"_id": 0, "leave_type": 1, "start_date": 1, "end_date": 1, "status": 1,
        "half_day": 1, "half_day_session": 1}).to_list(20)
    for o in overlaps:
        # Allow morning + afternoon half-days on the same date
        if leave_data.half_day and o.get("half_day") and o.get("half_day_session") != leave_data.half_day_session:
            continue
        raise HTTPException(
            status_code=400,
            detail=(f"Duplicate request: a {o.get('leave_type')} request already exists for "
                    f"{o.get('start_date')} to {o.get('end_date')} (status: {o.get('status')}). "
                    f"Leave for the same day cannot be applied twice.")
        )

    leave = LeaveRequest(**leave_data.model_dump())
    leave.current_approval_level = first_level or "L1"
    leave.status = initial_status
    leave_dict = leave.model_dump()
    # Backfill employee name from the master if the client sent it blank
    if not (leave_dict.get("employee_name") or "").strip():
        emp_doc = await db.employees.find_one(
            {"employee_id": leave_dict.get("employee_id")},
            {"_id": 0, "first_name": 1, "middle_name": 1, "last_name": 1}
        )
        if emp_doc:
            leave_dict["employee_name"] = full_name(emp_doc)
    leave_dict["created_at"] = leave_dict["created_at"].isoformat()
    leave_dict["updated_at"] = leave_dict["updated_at"].isoformat()
    leave_dict["hierarchy_id"] = hierarchy["hierarchy_id"] if hierarchy else "default"
    leave_dict["status"] = initial_status
    leave_dict["applied_by_role"] = user_role
    await db.leave_requests.insert_one(leave_dict)
    
    skip_msg = ""
    if user_role in ["hod", "principal", "hr", "admin"]:
        skip_msg = f" (skipped self-approval, sent to higher authority)"
    await log_audit(current_user, "apply", "leave", leave.leave_id, f"Applied {leave_data.leave_type} leave ({leave_data.days} days){skip_msg}")
    
    # Return with correct status
    leave_dict.pop("_id", None)
    return leave_dict

@router.get("/leaves")
async def get_leave_requests(
    employee_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    leave_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    month: Optional[str] = None,
    status: Optional[str] = None,
    pending_approval: Optional[bool] = None,
    include_descendants: bool = False,
    current_user: dict = Depends(require_permission("leaves.view"))
):
    query = {}
    user_role = current_user.get("role")
    scope_locked = False  # True once a role branch has applied its own scope
    
    # Role-based filtering
    if user_role == "employee":
        # Employees only see their own leaves — match EVERY employee record linked to
        # them (email in any casing, across entities) plus the user-doc employee link
        emp_ids = set()
        e = (current_user.get("email") or "").strip().lower()
        if e:
            docs = await db.employees.find(
                {"email": {"$regex": f"^{re.escape(e)}$", "$options": "i"}},
                {"_id": 0, "employee_id": 1}
            ).to_list(20)
            emp_ids.update(d["employee_id"] for d in docs if d.get("employee_id"))
        if current_user.get("employee_id"):
            emp_ids.add(current_user["employee_id"])
        if emp_ids:
            query["employee_id"] = {"$in": list(emp_ids)}
        else:
            return []
    elif user_role == "hod":
        # HOD sees own leaves + all their department(s)' employees' leaves.
        # Match dept staff across the whole institute subtree (branches/wings) and
        # scope the leave list by employee_id ONLY — the leave document's entity_id
        # drifts when staff move, which previously hid otherwise-valid requests.
        hod_depts = await _hod_department_names(current_user)
        emp_ids = set()
        if hod_depts and current_user.get("entity_id"):
            from helpers.entity_tree import get_descendant_entity_ids
            ent_ids = await get_descendant_entity_ids(current_user["entity_id"])
            dept_employees = await db.employees.find(
                {"department": {"$in": hod_depts}, "entity_id": {"$in": ent_ids}},
                {"employee_id": 1, "_id": 0}
            ).to_list(5000)
            emp_ids.update(e["employee_id"] for e in dept_employees if e.get("employee_id"))
        own_emp = await find_employee_by_email(current_user.get("email"))
        if own_emp and own_emp.get("employee_id"):
            emp_ids.add(own_emp["employee_id"])
        if current_user.get("employee_id"):
            emp_ids.add(current_user["employee_id"])
        query["employee_id"] = {"$in": list(emp_ids)} if emp_ids else {"$in": []}
        scope_locked = True
    elif user_role in ["principal", "dean", "director"]:
        # Institute head: own institute + every branch under it, matched on the
        # entity subtree OR the employee master (guards against drifted entity_id
        # on older leave documents, which made the list look empty).
        if current_user.get("entity_id"):
            ent_ids, emp_ids = await _institute_scope(current_user["entity_id"])
            query["$or"] = [{"entity_id": {"$in": ent_ids}}, {"employee_id": {"$in": emp_ids}}]
            scope_locked = True
    elif user_role == "branch_admin":
        # Branch admin sees leaves across their entity + descendants
        if current_user.get("entity_id"):
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(current_user["entity_id"])
            query["entity_id"] = {"$in": ids}
    elif user_role == "hr":
        # HR sees all leaves across their institute (subtree). Match on the entity
        # subtree OR the employee master so drifted leave entity_ids never hide a
        # request (same guard the Principal uses).
        if current_user.get("entity_id"):
            ent_ids, emp_ids = await _institute_scope(current_user["entity_id"])
            query["$or"] = [{"entity_id": {"$in": ent_ids}}, {"employee_id": {"$in": emp_ids}}]
            scope_locked = True
    elif user_role not in ["super_admin", "admin"]:
        # Other roles see only their entity
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    
    # Additional filters
    if employee_id and "employee_id" not in query:
        query["employee_id"] = employee_id
    if user_role == "employee":
        # Employee is already scoped to their own employee_id — never entity-filter
        # (branch moves / stale entity would otherwise hide their applied leaves)
        query.pop("entity_id", None)
    elif entity_id and "entity_id" not in query and not scope_locked:
        if include_descendants:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(entity_id)
            query["entity_id"] = {"$in": ids}
        else:
            query["entity_id"] = entity_id
    elif current_user.get("entity_id") and "entity_id" not in query and user_role != "super_admin" and not scope_locked:
        query["entity_id"] = current_user["entity_id"]

    # Department filter — translate to employee_ids list (so we can union with existing $in if any)
    if department and user_role != "hod":  # HOD already scoped by dept
        dept_emp_query = {"department": department}
        if query.get("entity_id"):
            dept_emp_query["entity_id"] = query["entity_id"]
        dept_emps = await db.employees.find(dept_emp_query, {"employee_id": 1, "_id": 0}).to_list(5000)
        dept_emp_ids = [e["employee_id"] for e in dept_emps]
        if "employee_id" in query:
            existing = query["employee_id"]
            if isinstance(existing, dict) and "$in" in existing:
                query["employee_id"] = {"$in": list(set(existing["$in"]) & set(dept_emp_ids))}
            elif isinstance(existing, str):
                if existing not in dept_emp_ids:
                    return []
        else:
            query["employee_id"] = {"$in": dept_emp_ids}

    if leave_type:
        query["leave_type"] = leave_type
    if start_date and end_date:
        # Overlap match: leave.start_date <= filter.end_date AND leave.end_date >= filter.start_date
        query["start_date"] = {"$lte": end_date}
        query["end_date"] = {"$gte": start_date}
    elif month:
        # Default the tab to a single month so large histories stay fast; any leave
        # overlapping the month is included. Explicit start/end above takes priority.
        try:
            import calendar as _cal
            y, m = int(month[:4]), int(month[5:7])
            ld = _cal.monthrange(y, m)[1]
            query["start_date"] = {"$lte": f"{month}-{ld:02d}"}
            query["end_date"] = {"$gte": f"{month}-01"}
        except (ValueError, IndexError):
            pass
    if status:
        query["status"] = status
    
    # Filter for pending approval based on the user's level in THIS entity's
    # configured hierarchy (falls back to the campus default).
    if pending_approval:
        if user_role in ("super_admin", "admin"):
            # Super admin / admin aren't tied to a hierarchy level — show EVERY
            # outstanding request so one can always be found and cleared, even if
            # its approver role no longer exists (which otherwise hides it).
            query["status"] = {"$in": ["pending", "pending_l2", "pending_l3"]}
        else:
            level_id, level_status = await _resolve_user_approval_level(current_user)
            if level_id:
                query["current_approval_level"] = level_id
                query["status"] = level_status
            else:
                return []
    
    leaves = await db.leave_requests.find(query, {"_id": 0}).to_list(50000)
    # Newest applications first (benefits HOD/HR approval queues so fresh requests surface at
    # the top and reach HR without delay). Fall back to start_date when created_at is missing.
    leaves.sort(key=lambda l: (l.get("created_at") or l.get("applied_on") or l.get("start_date") or ""), reverse=True)
    # Backfill blank employee names (older records / clients that sent empty name)
    missing = [l for l in leaves if not (l.get("employee_name") or "").strip()]
    if missing:
        ids = list({l.get("employee_id") for l in missing if l.get("employee_id")})
        emps = await db.employees.find(
            {"employee_id": {"$in": ids}},
            {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1}
        ).to_list(len(ids) + 5)
        nm = {e["employee_id"]: full_name(e) for e in emps}
        for l in missing:
            name = nm.get(l.get("employee_id"))
            if name:
                l["employee_name"] = name
                await db.leave_requests.update_one({"leave_id": l["leave_id"]}, {"$set": {"employee_name": name}})
    return leaves


@router.put("/leaves/bulk-update")
async def bulk_update_leave_requests(request: Request, current_user: dict = Depends(get_current_user)):
    """Bulk update multiple leave records. HR / Super Admin only.
    Body: { "leave_ids": [...], "updates": { "status": "approved", "leave_type": "...", ... } }"""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can perform bulk leave updates")

    body = await request.json()
    leave_ids = body.get("leave_ids") or []
    raw_updates = body.get("updates") or {}
    if not leave_ids or not isinstance(leave_ids, list):
        raise HTTPException(status_code=400, detail="Provide leave_ids as a non-empty list")
    if not raw_updates or not isinstance(raw_updates, dict):
        raise HTTPException(status_code=400, detail="Provide updates as an object")

    allowed_fields = {"start_date", "end_date", "leave_type", "reason", "status",
                      "total_days", "days", "current_approval_level", "remarks"}
    updates = {k: v for k, v in raw_updates.items() if k in allowed_fields and v is not None and v != ""}
    if not updates:
        raise HTTPException(status_code=400, detail="No allowed editable fields provided")
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    updates["last_edited_by"] = current_user.get("user_id")

    before_map = {}
    if "status" in updates:
        for lv in await db.leave_requests.find({"leave_id": {"$in": leave_ids}}, {"_id": 0}).to_list(20000):
            before_map[lv["leave_id"]] = lv

    result = await db.leave_requests.update_many({"leave_id": {"$in": leave_ids}}, {"$set": updates})

    # Keep balances honest: only newly-approved records consume days, and records
    # moving OUT of approved give their days back. Prevents double deduction when
    # HR re-applies "approved" to rows that were already approved.
    new_status = updates.get("status")
    if new_status:
        for lv in before_map.values():
            was_approved = lv.get("status") == "approved"
            lt = updates.get("leave_type") or lv.get("leave_type")
            days = leave_paid_days({**lv, **{k: v for k, v in updates.items() if k in ("days", "total_days")}})
            try:
                if new_status == "approved" and not was_approved:
                    await adjust_leave_balance(lv["employee_id"], lt, days, f"bulk approve {lv['leave_id']}", leave_id=lv["leave_id"])
                elif new_status != "approved" and was_approved:
                    await adjust_leave_balance(lv["employee_id"], lv.get("leave_type"),
                                               -leave_paid_days(lv), f"bulk {new_status} {lv['leave_id']}",
                                               leave_id=lv["leave_id"])
            except Exception as e:
                logger.error(f"bulk balance adjust failed for {lv.get('leave_id')}: {e}")

    await log_audit(current_user, "leave_bulk_edit", "leave", None,
                    f"Bulk-updated {result.modified_count}/{len(leave_ids)} leave records: {list(updates.keys())}")
    return {"matched": result.matched_count, "modified": result.modified_count, "leave_ids": leave_ids}


@router.put("/leaves/{leave_id}")
async def update_leave_request(leave_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR / Super Admin can edit an existing leave record (correct dates, type, reason, status).
    Other roles cannot edit."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can edit existing leave records")

    body = await request.json()
    allowed_fields = {"start_date", "end_date", "leave_type", "reason", "status",
                      "total_days", "days", "current_approval_level", "remarks"}
    updates = {k: v for k, v in body.items() if k in allowed_fields}
    if not updates:
        raise HTTPException(status_code=400, detail="No editable fields provided")
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    updates["last_edited_by"] = current_user.get("user_id")

    before = await db.leave_requests.find_one({"leave_id": leave_id}, {"_id": 0})
    result = await db.leave_requests.update_one({"leave_id": leave_id}, {"$set": updates})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Leave record not found")

    # Keep the balance ledger honest when HR edits a record's status or day count
    # (applies to every leave type — comp-off goes through its credit ledger).
    if before:
        try:
            was_approved = before.get("status") == "approved"
            now_status = updates.get("status", before.get("status"))
            old_days = leave_paid_days(before)
            new_days = leave_paid_days({**before, **updates})
            emp_id = before["employee_id"]
            old_lt = before.get("leave_type")
            new_lt = updates.get("leave_type") or old_lt
            if was_approved and now_status != "approved":
                await adjust_leave_balance(emp_id, old_lt, -old_days, f"edit unapprove {leave_id}", leave_id=leave_id)
            elif not was_approved and now_status == "approved":
                await adjust_leave_balance(emp_id, new_lt, new_days, f"edit approve {leave_id}", leave_id=leave_id)
            elif was_approved and now_status == "approved":
                if new_lt != old_lt:
                    # Type changed on an approved record: move the days across
                    await adjust_leave_balance(emp_id, old_lt, -old_days, f"edit retype {leave_id}", leave_id=leave_id)
                    await adjust_leave_balance(emp_id, new_lt, new_days, f"edit retype {leave_id}", leave_id=leave_id)
                elif new_days != old_days:
                    await adjust_leave_balance(emp_id, new_lt, new_days - old_days, f"edit days {leave_id}", leave_id=leave_id)
        except Exception as e:
            logger.error(f"leave balance update failed for {leave_id}: {e}")

    await log_audit(current_user, "leave_edit", "leave", leave_id,
                    f"Edited leave record {leave_id}: {', '.join(updates.keys())}")
    leave = await db.leave_requests.find_one({"leave_id": leave_id}, {"_id": 0})
    return leave


@router.get("/leaves/analytics")
async def leave_analytics(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: dict = Depends(require_permission("leaves.view"))
):
    """Leave analytics — counts, breakdowns by department / leave type / month.
    Respects the same role scoping as /api/leaves."""
    user_role = current_user.get("role")
    query: Dict[str, Any] = {}

    # Apply scope per role (same logic as get_leave_requests)
    if user_role == "hod":
        dept_emps = await db.employees.find(
            {"department": current_user.get("department"), "entity_id": current_user.get("entity_id")},
            {"employee_id": 1, "_id": 0}
        ).to_list(5000)
        query["employee_id"] = {"$in": [e["employee_id"] for e in dept_emps]}
        query["entity_id"] = current_user.get("entity_id")
    elif user_role in ("principal", "dean", "director"):
        if current_user.get("entity_id"):
            ent_ids, emp_ids = await _institute_scope(current_user["entity_id"])
            query["$or"] = [{"entity_id": {"$in": ent_ids}}, {"employee_id": {"$in": emp_ids}}]
    elif user_role == "hr":
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp:
            return {"total": 0, "by_status": {}, "by_type": {}, "by_department": [], "by_month": [], "approved_days": 0}
        query["employee_id"] = emp["employee_id"]

    if entity_id and user_role == "super_admin":
        query["entity_id"] = entity_id
    if department and user_role != "hod":
        dept_emps = await db.employees.find({"department": department}, {"employee_id": 1, "_id": 0}).to_list(5000)
        dept_ids = [e["employee_id"] for e in dept_emps]
        if "employee_id" in query and isinstance(query["employee_id"], dict):
            query["employee_id"]["$in"] = list(set(query["employee_id"]["$in"]) & set(dept_ids))
        else:
            query["employee_id"] = {"$in": dept_ids}
    if start_date and end_date:
        query["start_date"] = {"$lte": end_date}
        query["end_date"] = {"$gte": start_date}

    # Per-staff filter — narrows to a single employee (must still satisfy role scope above)
    if employee_id:
        if "employee_id" in query and isinstance(query["employee_id"], dict):
            allowed_ids = set(query["employee_id"].get("$in", []))
            if employee_id in allowed_ids:
                query["employee_id"] = employee_id
            else:
                # requested employee outside scope — return empty
                return {"total": 0, "approved_days": 0, "by_status": {}, "by_type": {}, "by_department": [], "by_month": []}
        elif "employee_id" in query and isinstance(query["employee_id"], str):
            if query["employee_id"] != employee_id:
                return {"total": 0, "approved_days": 0, "by_status": {}, "by_type": {}, "by_department": [], "by_month": []}
        else:
            query["employee_id"] = employee_id

    leaves = await db.leave_requests.find(query, {"_id": 0}).to_list(10000)

    by_status: Dict[str, int] = {}
    by_type: Dict[str, int] = {}
    dept_counts: Dict[str, int] = {}
    month_counts: Dict[str, int] = {}
    approved_days = 0.0
    for lv in leaves:
        st = lv.get("status", "unknown")
        by_status[st] = by_status.get(st, 0) + 1
        lt = lv.get("leave_type", "unknown")
        by_type[lt] = by_type.get(lt, 0) + 1
        if lv.get("status") == "approved":
            approved_days += float(lv.get("total_days") or 0)
        # Month bucket from start_date "YYYY-MM-DD"
        sd = lv.get("start_date") or ""
        if len(sd) >= 7:
            month_counts[sd[:7]] = month_counts.get(sd[:7], 0) + 1

    # Resolve departments by joining employees
    emp_ids = list({lv.get("employee_id") for lv in leaves if lv.get("employee_id")})
    if emp_ids:
        emps = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0, "employee_id": 1, "department": 1}).to_list(10000)
        dept_map = {e["employee_id"]: (e.get("department") or "Unknown") for e in emps}
        for lv in leaves:
            d = dept_map.get(lv.get("employee_id"), "Unknown")
            dept_counts[d] = dept_counts.get(d, 0) + 1

    return {
        "total": len(leaves),
        "approved_days": round(approved_days, 1),
        "by_status": by_status,
        "by_type": by_type,
        "by_department": [{"department": k, "count": v} for k, v in sorted(dept_counts.items(), key=lambda x: -x[1])],
        "by_month": [{"month": k, "count": v} for k, v in sorted(month_counts.items())]
    }

@router.get("/leaves/my-approvals")
async def get_my_pending_approvals(current_user: dict = Depends(get_current_user)):
    """Leaves awaiting action. Central authorities (HR / admin / branch_admin) and
    super admin see EVERY outstanding request in their institute across all stages
    (waiting at HOD / HR / Principal) so nothing stays hidden or stuck. HOD and other
    level approvers keep a strict queue scoped to their own level / department."""
    user_role = current_user.get("role")
    CENTRAL_ROLES = ("hr", "admin", "branch_admin")
    ALL_PENDING = ["pending", "pending_l2", "pending_l3"]
    query = {}
    is_hod = user_role == "hod"

    # --- Scope ---
    if current_user.get("entity_id"):
        if user_role in TOP_APPROVER_ROLES or user_role in CENTRAL_ROLES:
            # Institute head / central authority: own institute + branches below it,
            # matched on entity subtree OR employee master (drifted entity_id on the
            # leave doc used to hide requests).
            ent_ids, emp_ids = await _institute_scope(current_user["entity_id"])
            query["$or"] = [{"entity_id": {"$in": ent_ids}}, {"employee_id": {"$in": emp_ids}}]
        elif not is_hod:
            # Custom per-level approver (not a HOD): keep the entity filter.
            query["entity_id"] = current_user["entity_id"]
        # A HOD is scoped by DEPARTMENT below (via the employee master). The leave's
        # own entity_id drifts when staff move between branches or after an approval
        # is reverted, so filtering on it here would silently hide valid requests.

    # --- Which requests ---
    if user_role in CENTRAL_ROLES or user_role == "super_admin":
        # See every outstanding request across all stages (super_admin with no
        # entity is intentionally unscoped → the whole campus).
        query["status"] = {"$in": ALL_PENDING}
    else:
        # Strict per-level queue (HOD, or a custom-hierarchy approver).
        level_id, level_status = await _resolve_user_approval_level(current_user)
        if not level_id:
            return []
        query["current_approval_level"] = level_id
        query["status"] = level_status
        if level_id == "L1" or is_hod:
            # HOD should only see their department(s)' leaves — may head multiple depts.
            hod_depts = await _hod_department_names(current_user)
            if hod_depts:
                emp_q = {"department": {"$in": hod_depts}}
                if current_user.get("entity_id"):
                    # Keep it within the HOD's own institute (reliable employee-master
                    # entity_id) so a same-named department elsewhere isn't exposed.
                    ent_ids, _ = await _institute_scope(current_user["entity_id"])
                    emp_q["entity_id"] = {"$in": ent_ids}
                dept_employees = await db.employees.find(
                    emp_q, {"employee_id": 1, "_id": 0}
                ).to_list(20000)
                query["employee_id"] = {"$in": [e["employee_id"] for e in dept_employees]}

    leaves = await db.leave_requests.find(query, {"_id": 0}).to_list(20000)
    # Backfill blank employee names for the approvals list
    missing = [l for l in leaves if not (l.get("employee_name") or "").strip()]
    if missing:
        ids = list({l.get("employee_id") for l in missing if l.get("employee_id")})
        emps = await db.employees.find({"employee_id": {"$in": ids}},
                                       {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1}).to_list(len(ids) + 5)
        nm = {e["employee_id"]: full_name(e) for e in emps}
        for l in missing:
            if nm.get(l.get("employee_id")):
                l["employee_name"] = nm[l["employee_id"]]
                await db.leave_requests.update_one({"leave_id": l["leave_id"]}, {"$set": {"employee_name": l["employee_name"]}})
    # Exclude own leave requests — no self-approval
    user_email = current_user.get("email", "")
    own_emp = await db.employees.find_one({"email": user_email}, {"_id": 0, "employee_id": 1})
    own_emp_id = own_emp["employee_id"] if own_emp else None
    if own_emp_id:
        leaves = [l for l in leaves if l.get("employee_id") != own_emp_id]
    return leaves

@router.put("/leaves/{leave_id}/action")
async def process_leave_action(leave_id: str, action: LeaveApprovalAction, current_user: dict = Depends(get_current_user)):
    """Process leave approval/rejection with dynamic hierarchy"""
    leave = await db.leave_requests.find_one({"leave_id": leave_id}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Leave request not found")
    
    user_role = current_user.get("role")
    current_level = leave.get("current_approval_level", "L1")
    entity_id = leave.get("entity_id")

    # The Principal / Director is a final authority. They can approve as-is, or
    # split the leave into paid / without-pay just like HR (the approval dialog now
    # offers the same Full / Partial / LWP choice to every approver). We only keep
    # the rejection-reason requirement here; the paid/unpaid split is honoured below
    # (and any split a previous approver recorded is carried forward).
    is_final_authority = user_role in TOP_APPROVER_ROLES
    if is_final_authority:
        if action.action == "reject" and not (action.comment or "").strip():
            raise HTTPException(status_code=400,
                                detail="Please specify the reason for rejection.")

    # Special provision (grant a lapsed comp-off as it is) — validate up front,
    # before any state change, and independently of the approval level.
    if action.special_provision:
        if not comp_off.is_comp_off(leave.get("leave_type")):
            raise HTTPException(status_code=400,
                                detail="The special provision applies to compensatory off only")
        if user_role not in ("hr", "super_admin"):
            raise HTTPException(status_code=403,
                                detail="Only HR or Super Admin can approve an expired comp-off under the special provision")
        if action.action != "approve":
            raise HTTPException(status_code=400,
                                detail="The special provision can only be used while approving")
    
    # Get the approval hierarchy for this entity
    hierarchy_config, hierarchy = await get_entity_approval_hierarchy(entity_id)
    
    # Build level order and next level mapping from hierarchy
    level_order = []
    level_roles = {}
    
    if hierarchy and hierarchy.get("levels"):
        sorted_levels = sorted(hierarchy["levels"], key=lambda x: x.get("order", 0))
        for level in sorted_levels:
            level_order.append(level["level_id"])
            level_roles[level["level_id"]] = level.get("roles", [])
    else:
        # Use default hierarchy
        level_order = ["L1", "L2", "L3"]
        level_roles = DEFAULT_LEAVE_APPROVAL_HIERARCHY
    
    # Determine if user can approve at this level
    can_approve = False
    next_level = None
    next_status = None
    
    current_level_roles = level_roles.get(current_level, [])
    
    if user_role in current_level_roles:
        # Check permission based on level
        level_num = current_level.replace("L", "")
        permission = f"leaves.approve_l{level_num}" if level_num.isdigit() else "leaves.approve_l1"
        
        if await check_permission(current_user, permission) or await check_permission(current_user, "leaves.view_all"):
            can_approve = True
            
            # Find next level
            try:
                current_index = level_order.index(current_level)
                if current_index < len(level_order) - 1:
                    next_level = level_order[current_index + 1]
                    next_status = f"pending_{next_level.lower()}"
                else:
                    next_level = None
                    next_status = "approved"
            except ValueError:
                next_status = "approved"
    
    # Super admin can approve at any level
    if user_role == "super_admin":
        can_approve = True
        next_status = "approved"
        next_level = None

    # CENTRAL AUTHORITY: HR / admin / branch_admin can clear a leave stuck at ANY
    # stage within their institute (e.g. a department with no HOD left it waiting at
    # L1). They act as the central approver — so approving is allowed regardless of
    # the leave's current level, as long as the leave is inside their scope.
    hr_central = user_role in ("hr", "admin", "branch_admin")
    if not can_approve and hr_central and action.action in ("approve", "reject"):
        if await _leave_in_user_scope(leave, current_user):
            can_approve = True

    # ORG POLICY: HR approval is final ONLY when there is no higher level with a real
    # approver. HR approval completes every step up to and including HR, then forwards
    # the request UP to the Principal when an active Principal/Dean/Director exists
    # (that step going missing is what emptied the Principal's approval queue).
    if can_approve and hr_central and action.action == "approve":
        # HR's own level in this entity's hierarchy, then the level directly above it.
        hr_level = next((lid for lid in level_order if user_role in level_roles.get(lid, [])), None)
        fwd = None
        if hr_level and hr_level in level_order:
            hr_idx = level_order.index(hr_level)
            if hr_idx + 1 < len(level_order):
                fwd = level_order[hr_idx + 1]
        if fwd and await _entity_has_active_approver(entity_id, level_roles.get(fwd, [])):
            next_status = f"pending_{fwd.lower()}"
            next_level = fwd
        else:
            next_status = "approved"
            next_level = None
    
    if not can_approve:
        raise HTTPException(status_code=403, detail=f"Cannot process this leave at {current_level} level. Required roles: {current_level_roles}")
    
    # Create approval history entry
    approval_entry = {
        "level": current_level,
        "level_name": next((l["level_name"] for l in (hierarchy.get("levels", []) if hierarchy else []) if l["level_id"] == current_level), current_level),
        "action": action.action,
        "user_id": current_user.get("user_id"),
        "user_name": current_user.get("name"),
        "role": user_role,
        "comment": action.comment,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
    
    if action.action == "approve":
        update_data = {
            "status": next_status,
            "current_approval_level": next_level if next_level else current_level,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "$push": {"approval_history": approval_entry}
        }

        # Resolve the paid / without-pay split for the WHOLE leave. Priority:
        #   1) an explicit choice in THIS action (LWP, or paid_days)
        #   2) a split a previous approver (e.g. HR) already recorded on the leave
        #   3) default — all days paid.
        # The split is persisted on EVERY approve step (even intermediate HOD/HR ones),
        # so it carries forward to the final approval instead of silently reverting to
        # "full" when the final authority signs off without re-entering it.
        true_total = leave_true_total(leave)
        prior_paid = leave.get("paid_days")
        if action.lwp:
            resolved_paid, resolved_lwp = 0.0, True
        elif action.paid_days is not None:
            resolved_paid, resolved_lwp = max(0.0, min(float(action.paid_days), true_total)), False
        elif leave.get("lwp"):
            resolved_paid, resolved_lwp = 0.0, True
        elif prior_paid is not None and (leave.get("partial_approval") or float(prior_paid) < true_total):
            resolved_paid, resolved_lwp = max(0.0, min(float(prior_paid), true_total)), False
        else:
            resolved_paid, resolved_lwp = true_total, False
        resolved_unpaid = round(true_total - resolved_paid, 1)
        update_data["paid_days"] = resolved_paid
        update_data["unpaid_days"] = resolved_unpaid
        update_data["lwp"] = resolved_lwp
        update_data["partial_approval"] = bool(resolved_unpaid > 0 and not resolved_lwp)

        if next_status == "approved":
            update_data["approved_by"] = current_user.get("user_id")
            total_days = true_total
            paid_days = resolved_paid
            unpaid_days = resolved_unpaid
            if resolved_lwp:
                approval_entry["comment"] = ((action.comment or "") +
                    f" [LEAVE WITHOUT PAY — {total_days} day(s) deducted from attendance / payable days, "
                    f"leave balance NOT deducted]").strip()
            elif unpaid_days > 0:
                approval_entry["comment"] = ((action.comment or "") +
                    f" [Approved {paid_days} day(s) paid, {unpaid_days} day(s) without pay]").strip()
            # Deduct only the PAID days from the leave balance
            if paid_days > 0:
                special = bool(action.special_provision)
                if special:
                    allocated = await comp_off.consume(leave["employee_id"], leave["leave_type"],
                                                       paid_days, leave_id, allow_expired=True)
                    update_data["special_provision"] = True
                    update_data["special_provision_by"] = current_user.get("name")
                    update_data["special_provision_at"] = datetime.now(timezone.utc).isoformat()
                    update_data["special_provision_remark"] = action.special_remark or ""
                    approval_entry["comment"] = ((approval_entry.get("comment") or "") +
                        f" [SPECIAL PROVISION: expired comp-off granted as it is"
                        f"{' — ' + action.special_remark if action.special_remark else ''}]").strip()
                    await log_audit(current_user, "special_provision", "leave", leave_id,
                                    f"Expired comp-off approved as-is for {leave['employee_id']}: "
                                    f"{allocated} day(s). Remark: {action.special_remark or '-'}")
                    await push_notification(
                        title="✅ Comp-Off approved under special provision",
                        message=f"Your {paid_days} comp-off day(s) from {leave.get('start_date')} were approved "
                                f"as it is by {current_user.get('name')}, even though the 1-month validity had passed.",
                        ntype="comp_off", employee_id=leave["employee_id"],
                        sender_name=current_user.get("name") or "HR")
                else:
                    if is_final_authority and comp_off.is_comp_off(leave["leave_type"]):
                        # Final authority approves as-is; lapsed credits are consumed
                        # without asking anything extra (HR already verified the case).
                        await comp_off.consume(leave["employee_id"], leave["leave_type"],
                                               paid_days, leave_id, allow_expired=True)
                    else:
                        if comp_off.is_comp_off(leave["leave_type"]):
                            available = comp_off.summarise(
                                await comp_off.credits_of(leave["employee_id"]))["available"]
                            if available + 0.001 < paid_days:
                                raise HTTPException(
                                    status_code=400,
                                    detail=f"Only {available} live comp-off day(s) available against {paid_days} requested. "
                                           f"Approve fewer days, or use the special provision if the validity has lapsed "
                                           f"(HR / Super Admin).")
                            await adjust_leave_balance(leave["employee_id"], leave["leave_type"], paid_days,
                                                       f"approval {leave_id}", leave_id=leave_id)
                        else:
                            # On-Duty / Medical / Casual etc. are approved by HR as PAID days.
                            # Deduct only what the balance actually holds so it can never go
                            # negative and `used` never exceeds the allotment. On-Duty / Medical
                            # with a 0 balance therefore deduct nothing yet still stay fully paid
                            # (the day counts as paid in attendance & payroll via paid_days).
                            lt_l = leave["leave_type"].strip().lower()
                            deduct = paid_days
                            if "duty" in lt_l:
                                # On-Duty / Duty = official work. HR approves it as PAID on
                                # physical evidence WITHOUT checking any balance, and it never
                                # consumes a leave quota (it is attendance-equivalent, unlimited).
                                deduct = 0
                            elif lt_l in _ALWAYS_AVAILABLE_LOWER:
                                bdoc = await _find_balance_doc(leave["employee_id"], leave["leave_type"])
                                avail = max(float((bdoc or {}).get("total") or 0)
                                            - float((bdoc or {}).get("used") or 0), 0)
                                deduct = min(paid_days, avail)
                            if deduct > 0:
                                await adjust_leave_balance(leave["employee_id"], leave["leave_type"], deduct,
                                                           f"approval {leave_id}", leave_id=leave_id)
    else:
        update_data = {
            "status": "rejected",
            "rejection_reason": action.comment,
            "approved_by": current_user.get("user_id"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "$push": {"approval_history": approval_entry}
        }
    
    # Handle the $push separately
    push_data = update_data.pop("$push", None)
    await db.leave_requests.update_one({"leave_id": leave_id}, {"$set": update_data})
    if push_data:
        await db.leave_requests.update_one({"leave_id": leave_id}, {"$push": push_data})
    
    # Send email notifications (async, non-blocking)
    try:
        # Get employee details
        employee = await db.employees.find_one({"employee_id": leave["employee_id"]}, {"_id": 0})
        if employee:
            emp_name = full_name(employee)
            emp_email = employee.get("email", "")
            
            # Notify employee about status change
            if action.action == "approve":
                if next_status == "approved":
                    # Final approval - notify employee
                    html = get_leave_email_html(
                        emp_name, leave["leave_type"], leave["start_date"], leave["end_date"],
                        leave["days"], "approved", current_user.get("name")
                    )
                    asyncio.create_task(send_email_notification(
                        emp_email, emp_name, f"Leave Approved - {leave['leave_type']}",
                        html, "leave_approved", leave_id
                    ))
                else:
                    # Notify next approver
                    next_approver_role = "principal" if next_level == "L2" else "hr"
                    next_approvers = await db.users.find(
                        {"role": next_approver_role, "entity_id": leave.get("entity_id"), "is_active": True},
                        {"_id": 0, "email": 1, "name": 1}
                    ).to_list(10)
                    
                    for approver in next_approvers:
                        html = get_approval_pending_email_html(
                            approver.get("name", "Approver"), emp_name, leave["leave_type"],
                            leave["start_date"], leave["end_date"], leave["days"],
                            leave.get("reason", "N/A"), f"L{int(next_level[1])}" if next_level else "Final"
                        )
                        asyncio.create_task(send_email_notification(
                            approver["email"], approver.get("name", "Approver"),
                            f"Action Required: Leave Approval Pending - {emp_name}",
                            html, "leave_pending_approval", leave_id
                        ))
            else:
                # Rejection notification
                html = get_leave_email_html(
                    emp_name, leave["leave_type"], leave["start_date"], leave["end_date"],
                    leave["days"], "rejected", current_user.get("name")
                )
                asyncio.create_task(send_email_notification(
                    emp_email, emp_name, f"Leave Rejected - {leave['leave_type']}",
                    html, "leave_rejected", leave_id
                ))
    except Exception as e:
        logger.error(f"Failed to send email notification: {str(e)}")
    
    # In-app bell notification to the employee
    try:
        if action.action == "approve" and next_status == "approved":
            extra = ""
            if update_data.get("lwp"):
                extra = " as LEAVE WITHOUT PAY (no leave balance deducted; the day is unpaid in that month's salary)"
            elif update_data.get("partial_approval"):
                extra = f" ({update_data.get('paid_days')} paid / {update_data.get('unpaid_days')} without pay)"
            await push_notification(
                title="✅ Leave Approved",
                message=f"Your {leave['leave_type']} ({leave['start_date']} to {leave['end_date']}, {leave['days']} day(s)) was approved by {current_user.get('name')}{extra}.",
                ntype="leave", employee_id=leave["employee_id"],
                sender_name=current_user.get("name") or "HR")
        elif action.action != "approve":
            reason = (action.comment or "").strip()
            await push_notification(
                title="❌ Leave Rejected",
                message=(f"Your {leave['leave_type']} ({leave['start_date']} to {leave['end_date']}) was rejected by "
                         f"{current_user.get('name')}. Reason: {reason or 'not specified'}. "
                         f"You may correct the details and apply again.").strip(),
                ntype="leave", employee_id=leave["employee_id"],
                sender_name=current_user.get("name") or "HR")
            # HR must also see a rejection so they can re-apply on the staff's behalf
            hr_users = await db.users.find(
                {"role": {"$in": ["hr", "admin"]}, "entity_id": leave.get("entity_id"), "is_active": {"$ne": False}},
                {"_id": 0, "user_id": 1}).to_list(20)
            for hr_u in hr_users:
                await push_notification(
                    title="❌ Leave rejected — re-apply if needed",
                    message=(f"{leave.get('employee_name') or leave['employee_id']}'s {leave['leave_type']} "
                             f"({leave['start_date']} to {leave['end_date']}) was rejected by {current_user.get('name')}. "
                             f"Reason: {reason or 'not specified'}."),
                    ntype="leave", user_id=hr_u["user_id"],
                    sender_name=current_user.get("name") or "Principal")
    except Exception as e:
        logger.error(f"In-app notification failed: {e}")

    await log_audit(current_user, f"leave_{action.action}", "leave", leave_id, f"Leave {action.action}d at {current_level} for employee {leave['employee_id']}")
    if action.action == "reject":
        msg = "Leave rejected"
    elif next_status == "approved":
        msg = "Leave approved (final)"
    else:
        stage = {"pending": "HOD", "pending_l2": "HR", "pending_l3": "Principal"}.get(next_status, next_status)
        msg = f"Leave approved — forwarded to {stage} for final approval"
    return {"message": msg}

@router.put("/leaves/{leave_id}/approve")
async def approve_leave(leave_id: str, current_user: dict = Depends(get_current_user)):
    """Legacy approve endpoint - redirects to action endpoint"""
    return await process_leave_action(leave_id, LeaveApprovalAction(action="approve"), current_user)

@router.put("/leaves/{leave_id}/reject")
async def reject_leave(leave_id: str, reason: str = "", current_user: dict = Depends(get_current_user)):
    """Legacy reject endpoint"""
    return await process_leave_action(leave_id, LeaveApprovalAction(action="reject", comment=reason), current_user)


@router.get("/leaves/recent-approvals")
async def recent_leave_approvals(date_from: str, date_to: str, current_user: dict = Depends(get_current_user)):
    """Super Admin: list leaves whose approval happened between date_from and date_to
    (inclusive, YYYY-MM-DD) — to find and undo mistaken approvals."""
    if (current_user.get("role") or "").strip().lower() != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can review recent approvals")
    out = []
    async for lv in db.leave_requests.find({"status": "approved"}, {"_id": 0}):
        approves = [h for h in (lv.get("approval_history") or [])
                    if (h.get("action") or "").lower() in ("approve", "approved")]
        if approves:
            last = approves[-1]
            ts, approver, arole = last.get("timestamp") or "", last.get("user_name") or "", last.get("role") or ""
        else:
            ts, approver, arole = (lv.get("updated_at") or ""), (lv.get("approved_by") or ""), ""
        day = (ts or "")[:10]
        if not day or day < date_from or day > date_to:
            continue
        out.append({
            "leave_id": lv.get("leave_id"),
            "employee_id": lv.get("employee_id"),
            "employee_name": lv.get("employee_name") or lv.get("employee_id"),
            "leave_type": lv.get("leave_type"),
            "start_date": lv.get("start_date"),
            "end_date": lv.get("end_date"),
            "days": lv.get("days"),
            "approved_by": approver,
            "approver_role": arole,
            "approved_at": ts,
        })
    out.sort(key=lambda x: x.get("approved_at") or "", reverse=True)
    return out


@router.put("/leaves/{leave_id}/revert")
async def revert_leave_approval(leave_id: str, current_user: dict = Depends(get_current_user)):
    """Super Admin: undo a (mistaken) approval. Restores any leave balance the approval
    consumed (comp-off is refunded via the ledger) and sends the request back to Pending
    so the correct approver can decide again. Full history is kept (adds a 'revert' entry)."""
    if (current_user.get("role") or "").strip().lower() != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can revert a leave approval")
    leave = await db.leave_requests.find_one({"leave_id": leave_id}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Leave request not found")
    status = (leave.get("status") or "").lower()
    if status not in ("approved", "pending_l2", "pending_l3"):
        raise HTTPException(status_code=400,
                            detail="Only an approved (or partly-approved) leave can be reverted to pending.")

    # Give back any leave balance the approval consumed (only a fully-approved leave had
    # its balance deducted; LWP days deducted nothing, so nothing is restored for them).
    if status == "approved":
        days = leave_paid_days(leave)
        if days and days > 0:
            await adjust_leave_balance(leave.get("employee_id"), leave.get("leave_type"), -days,
                                       f"revert approval {leave_id}", leave_id=leave_id)

    # Send it back to the first approval level, like a freshly applied leave.
    _, hierarchy = await get_entity_approval_hierarchy(leave.get("entity_id"))
    if hierarchy and hierarchy.get("levels"):
        first_level = sorted(hierarchy["levels"], key=lambda x: x.get("order", 0))[0]["level_id"]
    else:
        first_level = "L1"

    entry = {
        "level": leave.get("current_approval_level"),
        "action": "revert",
        "user_id": current_user.get("user_id"),
        "user_name": current_user.get("name"),
        "role": current_user.get("role"),
        "comment": "Approval reverted — sent back to pending",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    await db.leave_requests.update_one(
        {"leave_id": leave_id},
        {"$set": {"status": "pending", "current_approval_level": first_level,
                  "approved_by": None, "paid_days": None, "unpaid_days": None,
                  "lwp": False, "partial_approval": False, "rejection_reason": None,
                  "special_provision": False,
                  "updated_at": datetime.now(timezone.utc).isoformat()},
         "$push": {"approval_history": entry}})

    await log_audit(current_user, "leave_revert", "leave", leave_id,
                    f"Reverted approval of {leave.get('leave_type')} for {leave.get('employee_id')} — back to pending")
    try:
        await push_notification(
            title="↩️ Leave approval reverted",
            message=(f"Your {leave.get('leave_type')} ({leave.get('start_date')} to {leave.get('end_date')}) "
                     f"approval was reverted by {current_user.get('name')} and is pending review again."),
            ntype="leave", employee_id=leave.get("employee_id"),
            sender_name=current_user.get("name") or "Super Admin")
    except Exception as e:
        logger.error(f"revert notification failed: {e}")
    return {"message": "Approval reverted — leave is back to pending"}


def _normalize_balance(b: dict) -> dict:
    """Guarantee numeric used/total/balance so clients never render NaN."""
    b["total"] = float(b.get("total") or 0)
    b["used"] = float(b.get("used") or 0)
    b["balance"] = float(b["balance"]) if b.get("balance") is not None else max(b["total"] - b["used"], 0)
    return b


@router.post("/leaves/bulk-action")
async def bulk_leave_action(request: Request, current_user: dict = Depends(get_current_user)):
    """Approve or reject several pending leaves in one go (Approvals tab).
    Each leave still runs through the normal single-leave logic, so hierarchy,
    balance deduction and notifications behave exactly the same."""
    body = await request.json()
    leave_ids = [str(i) for i in (body.get("leave_ids") or []) if i]
    act = body.get("action")
    if act not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'")
    if not leave_ids:
        raise HTTPException(status_code=400, detail="Select at least one leave request")
    if len(leave_ids) > 200:
        raise HTTPException(status_code=400, detail="Please process at most 200 requests at a time")
    comment = (body.get("comment") or "").strip()
    if act == "reject" and not comment:
        raise HTTPException(status_code=400, detail="Please specify the reason for rejection")

    action = LeaveApprovalAction(action=act, comment=comment or None)
    done, failed = [], []
    for lid in leave_ids:
        try:
            await process_leave_action(lid, action, current_user)
            done.append(lid)
        except HTTPException as e:
            failed.append({"leave_id": lid, "error": e.detail})
        except Exception as e:
            logger.error(f"bulk {act} failed for {lid}: {e}")
            failed.append({"leave_id": lid, "error": "Unexpected error"})
    return {"action": act, "processed": len(done), "failed": failed,
            "message": f"{len(done)} request(s) {'approved' if act == 'approve' else 'rejected'}"
                       + (f", {len(failed)} could not be processed" if failed else "")}


@router.get("/leaves/balance/{employee_id}")
async def get_leave_balance(employee_id: str, current_user: dict = Depends(require_permission("leaves.view"))):
    """Return the leave types HR has actually assigned (total > 0) or that were used —
    matches exactly what is set in Leave Policy > All Balances."""
    balances = await db.leave_balances.find({"employee_id": employee_id}, {"_id": 0}).to_list(50)
    # Comp-off balance is derived from the credit ledger — resync so the approval screen,
    # the employee dashboard and the comp-off register can never disagree.
    if any(comp_off.is_comp_off(b.get("leave_type")) for b in balances) or \
            await db.comp_off_credits.count_documents({"employee_id": employee_id}) > 0:
        try:
            await comp_off.sync_balance(employee_id)
            balances = await db.leave_balances.find({"employee_id": employee_id}, {"_id": 0}).to_list(50)
        except Exception as e:
            logger.error(f"comp-off sync failed for {employee_id}: {e}")
    balances = [_normalize_balance(b) for b in balances if (b.get("total") or 0) > 0 or (b.get("used") or 0) > 0 or b.get("leave_type") in ALWAYS_AVAILABLE_LEAVE_TYPES]
    # Guarantee the always-applyable types are present so HR can apply them for any employee.
    present = {b.get("leave_type") for b in balances}
    for lt in ALWAYS_AVAILABLE_LEAVE_TYPES:
        if lt not in present:
            balances.append({"employee_id": employee_id, "leave_type": lt,
                             "total": 0.0, "used": 0.0, "balance": 0.0, "always_available": True})
    return balances



# ==================== LEAVE POLICY MANAGEMENT ====================

@router.post("/leave-policies")
async def create_leave_policy(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """Create a leave policy template - HR only"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can manage leave policies")
    
    body = await request.json()
    name = body.get("name", "Default Policy")
    entity_id = body.get("entity_id", "")
    appointment_type = body.get("appointment_type", "Regular")
    
    leave_quotas = body.get("leave_quotas", {})
    if not leave_quotas:
        leave_quotas = {
            "Casual Leave": body.get("casual_leave", 12),
            "Earned Leave": body.get("earned_leave", 15),
            "Medical Leave": body.get("medical_leave", 10),
            "Maternity Leave": body.get("maternity_leave", 180),
            "Paternity Leave": body.get("paternity_leave", 15),
            "Study Leave": body.get("study_leave", 10),
            "Academic Leave": body.get("academic_leave", 12),
            "On-Duty": body.get("on_duty", 12),
            "Vacation Leave": body.get("vacation_leave", 12),
            "Half Day": body.get("half_day", 12),
            "Compensatory Off": body.get("compensatory_off", 8)
        }
    
    policy = {
        "policy_id": f"pol_{uuid.uuid4().hex[:10]}",
        "name": name,
        "entity_id": entity_id,
        "appointment_type": appointment_type,
        "leave_quotas": leave_quotas,
        "disabled_categories": body.get("disabled_categories", []),
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.leave_policies.insert_one(policy)
    policy.pop("_id", None)
    return policy

@router.get("/leave-policies")
async def get_leave_policies(entity_id: Optional[str] = None, include_inactive: bool = False, current_user: dict = Depends(get_current_user)):
    """Get leave policy templates"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    query = {}
    if not include_inactive:
        query["is_active"] = True
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    policies = await db.leave_policies.find(query, {"_id": 0}).sort("created_at", -1).to_list(100)
    # How many staff are on each policy — shown next to the editable policy table
    for p in policies:
        p["staff_count"] = await db.employees.count_documents(
            {"leave_policy_id": p["policy_id"], "is_active": {"$ne": False}})
    return policies

@router.put("/leave-policies/{policy_id}")
async def update_leave_policy(
    policy_id: str, request: Request,
    current_user: dict = Depends(get_current_user)
):
    """Update a leave policy template"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can manage leave policies")
    
    policy = await db.leave_policies.find_one({"policy_id": policy_id}, {"_id": 0})
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    
    body = await request.json()
    updates = {"updated_at": datetime.now(timezone.utc).isoformat()}
    
    if "name" in body: updates["name"] = body["name"]
    if "appointment_type" in body: updates["appointment_type"] = body["appointment_type"]
    if "is_active" in body: updates["is_active"] = body["is_active"]
    
    # Update leave quotas
    if "leave_quotas" in body:
        for k, v in body["leave_quotas"].items():
            updates[f"leave_quotas.{k}"] = v
    
    # Also support flat leave type keys
    quota_map = {
        "casual_leave": "Casual Leave", "earned_leave": "Earned Leave",
        "medical_leave": "Medical Leave", "maternity_leave": "Maternity Leave",
        "paternity_leave": "Paternity Leave", "study_leave": "Study Leave",
        "academic_leave": "Academic Leave", "on_duty": "On-Duty",
        "vacation_leave": "Vacation Leave",
        "half_day": "Half Day", "compensatory_off": "Compensatory Off"
    }
    for key, leave_type in quota_map.items():
        if key in body and body[key] is not None:
            updates[f"leave_quotas.{leave_type}"] = body[key]
    
    # Enable/disable leave categories
    if "disabled_categories" in body:
        updates["disabled_categories"] = body["disabled_categories"]

    # Leave types hidden from the EMPLOYEE's own Apply-Leave screen (HR can still apply them).
    hidden_types = None
    if "employee_hidden_types" in body and isinstance(body["employee_hidden_types"], list):
        hidden_types = [str(t) for t in body["employee_hidden_types"]]
        updates["employee_hidden_types"] = hidden_types

    # Full quota replace (simple policy table: applicable on/off + allotted days)
    if "leave_quotas_replace" in body and isinstance(body["leave_quotas_replace"], dict):
        updates["leave_quotas"] = {k: float(v) for k, v in body["leave_quotas_replace"].items()}

    await db.leave_policies.update_one({"policy_id": policy_id}, {"$set": updates})
    updated = await db.leave_policies.find_one({"policy_id": policy_id}, {"_id": 0})

    # Reflect the change on every staff member already on this policy. Without this the
    # edited allotment only changed the template and "nothing happened" for staff.
    propagated = 0
    changes = []
    if body.get("propagate"):
        quotas = (updated or {}).get("leave_quotas", {}) or {}
        emps = await db.employees.find({"leave_policy_id": policy_id, "is_active": {"$ne": False}},
                                       {"_id": 0, "employee_id": 1, "first_name": 1,
                                        "middle_name": 1, "last_name": 1}).to_list(5000)
        for emp in emps:
            emp_changed = False
            for leave_type, total in quotas.items():
                total = float(total or 0)
                existing = await db.leave_balances.find_one(
                    {"employee_id": emp["employee_id"], "leave_type": leave_type},
                    {"_id": 0, "total": 1, "used": 1}) or {}
                used = float(existing.get("used") or 0)
                old_total = float(existing.get("total") or 0)
                if round(old_total, 2) == round(total, 2) and existing:
                    continue
                await db.leave_balances.update_one(
                    {"employee_id": emp["employee_id"], "leave_type": leave_type},
                    {"$set": {"total": total, "balance": round(max(total - used, 0), 2),
                              "is_applicable": total > 0}},
                    upsert=True)
                emp_changed = True
                changes.append({"employee_id": emp["employee_id"], "leave_type": leave_type,
                                "old_total": old_total, "new_total": total, "used": used})
            if emp_changed:
                propagated += 1
        # Leave types removed from the policy are switched off (allotment 0, used retained)
        if quotas:
            await db.leave_balances.update_many(
                {"employee_id": {"$in": [e["employee_id"] for e in emps]},
                 "leave_type": {"$nin": list(quotas.keys())}},
                {"$set": {"total": 0, "balance": 0, "is_applicable": False}})
        # Apply per-type EMPLOYEE visibility to every balance row on this policy. Default
        # (field absent) = visible; only types toggled off are marked hidden.
        hidden_set = hidden_types if hidden_types is not None else (updated or {}).get("employee_hidden_types", [])
        emp_ids = [e["employee_id"] for e in emps]
        if emp_ids:
            await db.leave_balances.update_many(
                {"employee_id": {"$in": emp_ids}, "leave_type": {"$in": list(hidden_set)}},
                {"$set": {"employee_visible": False}})
            await db.leave_balances.update_many(
                {"employee_id": {"$in": emp_ids}, "leave_type": {"$nin": list(hidden_set)}},
                {"$set": {"employee_visible": True}})
        await db.leave_policy_logs.insert_one({
            "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
            "action": "policy_updated_propagated", "policy_id": policy_id,
            "policy_name": (updated or {}).get("name"),
            "employees_updated": propagated, "changes": changes[:500],
            "changed_by": current_user.get("user_id"),
            "changed_by_name": current_user.get("name", ""),
            "details": f"Policy edited and pushed to {propagated} staff member(s)",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        await log_audit(current_user, "update", "leave_policy", policy_id,
                        f"Policy '{(updated or {}).get('name')}' updated and applied to {propagated} staff")
    return {**(updated or {}), "employees_updated": propagated}

@router.delete("/leave-policies/{policy_id}")
async def delete_leave_policy(policy_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    await db.leave_policies.update_one({"policy_id": policy_id}, {"$set": {"is_active": False}})
    return {"message": "Policy deleted"}

@router.post("/employees/{employee_id}/apply-leave-policy")
async def apply_leave_policy_to_employee(
    employee_id: str, policy_id: str, current_user: dict = Depends(get_current_user)
):
    """Apply a leave policy template to an employee"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can assign leave policies")
    
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    policy = await db.leave_policies.find_one({"policy_id": policy_id}, {"_id": 0})
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    
    # Update each leave balance
    for leave_type, total in policy.get("leave_quotas", {}).items():
        existing = await db.leave_balances.find_one(
            {"employee_id": employee_id, "leave_type": leave_type}, {"_id": 0}
        )
        used = existing.get("used", 0) if existing else 0
        new_balance = max(total - used, 0)
        
        await db.leave_balances.update_one(
            {"employee_id": employee_id, "leave_type": leave_type},
            {"$set": {"total": total, "balance": new_balance}},
            upsert=True
        )
    
    # Update employee record with policy info
    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"leave_policy_id": policy_id, "leave_policy_name": policy.get("name")}}
    )
    
    # Log the change
    log_entry = {
        "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
        "action": "policy_applied",
        "employee_id": employee_id,
        "employee_name": full_name(emp),
        "entity_id": emp.get("entity_id"),
        "policy_id": policy_id,
        "policy_name": policy.get("name"),
        "changed_by": current_user.get("user_id"),
        "changed_by_name": current_user.get("name", ""),
        "details": f"Applied policy '{policy.get('name')}' - {policy.get('appointment_type')}",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.leave_policy_logs.insert_one(log_entry)
    log_entry.pop("_id", None)
    
    return {"message": f"Policy '{policy.get('name')}' applied to employee", "log": log_entry}

@router.put("/employees/{employee_id}/leave-balance")
async def modify_employee_leave_balance(
    employee_id: str, leave_type: str, new_total: Optional[float] = None,
    add_days: Optional[float] = None,
    reason: Optional[str] = None,
    comp_off_date: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Modify individual employee's leave balance - HR only"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can modify leave balances")
    
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    existing = await db.leave_balances.find_one(
        {"employee_id": employee_id, "leave_type": leave_type}, {"_id": 0}
    )
    old_total = existing.get("total", 0) if existing else 0
    used = existing.get("used", 0) if existing else 0
    if add_days is not None:
        # Additive mode (comp-off etc.): add to what's already available.
        # Guard: never accept a non-positive add — it would silently REDUCE an existing
        # balance without a ledger entry (the user requires existing comp-offs stay intact).
        if float(add_days) <= 0:
            raise HTTPException(status_code=400, detail="Days to add must be greater than 0")
        new_total = float(old_total) + float(add_days)
    if new_total is None:
        raise HTTPException(status_code=400, detail="Provide new_total or add_days")
    new_balance = max(new_total - used, 0)
    
    await db.leave_balances.update_one(
        {"employee_id": employee_id, "leave_type": leave_type},
        {"$set": {"total": new_total, "balance": new_balance}},
        upsert=True
    )

    # Comp-off credits carry 1-month validity from the WORKED-ON-HOLIDAY date (or credit date)
    if "compensatory" in leave_type.lower() and new_total > old_total:
        credited_days = round(new_total - old_total, 2)
        _today = datetime.now(timezone.utc)
        worked_on = comp_off_date or _today.strftime("%Y-%m-%d")
        try:
            _base = datetime.fromisoformat(worked_on)
        except ValueError:
            _base = _today
            worked_on = _today.strftime("%Y-%m-%d")
        _exp = comp_off.expiry_from(worked_on)
        await db.comp_off_credits.insert_one({
            "credit_id": f"cok_{uuid.uuid4().hex[:10]}",
            "employee_id": employee_id, "leave_type": leave_type,
            "days": credited_days,
            "consumed": 0.0,
            "worked_on": worked_on,
            "credited_on": _today.strftime("%Y-%m-%d"), "expires_at": _exp,
            "credited_by": current_user.get("name"), "reminded": False, "expired": False})
        # The ledger is authoritative for comp-off — recompute instead of trusting arithmetic
        synced = await comp_off.sync_balance(employee_id, leave_type)
        new_total = round(synced["credited"] - synced["lapsed"], 2)
        new_balance = synced["available"]
        await push_notification(
            title="🕐 Comp-Off Credited (valid 1 month)",
            message=f"{credited_days} compensatory off day(s) credited for working on {worked_on}. Valid until {_exp} — apply before expiry or the balance lapses.",
            ntype="comp_off", employee_id=employee_id,
            sender_name=current_user.get("name") or "HR")
    
    # Log the change
    log_entry = {
        "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
        "action": "individual_modification",
        "employee_id": employee_id,
        "employee_name": full_name(emp),
        "entity_id": emp.get("entity_id"),
        "leave_type": leave_type,
        "old_total": old_total,
        "new_total": new_total,
        "changed_by": current_user.get("user_id"),
        "changed_by_name": current_user.get("name", ""),
        "reason": reason or "",
        "details": f"{leave_type}: {old_total} -> {new_total}",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.leave_policy_logs.insert_one(log_entry)
    log_entry.pop("_id", None)
    
    return {"message": f"{leave_type} updated: {old_total} -> {new_total}", "log": log_entry}

class EmployeeBalanceLine(BaseModel):
    leave_type: str
    total: float = 0
    employee_visible: bool = True

class EmployeeBalancesBulk(BaseModel):
    balances: List[EmployeeBalanceLine]
    reason: Optional[str] = None

@router.put("/employees/{employee_id}/leave-balances")
async def set_employee_leave_balances(employee_id: str, body: EmployeeBalancesBulk,
                                      current_user: dict = Depends(get_current_user)):
    """Set ALL of one employee's leave types in one go — days + per-type employee visibility.
    Used by Leave Policy > All Balances. Comp-off days are NOT replaced here (ledger-driven);
    only its visibility is updated. Custom leave type names are accepted as-is."""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can modify leave balances")
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    changes = []
    for line in body.balances:
        lt = (line.leave_type or "").strip()
        if not lt:
            continue
        existing = await db.leave_balances.find_one(
            {"employee_id": employee_id, "leave_type": lt}, {"_id": 0}) or {}
        used = existing.get("used", 0) or 0
        is_comp = "compensatory" in lt.lower()
        set_fields = {"employee_visible": bool(line.employee_visible)}
        if is_comp:
            # Keep the ledger-driven total; only visibility changes for comp-off here.
            new_total = existing.get("total", 0) or 0
        else:
            new_total = max(float(line.total or 0), 0)
            set_fields["total"] = new_total
            set_fields["balance"] = max(new_total - used, 0)
        await db.leave_balances.update_one(
            {"employee_id": employee_id, "leave_type": lt},
            {"$set": set_fields,
             "$setOnInsert": {"employee_id": employee_id, "leave_type": lt, "used": 0}},
            upsert=True)
        changes.append(f"{lt}: total={new_total}, visible={line.employee_visible}")

    await db.leave_policy_logs.insert_one({
        "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
        "action": "bulk_employee_balance",
        "employee_id": employee_id, "employee_name": full_name(emp),
        "entity_id": emp.get("entity_id"),
        "changed_by": current_user.get("user_id"), "changed_by_name": current_user.get("name", ""),
        "reason": body.reason or "",
        "details": "; ".join(changes)[:1000],
        "created_at": datetime.now(timezone.utc).isoformat()})
    await log_audit(current_user, "update", "leave_balance", employee_id,
                    f"Set {len(changes)} leave type(s) for {full_name(emp)}")
    return {"message": f"Updated {len(changes)} leave type(s) for {full_name(emp)}"}


@router.get("/leave-policy-logs")
async def get_leave_policy_logs(
    entity_id: Optional[str] = None, employee_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get leave policy change logs - HR and Super Admin"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    query = {}
    if employee_id:
        query["employee_id"] = employee_id
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    logs = await db.leave_policy_logs.find(query, {"_id": 0}).sort("created_at", -1).to_list(200)
    return logs



@router.get("/leaves/balance/{employee_id}/used-breakdown")
async def used_days_breakdown(employee_id: str, leave_type: str, year: Optional[str] = None,
                              current_user: dict = Depends(get_current_user)):
    """What the system counted as USED for one staff member and one leave policy,
    with the exact records behind it (so a 4 vs 4.5 difference is visible)."""
    if current_user.get("role") not in ("hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view used-day breakdowns")
    emp = await db.employees.find_one({"employee_id": employee_id},
                                      {"_id": 0, "first_name": 1, "middle_name": 1, "last_name": 1,
                                       "department": 1, "employee_id": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    yr = (year or str(datetime.now(timezone.utc).year)).strip()
    lv_q: dict = {"employee_id": employee_id, "status": "approved"}
    if yr.lower() != "all":
        lv_q["start_date"] = {"$regex": f"^{yr}"}
    approved = await db.leave_requests.find(
        lv_q, {"_id": 0, "leave_id": 1, "leave_type": 1, "days": 1, "total_days": 1,
               "paid_days": 1, "unpaid_days": 1, "half_day": 1, "half_day_session": 1,
               "start_date": 1, "end_date": 1}).to_list(5000)
    wanted = norm_type(leave_type)
    records, computed = [], 0.0
    for lv in approved:
        if norm_type(lv.get("leave_type")) != wanted:
            continue
        paid = leave_paid_days(lv)
        computed = round(computed + paid, 2)
        records.append({
            "leave_id": lv.get("leave_id"), "start_date": lv.get("start_date"),
            "end_date": lv.get("end_date"), "days": lv.get("days"),
            "paid_days": paid, "half_day": bool(lv.get("half_day")),
            "half_day_session": lv.get("half_day_session"),
        })
    records.sort(key=lambda r: r.get("start_date") or "")
    bal = await db.leave_balances.find_one(
        {"employee_id": employee_id, "leave_type": leave_type}, {"_id": 0}) or {}
    total = round(float(bal.get("total") or 0), 2)
    used = round(float(bal.get("used") or 0), 2)
    return {
        "employee_id": employee_id, "employee_name": full_name(emp),
        "department": emp.get("department"), "leave_type": leave_type, "year": yr,
        "allotted": total, "used": used, "balance": round(float(bal.get("balance") or 0), 2),
        "computed_used": computed, "difference": round(used - computed, 2),
        "records": records, "is_comp_off": comp_off.is_comp_off(leave_type),
    }


@router.put("/leaves/balance/{employee_id}/used")
async def set_used_days(employee_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Correct only the USED days. Allotted stays exactly as it is and the
    balance is recomputed as allotted − used."""
    if current_user.get("role") not in ("hr", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can correct used days")
    body = await request.json()
    leave_type = (body.get("leave_type") or "").strip()
    if not leave_type:
        raise HTTPException(status_code=400, detail="leave_type is required")
    try:
        used = round(float(body.get("used")), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="used must be a number (0.5 steps allowed)")
    if used < 0:
        raise HTTPException(status_code=400, detail="Used days cannot be negative")
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Please state why the used days are being corrected")

    emp = await db.employees.find_one({"employee_id": employee_id},
                                      {"_id": 0, "first_name": 1, "middle_name": 1, "last_name": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    existing = await db.leave_balances.find_one(
        {"employee_id": employee_id, "leave_type": leave_type}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail=f"No {leave_type} balance found for this employee")
    total = round(float(existing.get("total") or 0), 2)
    if used > total:
        raise HTTPException(status_code=400,
                            detail=f"Used ({used}) cannot be more than the allotted {total} day(s)")
    old_used = round(float(existing.get("used") or 0), 2)
    new_balance = round(max(total - used, 0), 2)

    await db.leave_balances.update_one(
        {"employee_id": employee_id, "leave_type": leave_type},
        {"$set": {"used": used, "balance": new_balance}})
    await db.leave_balance_logs.insert_one({
        "log_id": f"lbl_{uuid.uuid4().hex[:10]}",
        "employee_id": employee_id, "employee_name": full_name(emp), "leave_type": leave_type,
        "action": "used_correction", "old_used": old_used, "new_used": used,
        "total": total, "new_balance": new_balance, "reason": reason,
        "changed_by": current_user.get("user_id"), "changed_by_name": current_user.get("name"),
        "changed_at": datetime.now(timezone.utc).isoformat(),
    })
    await log_audit(current_user, "update", "leave_balance", employee_id,
                    f"Used days for {leave_type} corrected {old_used} -> {used} "
                    f"(allotted {total}, balance {new_balance}). Reason: {reason}")
    warning = None
    if comp_off.is_comp_off(leave_type):
        warning = ("Compensatory off is normally driven by the comp-off ledger — a ledger resync "
                   "will overwrite this manual correction.")
    return {"message": f"Used days updated to {used}. Balance is now {new_balance} of {total}.",
            "employee_id": employee_id, "leave_type": leave_type, "allotted": total,
            "used": used, "balance": new_balance, "warning": warning}


@router.post("/leaves/balance/bulk-assign")
async def bulk_assign_leave_balance(body: dict, current_user: dict = Depends(get_current_user)):
    """Assign a leave quota to many employees at once.
    Body: {"employee_ids": [...], "leave_type": "Casual Leave", "total": 12, "reason": "..."}"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "branch_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can assign leave balances")
    employee_ids = body.get("employee_ids") or []
    leave_type = (body.get("leave_type") or "").strip()
    try:
        total = float(body.get("total"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Enter a valid leave count")
    if not employee_ids or not leave_type:
        raise HTTPException(status_code=400, detail="employee_ids and leave_type are required")
    reason = body.get("reason") or ""

    emps = await db.employees.find(
        {"employee_id": {"$in": employee_ids}},
        {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1, "entity_id": 1}
    ).to_list(len(employee_ids) + 5)
    updated = 0
    now_iso = datetime.now(timezone.utc).isoformat()
    for emp in emps:
        existing = await db.leave_balances.find_one(
            {"employee_id": emp["employee_id"], "leave_type": leave_type}, {"_id": 0}
        )
        old_total = existing.get("total", 0) if existing else 0
        used = existing.get("used", 0) if existing else 0
        await db.leave_balances.update_one(
            {"employee_id": emp["employee_id"], "leave_type": leave_type},
            {"$set": {"total": total, "used": used, "balance": max(total - used, 0), "entity_id": emp.get("entity_id")}},
            upsert=True
        )
        if "compensatory" in leave_type.lower() and total > old_total:
            _today = datetime.now(timezone.utc)
            _exp = comp_off.expiry_from(_today.strftime("%Y-%m-%d"))
            await db.comp_off_credits.insert_one({
                "credit_id": f"cok_{uuid.uuid4().hex[:10]}",
                "employee_id": emp["employee_id"], "leave_type": leave_type,
                "days": total - old_total,
                "consumed": 0.0,
                "credited_on": _today.strftime("%Y-%m-%d"), "expires_at": _exp,
                "credited_by": current_user.get("name"), "reminded": False, "expired": False})
            await comp_off.sync_balance(emp["employee_id"], leave_type)
            await push_notification(
                title="🕐 Comp-Off Credited (valid 1 month)",
                message=f"{total - old_total} compensatory off day(s) credited to you. Valid until {_exp} — apply before expiry or the balance lapses.",
                ntype="comp_off", employee_id=emp["employee_id"],
                sender_name=current_user.get("name") or "HR")
        updated += 1
        await db.leave_policy_logs.insert_one({
            "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
            "action": "bulk_assignment",
            "employee_id": emp["employee_id"],
            "employee_name": full_name(emp),
            "entity_id": emp.get("entity_id"),
            "leave_type": leave_type,
            "old_total": old_total,
            "new_total": total,
            "changed_by": current_user.get("user_id"),
            "changed_by_name": current_user.get("name", ""),
            "reason": reason,
            "details": f"Bulk assign {leave_type}: {old_total} -> {total}",
            "created_at": now_iso,
        })
    await log_audit(current_user, "update", "leave_balance", "bulk",
                    f"Bulk assigned {leave_type}={total} to {updated} employees")
    return {"updated": updated, "message": f"{leave_type} set to {total} days for {updated} employee(s)"}


@router.get("/leaves/balances/all")
async def get_all_leave_balances(
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    designation: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Comprehensive leave-balance view: one row per employee with all leave-type balances."""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "branch_admin", "principal", "dean", "director"]:
        raise HTTPException(status_code=403, detail="Access denied")

    q: dict = {"is_active": {"$ne": False}}
    scope_entity = entity_id
    if role != "super_admin" and current_user.get("entity_id"):
        scope_entity = entity_id or current_user["entity_id"]
    if scope_entity:
        from helpers.entity_tree import get_descendant_entity_ids
        ids = await get_descendant_entity_ids(scope_entity)
        q["entity_id"] = {"$in": ids}
    if department:
        q["department"] = department
    if designation:
        q["designation"] = designation

    employees = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1, "department": 1,
            "designation": 1, "category": 1, "entity_id": 1, "display_order": 1}
    ).to_list(5000)
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))
    emp_ids = [e["employee_id"] for e in employees]
    balances = await db.leave_balances.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(20000)
    by_emp: dict = {}
    for b in balances:
        by_emp.setdefault(b["employee_id"], {})[b.get("leave_type")] = {
            "total": b.get("total", 0), "used": b.get("used", 0),
            "balance": b.get("balance", max((b.get("total", 0) or 0) - (b.get("used", 0) or 0), 0)),
            "employee_visible": b.get("employee_visible", True) is not False,
        }
    rows = []
    for e in employees:
        rows.append({
            "employee_id": e["employee_id"],
            "employee_name": full_name(e),
            "department": e.get("department"),
            "designation": e.get("designation"),
            "category": e.get("category"),
            "entity_id": e.get("entity_id"),
            "balances": by_emp.get(e["employee_id"], {}),
        })
    return rows


@router.post("/leaves/balances/recalculate")
async def recalculate_leave_balances(body: dict, current_user: dict = Depends(get_current_user)):
    """Rebuild leave balances from approved leave requests.
    Body: { leave_type, entity_id?, year?, default_total?, apply: bool, employee_ids?: [] }
    Preview when apply=false; writes to leave_balances when apply=true."""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR / Admin can recalculate balances")

    leave_type = (body.get("leave_type") or "").strip()
    if not leave_type:
        raise HTTPException(status_code=400, detail="leave_type is required")
    year = str(body.get("year") or datetime.now(timezone.utc).year)
    default_total = body.get("default_total")
    if default_total is not None:
        default_total = float(default_total)
    apply = bool(body.get("apply"))
    only_ids = body.get("employee_ids") or None
    overrides = body.get("overrides") or {}

    q: dict = {"is_active": {"$ne": False}}
    scope_entity = body.get("entity_id")
    if current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        scope_entity = scope_entity or current_user["entity_id"]
    if scope_entity:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope_entity)}
    if only_ids:
        q["employee_id"] = {"$in": only_ids}

    employees = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
            "department": 1, "designation": 1, "leave_policy_id": 1, "display_order": 1}
    ).to_list(5000)
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower(),
    ))
    emp_ids = [e["employee_id"] for e in employees]

    policy_ids = list({e.get("leave_policy_id") for e in employees if e.get("leave_policy_id")})
    policies = await db.leave_policies.find({"policy_id": {"$in": policy_ids}}, {"_id": 0}).to_list(200)
    quota_by_policy = {p["policy_id"]: (p.get("leave_quotas") or {}).get(leave_type) for p in policies}

    existing = await db.leave_balances.find(
        {"employee_id": {"$in": emp_ids}, "leave_type": leave_type}, {"_id": 0}).to_list(10000)
    bal_by_emp = {b["employee_id"]: b for b in existing}

    approved = await db.leave_requests.find(
        {"employee_id": {"$in": emp_ids}, "leave_type": leave_type, "status": "approved",
         "start_date": {"$regex": f"^{year}"}},
        {"_id": 0, "employee_id": 1, "days": 1, "paid_days": 1}).to_list(20000)
    used_by_emp: dict = {}
    for lv in approved:
        d = lv.get("paid_days") if lv.get("paid_days") is not None else lv.get("days", 0)
        used_by_emp[lv["employee_id"]] = used_by_emp.get(lv["employee_id"], 0) + float(d or 0)

    rows, applied = [], 0
    for e in employees:
        emp_id = e["employee_id"]
        old = bal_by_emp.get(emp_id) or {}
        policy_quota = quota_by_policy.get(e.get("leave_policy_id"))
        override_val = overrides.get(emp_id)
        if override_val is not None and str(override_val) != "":
            total, source = float(override_val), "manual"
        elif policy_quota is not None:
            total, source = float(policy_quota), "policy"
        elif default_total is not None:
            total, source = default_total, "default"
        elif old.get("total") is not None:
            total, source = float(old.get("total") or 0), "existing"
        else:
            rows.append({"employee_id": emp_id,
                         "employee_name": full_name(e),
                         "department": e.get("department"), "skipped": True,
                         "used": round(used_by_emp.get(emp_id, 0), 1),
                         "note": "No policy assigned & no default total given"})
            continue
        used = round(used_by_emp.get(emp_id, 0), 1)
        new_balance = max(round(total - used, 1), 0)
        changed = (old.get("total") != total or old.get("balance") != new_balance
                   or old.get("used", 0) != used)
        rows.append({
            "employee_id": emp_id,
            "employee_name": full_name(e),
            "department": e.get("department"),
            "old_total": old.get("total"), "old_balance": old.get("balance"),
            "used": used, "new_total": total, "new_balance": new_balance,
            "source": source, "changed": changed, "skipped": False,
        })
        if apply:
            await db.leave_balances.update_one(
                {"employee_id": emp_id, "leave_type": leave_type},
                {"$set": {"total": total, "balance": new_balance, "used": used}},
                upsert=True)
            applied += 1

    if apply:
        await log_audit(current_user, "recalculate", "leave_balance", leave_type,
                        f"Recalculated {leave_type} balances for {applied} employees (year {year}) from approved leaves")
        await db.leave_policy_logs.insert_one({
            "log_id": f"lpl_{uuid.uuid4().hex[:10]}",
            "action": "bulk_recalculation", "leave_type": leave_type,
            "entity_id": scope_entity, "employee_id": "ALL",
            "employee_name": f"{applied} employees",
            "changed_by": current_user.get("user_id"),
            "changed_by_name": current_user.get("name", ""),
            "details": f"Recalculated {leave_type} (year {year}): total from policy/default, balance = total - approved paid days",
            "created_at": datetime.now(timezone.utc).isoformat()})

    return {"rows": rows, "applied": applied if apply else 0, "year": year,
            "leave_type": leave_type,
            "summary": {"employees": len(rows),
                        "skipped": sum(1 for r in rows if r.get("skipped")),
                        "changed": sum(1 for r in rows if r.get("changed"))}}


@router.get("/leaves/balances/audit")
async def audit_leave_balances(entity_id: Optional[str] = None, year: Optional[str] = None,
                               employee_id: Optional[str] = None,
                               current_user: dict = Depends(get_current_user)):
    """Cross-check EVERY employee × leave type: is `used` really equal to the sum of
    approved (paid) days in the leave records, and is `balance` = total − used?
    Returns only the mismatched rows. Comp-off rows are flagged, not auto-fixable
    here (use the Comp-Off resync tool)."""
    if current_user.get("role") not in ("hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can audit leave balances")

    yr = (year or str(datetime.now(timezone.utc).year)).strip()
    q: dict = {}
    scope_entity = entity_id
    if current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        scope_entity = scope_entity or current_user["entity_id"]
    if scope_entity:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope_entity)}
    if employee_id:
        q["employee_id"] = employee_id

    employees = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
            "department": 1, "is_active": 1}).to_list(10000)
    emp_map = {e["employee_id"]: e for e in employees}
    emp_ids = list(emp_map.keys())
    if not emp_ids:
        return {"rows": [], "summary": {"employees": 0, "mismatches": 0, "year": yr}}

    lv_query: dict = {"employee_id": {"$in": emp_ids}, "status": "approved"}
    if yr.lower() != "all":
        lv_query["start_date"] = {"$regex": f"^{yr}"}
    approved = await db.leave_requests.find(
        lv_query, {"_id": 0, "employee_id": 1, "leave_type": 1, "days": 1,
                   "total_days": 1, "paid_days": 1, "start_date": 1, "end_date": 1}).to_list(50000)

    def norm(t):
        return norm_type(t)

    actual: dict = {}
    for lv in approved:
        key = (lv["employee_id"], norm(lv.get("leave_type")))
        actual[key] = round(actual.get(key, 0) + leave_paid_days(lv), 2)

    balances = await db.leave_balances.find(
        {"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(50000)

    rows = []
    seen = set()
    for b in balances:
        key = (b["employee_id"], norm(b.get("leave_type")))
        seen.add(key)
        recorded_used = round(float(b.get("used") or 0), 2)
        total = round(float(b.get("total") or 0), 2)
        recorded_balance = round(float(b.get("balance") or 0), 2)
        real_used = actual.get(key, 0.0)
        expected_balance = round(max(total - real_used, 0), 2)
        is_comp = comp_off.is_comp_off(b.get("leave_type"))
        auto_unset = (bool(b.get("auto_created")) and total == recorded_used) or \
                     (total < real_used)
        if recorded_used == real_used and recorded_balance == expected_balance and not auto_unset:
            continue
        e = emp_map[b["employee_id"]]
        rows.append({
            "employee_id": b["employee_id"],
            "employee_name": full_name(e),
            "department": e.get("department"), "is_active": e.get("is_active", True),
            "leave_type": b.get("leave_type"), "total": total,
            "recorded_used": recorded_used, "actual_used": real_used,
            "recorded_balance": recorded_balance, "expected_balance": expected_balance,
            "used_diff": round(real_used - recorded_used, 2),
            "comp_off": is_comp,
            "issue": ("used mismatch" if recorded_used != real_used
                      else "yearly quota not set — assign a leave policy" if auto_unset
                      else "balance mismatch"),
        })

    # Approved leaves with NO balance row at all — the silent-deduction case
    for (emp, lt_norm), used in actual.items():
        if (emp, lt_norm) in seen or used <= 0:
            continue
        e = emp_map.get(emp)
        if not e:
            continue
        label = next((lv.get("leave_type") for lv in approved
                      if lv["employee_id"] == emp and norm(lv.get("leave_type")) == lt_norm), lt_norm)
        rows.append({
            "employee_id": emp,
            "employee_name": full_name(e),
            "department": e.get("department"), "is_active": e.get("is_active", True),
            "leave_type": label, "total": 0.0,
            "recorded_used": 0.0, "actual_used": used,
            "recorded_balance": 0.0, "expected_balance": 0.0,
            "used_diff": used, "comp_off": comp_off.is_comp_off(label),
            "issue": "no balance record — approved leave was never deducted",
        })

    rows.sort(key=lambda r: (-abs(r["used_diff"]), r["employee_name"]))

    # Root cause of most mismatches: staff with no leave policy, so no balance rows
    # ever existed and approved leave had nothing to deduct from.
    with_rows = {b["employee_id"] for b in balances}
    policy_docs = await db.employees.find(
        {**q, "employee_id": {"$in": emp_ids}},
        {"_id": 0, "employee_id": 1, "leave_policy_id": 1}).to_list(10000)
    unconfigured = []
    for e in policy_docs:
        if e.get("leave_policy_id") and e["employee_id"] in with_rows:
            continue
        m = emp_map[e["employee_id"]]
        if m.get("is_active") is False:
            continue
        unconfigured.append({
            "employee_id": e["employee_id"],
            "employee_name": full_name(m),
            "department": m.get("department"),
            "has_policy": bool(e.get("leave_policy_id")),
            "has_balance_rows": e["employee_id"] in with_rows,
            "approved_days": round(sum(v for (emp, _t), v in actual.items() if emp == e["employee_id"]), 2),
        })
    unconfigured.sort(key=lambda r: (-r["approved_days"], r["employee_name"]))

    return {"rows": rows, "unconfigured": unconfigured, "summary": {
        "employees": len(emp_ids), "mismatches": len(rows), "year": yr,
        "approved_records": len(approved),
        "missing_records": sum(1 for r in rows if r["issue"].startswith("no balance")),
        "unconfigured": len(unconfigured),
    }}


@router.post("/leaves/balances/audit/fix")
async def fix_leave_balance_mismatches(body: dict, current_user: dict = Depends(get_current_user)):
    """Write the audited values: used = approved paid days, balance = total − used.
    Body: { entity_id?, year?, employee_ids?: [], leave_types?: [] }.
    Comp-off rows are skipped (their ledger is the source of truth)."""
    if current_user.get("role") not in ("hr", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can fix leave balances")

    audit = await audit_leave_balances(entity_id=body.get("entity_id"), year=body.get("year"),
                                      current_user=current_user)
    only_emps = set(body.get("employee_ids") or [])
    only_types = {norm_type(t) for t in (body.get("leave_types") or [])}

    fixed, skipped, skipped_quota = 0, 0, 0
    for r in audit["rows"]:
        if only_emps and r["employee_id"] not in only_emps:
            continue
        if only_types and norm_type(r["leave_type"]) not in only_types:
            continue
        if r["comp_off"]:
            skipped += 1
            continue
        if r["issue"].startswith("yearly quota not set"):
            # Nothing to reconcile — HR must assign a leave policy to give them a quota
            skipped_quota += 1
            continue
        used = r["actual_used"]
        total = r["total"]
        if r["issue"].startswith("no balance"):
            quota = await _policy_quota(r["employee_id"], r["leave_type"])
            total = float(quota) if quota is not None else used
        await db.leave_balances.update_one(
            {"employee_id": r["employee_id"], "leave_type": r["leave_type"]},
            {"$set": {"total": total, "used": used, "balance": round(max(total - used, 0), 2),
                      "updated_at": datetime.now(timezone.utc).isoformat(),
                      "last_reconciled_by": current_user.get("user_id")},
             "$setOnInsert": {"employee_id": r["employee_id"], "leave_type": r["leave_type"]}},
            upsert=True)
        fixed += 1

    await log_audit(current_user, "reconcile", "leave_balance", "audit",
                    f"Reconciled {fixed} leave balance row(s) from approved leave records "
                    f"(year {audit['summary']['year']}); {skipped} comp-off row(s) skipped")
    return {"fixed": fixed, "skipped_comp_off": skipped, "skipped_no_quota": skipped_quota,
            "remaining": max(audit["summary"]["mismatches"] - fixed - skipped - skipped_quota, 0),
            "message": f"Corrected {fixed} balance row(s) from the approved leave records"
                       + (f"; {skipped} comp-off row(s) need the Comp-Off resync tool" if skipped else "")
                       + (f"; {skipped_quota} row(s) have no yearly quota — assign a leave policy"
                          if skipped_quota else "")}


@router.post("/leaves/balances/bulk-delete")
async def bulk_delete_leave_balances(body: dict, current_user: dict = Depends(get_current_user)):
    """Delete leave-balance records for the selected employees, or ALL in scope.
    Body: {"employee_ids": [...], "leave_type": optional} OR {"all": true, "entity_id": optional, "leave_type": optional}"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "branch_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can delete leave balances")
    leave_type = (body.get("leave_type") or "").strip()
    if body.get("all"):
        q: dict = {}
        ent = body.get("entity_id") or current_user.get("entity_id")
        if ent:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(ent)
            emps = await db.employees.find({"entity_id": {"$in": ids}}, {"_id": 0, "employee_id": 1}).to_list(10000)
            q["employee_id"] = {"$in": [e["employee_id"] for e in emps]}
        if leave_type:
            q["leave_type"] = leave_type
        r = await db.leave_balances.delete_many(q)
        cq = dict(q)
        if not leave_type or "compensatory" in leave_type.lower():
            cq.pop("leave_type", None)
            await db.comp_off_credits.delete_many(cq)
        await log_audit(current_user, "delete", "leave_balance", "ALL",
                        f"CLEARED ALL {r.deleted_count} leave balances ({leave_type or 'all types'}, scope: {ent or 'global'})")
        return {"deleted": r.deleted_count, "message": f"Cleared all {r.deleted_count} leave balance record(s)"}
    employee_ids = body.get("employee_ids") or []
    if not employee_ids:
        raise HTTPException(status_code=400, detail="employee_ids is required")
    q = {"employee_id": {"$in": employee_ids}}
    if leave_type:
        q["leave_type"] = leave_type
    r = await db.leave_balances.delete_many(q)
    if not leave_type or "compensatory" in leave_type.lower():
        await db.comp_off_credits.delete_many({"employee_id": {"$in": employee_ids}})
    await log_audit(current_user, "delete", "leave_balance", "bulk",
                    f"Deleted {r.deleted_count} leave balance records ({leave_type or 'all types'}) for {len(employee_ids)} employees")
    return {"deleted": r.deleted_count,
            "message": f"Deleted {r.deleted_count} leave balance record(s)"}


async def _restore_balance_for_deleted_leave(leave: dict):
    """If an approved leave is deleted, give the days back to the employee's balance."""
    if leave.get("status") != "approved":
        return
    days = leave_paid_days(leave)
    if days <= 0:
        return
    await adjust_leave_balance(leave.get("employee_id"), leave.get("leave_type"), -days,
                               f"deleted {leave.get('leave_id')}", leave_id=leave.get("leave_id"))


@router.post("/leaves/bulk-delete")
async def bulk_delete_leave_requests(body: dict, current_user: dict = Depends(get_current_user)):
    """HR/Admin: delete multiple leave requests at once.
    Body: {"leave_ids": [...]} OR {"all": true, "entity_id": optional} to wipe every record in scope.
    Approved leaves restore the employee's used balance."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can bulk delete leave records")
    if body.get("all"):
        q: dict = {}
        ent = body.get("entity_id") or current_user.get("entity_id")
        if ent:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(ent)
            q["entity_id"] = {"$in": ids}
        leaves = await db.leave_requests.find(q, {"_id": 0}).to_list(20000)
        for l in leaves:
            await _restore_balance_for_deleted_leave(l)
        r = await db.leave_requests.delete_many(q)
        await log_audit(current_user, "delete", "leave", "ALL",
                        f"CLEARED ALL {r.deleted_count} leave requests (scope: {ent or 'global'})")
        return {"deleted": r.deleted_count, "message": f"Cleared all {r.deleted_count} leave record(s)"}
    leave_ids = body.get("leave_ids") or []
    if not leave_ids:
        raise HTTPException(status_code=400, detail="leave_ids is required")
    leaves = await db.leave_requests.find({"leave_id": {"$in": leave_ids}}, {"_id": 0}).to_list(len(leave_ids) + 5)
    for l in leaves:
        await _restore_balance_for_deleted_leave(l)
    r = await db.leave_requests.delete_many({"leave_id": {"$in": leave_ids}})
    await log_audit(current_user, "delete", "leave", "bulk", f"Bulk deleted {r.deleted_count} leave requests")
    return {"deleted": r.deleted_count, "message": f"Deleted {r.deleted_count} leave record(s)"}


@router.get("/leaves/monthly-signoffs")
async def get_monthly_leave_signoffs(entity_id: Optional[str] = None, month: Optional[str] = None,
                                     current_user: dict = Depends(get_current_user)):
    """Monthly consolidated leave sign-off requests (one per entity+month, created when HR
    locks the month). Principal/Director approve the whole set instead of individual leaves."""
    role = current_user.get("role")
    if role not in ("principal", "dean", "director", "super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Access denied")
    q: dict = {}
    if month:
        q["month"] = month
    ent = entity_id or (current_user.get("entity_id") if role != "super_admin" else None)
    if ent:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(ent)}
    return await db.monthly_leave_signoffs.find(q, {"_id": 0}).sort("month", -1).to_list(100)


@router.put("/leaves/monthly-signoffs/{signoff_id}/action")
async def action_monthly_leave_signoff(signoff_id: str, body: dict, current_user: dict = Depends(get_current_user)):
    """Principal / Director / Super Admin approves or rejects the month's consolidated leave set."""
    if current_user.get("role") not in ("principal", "dean", "director", "super_admin", "admin"):
        raise HTTPException(status_code=403, detail="Only Principal/Director can sign off monthly leaves")
    signoff = await db.monthly_leave_signoffs.find_one({"signoff_id": signoff_id}, {"_id": 0})
    if not signoff:
        raise HTTPException(status_code=404, detail="Sign-off request not found")
    act = (body.get("action") or "").lower()
    if act not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be approve or reject")
    await db.monthly_leave_signoffs.update_one(
        {"signoff_id": signoff_id},
        {"$set": {"status": "approved" if act == "approve" else "rejected",
                  "actioned_by": current_user.get("user_id"),
                  "actioned_by_name": current_user.get("name"),
                  "comment": body.get("comment") or "",
                  "actioned_at": datetime.now(timezone.utc).isoformat()}}
    )
    await log_audit(current_user, act, "monthly_leave_signoff", signoff_id,
                    f"{act}d monthly leave set {signoff.get('month')} ({signoff.get('entity_id')})")
    return {"message": f"Monthly leave set {act}d for {signoff.get('month')}"}


@router.delete("/leaves/{leave_id}")
async def delete_leave_request(leave_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a leave request. Employee can delete own pending leaves. HR/Admin can delete any."""
    leave = await db.leave_requests.find_one({"leave_id": leave_id}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Leave request not found")

    user_role = current_user.get("role")
    if user_role not in ("super_admin", "admin", "hr", "branch_admin"):
        # Employee can only delete their own pending leaves
        emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0, "employee_id": 1})
        if not emp or emp["employee_id"] != leave.get("employee_id"):
            raise HTTPException(status_code=403, detail="You can only delete your own leave requests")
        if leave.get("status") not in ("pending", "pending_l2", "pending_l3"):
            raise HTTPException(status_code=400, detail="Cannot delete an already processed leave request")

    await _restore_balance_for_deleted_leave(leave)
    await db.leave_requests.delete_one({"leave_id": leave_id})
    await log_audit(current_user, "delete", "leave", leave_id, f"Deleted leave request {leave_id}")
    return {"message": "Leave request deleted"}



@router.get("/comp-off/credits")
async def get_comp_off_credits(employee_id: Optional[str] = None,
                               current_user: dict = Depends(get_current_user)):
    """Comp-off credit history with worked-on date & expiry. Self by default;
    HR/Admin may pass employee_id to view any employee."""
    if employee_id:
        if current_user.get("role") not in ["hr", "admin", "super_admin", "branch_admin", "principal", "dean"]:
            raise HTTPException(status_code=403, detail="Not allowed to view other employees' comp-off credits")
        q = {"employee_id": employee_id}
    else:
        emp_ids = set()
        if current_user.get("employee_id"):
            emp_ids.add(current_user["employee_id"])
        e = (current_user.get("email") or "").strip().lower()
        if e:
            docs = await db.employees.find(
                {"email": {"$regex": f"^{re.escape(e)}$", "$options": "i"}},
                {"_id": 0, "employee_id": 1}).to_list(20)
            emp_ids.update(d["employee_id"] for d in docs if d.get("employee_id"))
        if not emp_ids:
            return []
        q = {"employee_id": {"$in": list(emp_ids)}}
    credits = await db.comp_off_credits.find(q, {"_id": 0}).sort("credited_on", -1).to_list(50)
    await comp_off.expire_due_credits()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for c in credits:
        used = round(float(c.get("consumed") or 0), 2)
        c["used_days"] = used
        c["remaining_days"] = max(round(float(c.get("days") or 0) - used, 2), 0)
        c["is_expired"] = bool(c.get("expired") or (c.get("expires_at") or "9999") < today)
    return credits


@router.post("/comp-off/redate-expiries")
async def redate_comp_off_expiries(body: dict = None, current_user: dict = Depends(get_current_user)):
    """HR/Super Admin: re-derive every comp-off credit's validity with the current rule —
    worked date to the SAME DATE NEXT MONTH (inclusive) — and revive credits that only
    lapsed because of the older 30-day window."""
    if current_user.get("role") not in ("hr", "super_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can re-date comp-off validity")
    body = body or {}
    result = await comp_off.redate_expiries(body.get("employee_id"))
    await log_audit(current_user, "comp_off_redate", "leave", body.get("employee_id"),
                    f"Re-dated {result['credits_updated']} comp-off credit(s) to the "
                    f"same-date-next-month rule; {result['revived']} revived")
    return {**result,
            "message": f"Updated validity on {result['credits_updated']} comp-off credit(s)"
                       + (f" — {result['revived']} credit(s) are live again" if result["revived"] else "")}


@router.post("/comp-off/resync")
async def resync_comp_off(body: dict = None, current_user: dict = Depends(get_current_user)):
    """HR/Admin: rebuild the comp-off ledger for an employee (or everyone in scope) from the
    credits + approved leave records, then resync the visible balance. Fixes historic rows
    where the register and the HR approval screen disagreed."""
    if current_user.get("role") not in ("hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can recalculate comp-off")
    body = body or {}
    employee_id = body.get("employee_id")
    if employee_id:
        emp_ids = [employee_id]
    else:
        q: dict = {}
        entity_id = body.get("entity_id") or (
            current_user.get("entity_id") if current_user.get("role") != "super_admin" else None)
        if entity_id:
            from helpers.entity_tree import get_descendant_entity_ids
            q["entity_id"] = {"$in": await get_descendant_entity_ids(entity_id)}
        emps = await db.employees.find(q, {"_id": 0, "employee_id": 1}).to_list(5000)
        emp_ids = [e["employee_id"] for e in emps]
        with_credits = set(await db.comp_off_credits.distinct("employee_id", {"employee_id": {"$in": emp_ids}}))
        emp_ids = [e for e in emp_ids if e in with_credits]
    results = []
    for eid in emp_ids:
        try:
            results.append(await comp_off.rebuild_from_leaves(eid))
        except Exception as e:
            logger.error(f"comp-off rebuild failed for {eid}: {e}")
    await log_audit(current_user, "comp_off_resync", "leave", None,
                    f"Recalculated comp-off ledger for {len(results)} employee(s)")
    return {"message": f"Comp-off recalculated for {len(results)} employee(s)", "results": results}


@router.get("/comp-off/register")
async def comp_off_register(entity_id: Optional[str] = None,
                            sort: Optional[str] = None,
                            department: Optional[str] = None,
                            format: Optional[str] = None,
                            current_user: dict = Depends(get_current_user)):
    """HR/Admin: every employee's comp-off credits with worked & expiry dates."""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "branch_admin", "principal", "dean"]:
        raise HTTPException(status_code=403, detail="Access denied")
    q: dict = {"is_active": {"$ne": False}}
    scope_entity = entity_id
    if role != "super_admin" and current_user.get("entity_id"):
        scope_entity = entity_id or current_user["entity_id"]
    if scope_entity:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope_entity)}
    employees = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1, "department": 1,
            "display_order": 1}).to_list(5000)
    emp_map = {e["employee_id"]: e for e in employees}
    emp_ids = list(emp_map.keys())
    await comp_off.expire_due_credits()
    credits = await db.comp_off_credits.find(
        {"employee_id": {"$in": emp_ids}}, {"_id": 0}).sort("expires_at", 1).to_list(5000)
    balances = await db.leave_balances.find(
        {"employee_id": {"$in": emp_ids},
         "leave_type": {"$regex": "compensatory", "$options": "i"}}, {"_id": 0}).to_list(5000)
    bal_map = {b["employee_id"]: b for b in balances}
    taken_leaves = await db.leave_requests.find(
        {"employee_id": {"$in": emp_ids}, "status": "approved",
         "leave_type": {"$regex": "compensatory", "$options": "i"}},
        {"_id": 0, "employee_id": 1, "days": 1, "paid_days": 1, "start_date": 1}).to_list(5000)
    taken_map: dict = {}
    for lv in taken_leaves:
        d = lv.get("paid_days") if lv.get("paid_days") is not None else lv.get("days", 0)
        taken_map[lv["employee_id"]] = taken_map.get(lv["employee_id"], 0) + float(d or 0)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    per_emp: dict = {}
    for c in credits:
        eid = c["employee_id"]
        exp = c.get("expires_at", "")
        days_left = None
        try:
            days_left = (datetime.fromisoformat(exp) - datetime.fromisoformat(today)).days
        except ValueError:
            pass
        used = round(float(c.get("consumed") or 0), 2)
        left = round(float(c.get("days") or 0) - used, 2)
        expired = bool(c.get("expired") or (days_left is not None and days_left < 0))
        if expired:
            status = "used" if left <= 0 else "expired"
        elif left <= 0:
            status = "used"
        elif days_left is not None and days_left <= 3:
            status = "expiring_soon"
        else:
            status = "active"
        per_emp.setdefault(eid, []).append({
            "credit_id": c.get("credit_id"), "worked_on": c.get("worked_on"),
            "credited_on": c.get("credited_on"), "days": c.get("days", 0),
            "used_days": used, "remaining_days": max(left, 0),
            "expires_at": exp, "days_left": days_left, "status": status})

    rows = []
    involved = set(per_emp.keys()) | set(bal_map.keys()) | set(taken_map.keys())
    for eid in involved:
        e = emp_map.get(eid)
        if not e:
            continue
        emp_credits = per_emp.get(eid, [])
        bal = bal_map.get(eid, {})
        raw = [c for c in credits if c["employee_id"] == eid]
        s = comp_off.summarise(raw, today)
        total_credited = s["credited"]
        taken = round(taken_map.get(eid, 0), 1)
        if not emp_credits and not taken and not (bal.get("balance") or 0) and not (bal.get("total") or 0):
            continue
        active_credited = round(sum(c["remaining_days"] for c in emp_credits if c["status"] in ("active", "expiring_soon")), 1)
        rows.append({
            "employee_id": eid,
            "employee_name": full_name(e) or eid,
            "department": e.get("department"),
            "display_order": e.get("display_order"),
            "credits": emp_credits,
            "total_credited": total_credited,
            "active_credited": active_credited,
            "taken_days": taken,
            "lapsed_days": s["lapsed"],
            "ledger_taken": s["consumed"],
            "in_sync": abs(s["consumed"] - comp_off.baseline_consumed(raw) - taken) < 0.01,
            "balance": s["available"],
            "total": round(total_credited - s["lapsed"], 2),
        })
    rows.sort(key=lambda r: (r["employee_name"] or "").lower())
    if department and department != "all":
        rows = [r for r in rows if (r.get("department") or "") == department]
    from helpers.excel import rows_to_xlsx, apply_sort
    rows = apply_sort(rows, sort or "employee_list")
    if format == "excel":
        return rows_to_xlsx(
            "Comp-Off Register",
            ["#", "Staff Name", "Emp ID", "Department", "Available Balance",
             "Worked Dates → Expiry", "Total Credited", "Taken", "Lapsed", "Remaining / Total"],
            [[i + 1, r["employee_name"], r["employee_id"], r["department"], r["balance"],
              "; ".join(
                  f"{c.get('worked_on') or c.get('credited_on')} ({c.get('days')}d"
                  + (f", taken {c.get('used_days')}d" if c.get('used_days') else "")
                  + f") exp {c.get('expires_at')}"
                  + (" LAPSED" if c.get('status') == 'expired' else " USED" if c.get('status') == 'used' else "")
                  for c in r["credits"]) or "No worked-date on record",
              r["total_credited"], r["taken_days"], r["lapsed_days"], f"{r['balance']} / {r['total']}"]
             for i, r in enumerate(rows)],
            "comp_off_register.xlsx")
    return rows



@router.get("/leaves/records-report")
async def leave_records_report(
    entity_id: Optional[str] = None,
    status: Optional[str] = "approved",
    department: Optional[str] = None,
    category: Optional[str] = None,
    leave_type: Optional[str] = None,
    month: Optional[str] = None,
    sort: Optional[str] = None,
    format: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Leave records report: employee, department, category, dates, reason, status."""
    role = current_user.get("role")
    if role in (None, "employee"):
        raise HTTPException(status_code=403, detail="Access denied")
    q: dict = {}
    scope = entity_id
    if role != "super_admin" and current_user.get("entity_id"):
        scope = entity_id or current_user["entity_id"]
    if scope:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope)}
    if status and status != "all":
        q["status"] = status
    if leave_type and leave_type != "all":
        q["leave_type"] = leave_type
    if month:
        last = 31
        q["start_date"] = {"$lte": f"{month}-{last}"}
        q["end_date"] = {"$gte": f"{month}-01"}
    leaves = await db.leave_requests.find(q, {"_id": 0}).sort("start_date", -1).to_list(2000)
    emp_ids = list({l.get("employee_id") for l in leaves})
    emps = {e["employee_id"]: e for e in await db.employees.find(
        {"employee_id": {"$in": emp_ids}},
        {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
         "department": 1, "category": 1, "designation": 1}).to_list(len(emp_ids) + 5)}
    rows = []
    for l in leaves:
        e = emps.get(l.get("employee_id"), {})
        dept = e.get("department") or l.get("department") or ""
        cat = e.get("category") or ""
        if department and department != "all" and dept != department:
            continue
        if category and category != "all" and cat != category:
            continue
        rows.append({
            "leave_id": l.get("leave_id"),
            "employee_id": l.get("employee_id"),
            "employee_name": full_name(e) or l.get("employee_name") or l.get("employee_id"),
            "department": dept, "category": cat, "designation": e.get("designation") or "",
            "leave_type": l.get("leave_type"), "start_date": l.get("start_date"),
            "end_date": l.get("end_date"), "days": l.get("days"),
            "paid_days": l.get("paid_days"), "unpaid_days": l.get("unpaid_days"),
            "partial_approval": l.get("partial_approval"),
            "reason": l.get("reason", ""), "status": l.get("status"),
        })
    departments = sorted({r["department"] for r in rows if r["department"]})
    categories = sorted({r["category"] for r in rows if r["category"]})
    from helpers.excel import rows_to_xlsx, apply_sort
    rows = apply_sort(rows, sort, date_key="start_date")
    if format == "excel":
        return rows_to_xlsx(
            "Leave Records Report",
            ["#", "Employee", "Emp ID", "Department", "Category", "Leave Type", "From", "To", "Days", "Reason", "Status"],
            [[i + 1, r["employee_name"], r["employee_id"], r["department"], r["category"], r["leave_type"],
              r["start_date"], r["end_date"], r["days"], r["reason"], r["status"]] for i, r in enumerate(rows)],
            "leave_records.xlsx")
    return {"rows": rows, "departments": departments, "categories": categories}

