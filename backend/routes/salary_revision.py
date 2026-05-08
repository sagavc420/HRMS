from fastapi import APIRouter, HTTPException, Depends
from typing import Optional
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user, require_permission
from config import *
from models import *
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()

SALARY_COMPONENT_LABELS = {
    "basic_salary": "Basic Salary",
    "gross_salary": "Gross Salary",
    "agp": "AGP",
    "da": "DA",
    "hra": "HRA",
    "cla": "CLA",
    "other_allowance": "Other Allowance",
    "provident_fund": "Provident Fund",
    "profession_tax": "Profession Tax",
    "bus": "Bus",
    "accommodation": "Accommodation",
    "tds": "TDS",
    "localmart": "LocalMart",
    "other_deduction": "Other Deduction",
    "pay_scale": "Pay Scale",
    "designation": "Designation",
}


@router.post("/salary-revisions")
async def create_salary_revision(
    data: SalaryRevisionCreate,
    current_user: dict = Depends(get_current_user),
):
    """Finance/HR proposes a salary revision for an employee."""
    if current_user.get("role") not in ("finance", "hr", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only Finance/HR can propose salary revisions")

    emp = await db.employees.find_one({"employee_id": data.employee_id, "is_active": True}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Snapshot current salary values
    current_salary = {}
    for field in SALARY_FIELDS:
        current_salary[field] = emp.get(field)

    # Validate proposed changes only contain allowed fields
    for key in data.proposed_changes:
        if key not in SALARY_FIELDS:
            raise HTTPException(status_code=400, detail=f"Invalid salary field: {key}")

    revision = {
        "revision_id": f"rev_{uuid.uuid4().hex[:10]}",
        "employee_id": data.employee_id,
        "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}",
        "entity_id": data.entity_id,
        "department": emp.get("department", ""),
        "current_salary": current_salary,
        "proposed_changes": data.proposed_changes,
        "effective_date": data.effective_date,
        "reason": data.reason,
        "status": "pending",
        "proposed_by": current_user.get("user_id"),
        "proposed_by_email": current_user.get("email"),
        "proposed_by_role": current_user.get("role"),
        "approval_log": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    await db.salary_revisions.insert_one(revision)
    revision.pop("_id", None)

    await log_audit(
        current_user, "propose", "salary_revision", revision["revision_id"],
        f"Proposed salary revision for {revision['employee_name']} ({data.employee_id})"
    )
    return revision


@router.get("/salary-revisions")
async def list_salary_revisions(
    entity_id: Optional[str] = None,
    status: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List salary revisions. Finance/HR/Principal/Admin can view."""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "principal"):
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}
    # Scope to entity for non-super-admin
    if role not in ("super_admin", "admin"):
        query["entity_id"] = current_user.get("entity_id")
    elif entity_id:
        query["entity_id"] = entity_id

    if status:
        query["status"] = status
    if employee_id:
        query["employee_id"] = employee_id

    revisions = (
        await db.salary_revisions.find(query, {"_id": 0})
        .sort("created_at", -1)
        .to_list(500)
    )
    return revisions


@router.get("/salary-revisions/{revision_id}")
async def get_salary_revision(
    revision_id: str,
    current_user: dict = Depends(get_current_user),
):
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "principal"):
        raise HTTPException(status_code=403, detail="Access denied")

    rev = await db.salary_revisions.find_one({"revision_id": revision_id}, {"_id": 0})
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    return rev


@router.post("/salary-revisions/{revision_id}/action")
async def action_salary_revision(
    revision_id: str,
    action_data: SalaryRevisionAction,
    current_user: dict = Depends(get_current_user),
):
    """Principal/Admin approves or rejects a salary revision."""
    role = current_user.get("role")
    if role not in ("principal", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only Principal/Admin can approve/reject salary revisions")

    rev = await db.salary_revisions.find_one({"revision_id": revision_id}, {"_id": 0})
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    if rev["status"] != "pending":
        raise HTTPException(status_code=400, detail=f"Revision is already {rev['status']}")

    action = action_data.action.lower()
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'")

    log_entry = {
        "user_id": current_user.get("user_id"),
        "email": current_user.get("email"),
        "role": role,
        "action": action,
        "comment": action_data.comment or "",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    new_status = "approved" if action == "approve" else "rejected"
    update = {
        "$set": {
            "status": new_status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        "$push": {"approval_log": log_entry},
    }

    await db.salary_revisions.update_one({"revision_id": revision_id}, update)

    # If approved — apply changes to the employee record
    if action == "approve":
        set_fields = {}
        for field, value in rev["proposed_changes"].items():
            if field in SALARY_FIELDS:
                set_fields[field] = value
        set_fields["updated_at"] = datetime.now(timezone.utc).isoformat()

        await db.employees.update_one(
            {"employee_id": rev["employee_id"]},
            {"$set": set_fields},
        )

    await log_audit(
        current_user, f"salary_revision_{action}", "salary_revision", revision_id,
        f"Salary revision {action}d for {rev['employee_name']} ({rev['employee_id']})"
    )

    return {
        "message": f"Salary revision {action}d successfully",
        "status": new_status,
        "employee_id": rev["employee_id"],
    }
