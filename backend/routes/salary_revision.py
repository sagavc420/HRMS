from fastapi import APIRouter, HTTPException, Depends
from typing import Optional
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user, require_permission
from models import SALARY_FIELDS, SalaryRevisionAction, SalaryRevisionCreate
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
    sort: Optional[str] = None,
    format: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List salary revisions. Finance/HR/Principal/Admin can view."""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "principal"):
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}
    # Scope to entity (with descendants) for non-super-admin
    scope = None
    if role not in ("super_admin", "admin"):
        scope = current_user.get("entity_id")
    elif entity_id:
        scope = entity_id
    if scope:
        from helpers.entity_tree import get_descendant_entity_ids
        query["entity_id"] = {"$in": await get_descendant_entity_ids(scope)}

    if status:
        query["status"] = status
    if employee_id:
        query["employee_id"] = employee_id

    revisions = (
        await db.salary_revisions.find(query, {"_id": 0})
        .sort("created_at", -1)
        .to_list(500)
    )
    from helpers.excel import rows_to_xlsx, apply_sort
    revisions = apply_sort(revisions, sort, date_key="created_at")
    if format == "excel":
        def change_text(r):
            if r.get("salary_type") == "consolidated":
                return f"{r.get('old_consolidated')} -> {r.get('new_consolidated')}"
            return (f"Basic {r.get('old_basic')} -> {r.get('new_basic')} ({r.get('basic_pct', 0)}%); "
                    f"AGP {r.get('old_agp')} -> {r.get('new_agp')} (+{r.get('agp_add', 0)})")
        return rows_to_xlsx(
            "Salary Revisions",
            ["#", "Employee", "Emp ID", "Department", "Category", "Type", "Revision",
             "Effective From", "Status", "Applied", "Proposed By", "Verified By", "Finalized By"],
            [[i + 1, r.get("employee_name"), r.get("employee_id"), r.get("department"), r.get("category"),
              r.get("salary_type"), change_text(r), r.get("effective_month"),
              (r.get("status") or "").replace("_", " "), "Yes" if r.get("applied") else "No",
              r.get("proposed_by_name", ""), r.get("verified_by_name", ""), r.get("finalized_by_name", "")]
             for i, r in enumerate(revisions)],
            "salary_revisions.xlsx")
    return revisions


@router.get("/salary-revisions/staff")
async def salary_revision_staff(salary_type: str, entity_id: Optional[str] = None,
                                current_user: dict = Depends(get_current_user)):
    """Staff list with current salary values for the revision screen."""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "principal", "branch_admin"):
        raise HTTPException(status_code=403, detail="Access denied")
    q: dict = {"is_active": {"$ne": False}, "salary_type": salary_type}
    scope = entity_id
    if role not in ("super_admin", "admin") and current_user.get("entity_id"):
        scope = entity_id or current_user["entity_id"]
    if scope:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope)}
    emps = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1, "department": 1,
            "category": 1, "designation": 1, "basic_salary": 1, "agp": 1,
            "consolidated_salary": 1, "display_order": 1}).to_list(5000)
    emps.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower()))
    active = await db.salary_revisions.find(
        {"employee_id": {"$in": [e["employee_id"] for e in emps]},
         "status": {"$in": ["pending_verification", "verified"]}},
        {"_id": 0, "employee_id": 1}).to_list(5000)
    active_ids = {a["employee_id"] for a in active}
    return [{
        "employee_id": e["employee_id"],
        "employee_name": f"{e.get('first_name', '')} {e.get('last_name', '')}".strip(),
        "department": e.get("department"), "category": e.get("category"),
        "designation": e.get("designation"),
        "basic_salary": e.get("basic_salary") or 0, "agp": e.get("agp") or 0,
        "consolidated_salary": e.get("consolidated_salary") or 0,
        "has_active_revision": e["employee_id"] in active_ids,
    } for e in emps]


@router.post("/salary-revisions/bulk")
async def create_bulk_salary_revisions(body: dict, current_user: dict = Depends(get_current_user)):
    """Create revisions for many staff at once.
    Body: {effective_month: 'YYYY-MM', reason?, revisions: [
       {employee_id, basic_pct?, agp_add?, revised_consolidated?} ]}"""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only Finance/HR/Admin can propose salary revisions")
    effective_month = (body.get("effective_month") or "").strip()
    if len(effective_month) != 7:
        raise HTTPException(status_code=400, detail="effective_month must be YYYY-MM")
    items = body.get("revisions") or []
    if not items:
        raise HTTPException(status_code=400, detail="No revisions supplied")
    emp_ids = [i.get("employee_id") for i in items]
    emps = {e["employee_id"]: e for e in await db.employees.find(
        {"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(len(emp_ids) + 5)}
    existing_active = {a["employee_id"] for a in await db.salary_revisions.find(
        {"employee_id": {"$in": emp_ids}, "status": {"$in": ["pending_verification", "verified"]}},
        {"_id": 0, "employee_id": 1}).to_list(5000)}
    created, skipped = [], []
    now = datetime.now(timezone.utc).isoformat()
    for it in items:
        eid = it.get("employee_id")
        emp = emps.get(eid)
        if not emp:
            skipped.append({"employee_id": eid, "reason": "Employee not found"})
            continue
        if eid in existing_active:
            skipped.append({"employee_id": eid, "reason": "Already has a pending/verified revision"})
            continue
        stype = emp.get("salary_type", "breakdown")
        doc = {
            "revision_id": f"rev_{uuid.uuid4().hex[:10]}",
            "employee_id": eid,
            "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "entity_id": emp.get("entity_id"),
            "department": emp.get("department", ""),
            "category": emp.get("category", ""),
            "designation": emp.get("designation", ""),
            "salary_type": stype,
            "effective_month": effective_month,
            "reason": body.get("reason") or it.get("reason") or "",
            "status": "pending_verification",
            "applied": False,
            "proposed_by": current_user.get("user_id"),
            "proposed_by_name": current_user.get("name", current_user.get("email", "")),
            "created_at": now, "updated_at": now,
        }
        if stype == "consolidated":
            new_sal = it.get("revised_consolidated")
            if new_sal is None or float(new_sal) <= 0:
                skipped.append({"employee_id": eid, "reason": "Revised consolidated salary missing"})
                continue
            doc["old_consolidated"] = float(emp.get("consolidated_salary") or 0)
            doc["new_consolidated"] = round(float(new_sal), 0)
        else:
            basic_pct = float(it.get("basic_pct") or 0)
            agp_add = float(it.get("agp_add") or 0)
            if basic_pct == 0 and agp_add == 0:
                skipped.append({"employee_id": eid, "reason": "No Basic % or AGP value entered"})
                continue
            old_basic = float(emp.get("basic_salary") or 0)
            old_agp = float(emp.get("agp") or 0)
            doc["basic_pct"] = basic_pct
            doc["agp_add"] = agp_add
            doc["old_basic"] = old_basic
            doc["old_agp"] = old_agp
            doc["new_basic"] = round(old_basic * (1 + basic_pct / 100), 0)
            doc["new_agp"] = round(old_agp + agp_add, 0)
        await db.salary_revisions.insert_one(doc)
        doc.pop("_id", None)
        created.append(doc)
    if created:
        await log_audit(current_user, "propose", "salary_revision", "bulk",
                        f"Proposed {len(created)} salary revision(s), effective {effective_month}")
    return {"created": len(created), "skipped": skipped, "revisions": created}


@router.post("/salary-revisions/verify")
async def verify_salary_revisions(body: dict, current_user: dict = Depends(get_current_user)):
    """Mark pending revisions as VERIFIED. Body: {revision_ids: [...]}"""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can verify")
    ids = body.get("revision_ids") or []
    if not ids:
        raise HTTPException(status_code=400, detail="revision_ids required")
    r = await db.salary_revisions.update_many(
        {"revision_id": {"$in": ids}, "status": "pending_verification"},
        {"$set": {"status": "verified", "verified_by": current_user.get("user_id"),
                  "verified_by_name": current_user.get("name", current_user.get("email", "")),
                  "verified_at": datetime.now(timezone.utc).isoformat(),
                  "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_audit(current_user, "verify", "salary_revision", "bulk", f"Verified {r.modified_count} salary revision(s)")
    return {"verified": r.modified_count, "message": f"{r.modified_count} revision(s) verified"}


async def _apply_revision_to_employee(rev: dict):
    if rev.get("salary_type") == "consolidated":
        set_fields = {"consolidated_salary": rev.get("new_consolidated")}
    else:
        set_fields = {"basic_salary": rev.get("new_basic"), "agp": rev.get("new_agp")}
    set_fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.employees.update_one({"employee_id": rev["employee_id"]}, {"$set": set_fields})
    await db.salary_revisions.update_one(
        {"revision_id": rev["revision_id"]},
        {"$set": {"applied": True, "applied_at": datetime.now(timezone.utc).isoformat()}})


async def apply_due_revisions(month: str, entity_id: Optional[str] = None):
    """Apply finalized-but-unapplied revisions whose effective month has arrived.
    Called by payroll generation so revisions kick in from their effective month."""
    q = {"status": "finalized", "applied": False, "effective_month": {"$lte": month}}
    if entity_id:
        q["entity_id"] = entity_id
    due = await db.salary_revisions.find(q, {"_id": 0}).to_list(1000)
    for rev in due:
        await _apply_revision_to_employee(rev)
    return len(due)


@router.post("/salary-revisions/finalize")
async def finalize_salary_revisions(body: dict, current_user: dict = Depends(get_current_user)):
    """Finalize & LOCK verified revisions. Body: {revision_ids: [...]}
    If the effective month has already arrived the new salary is applied to the
    employee master immediately; otherwise it auto-applies when that month's
    payroll is generated."""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can finalize")
    ids = body.get("revision_ids") or []
    if not ids:
        raise HTTPException(status_code=400, detail="revision_ids required")
    revs = await db.salary_revisions.find(
        {"revision_id": {"$in": ids}, "status": "verified"}, {"_id": 0}).to_list(1000)
    if not revs:
        raise HTTPException(status_code=400, detail="No VERIFIED revisions in selection — verify first")
    now_iso = datetime.now(timezone.utc).isoformat()
    current_month = datetime.now(timezone.utc).strftime("%Y-%m")
    applied_now = 0
    for rev in revs:
        await db.salary_revisions.update_one(
            {"revision_id": rev["revision_id"]},
            {"$set": {"status": "finalized", "locked": True,
                      "finalized_by": current_user.get("user_id"),
                      "finalized_by_name": current_user.get("name", current_user.get("email", "")),
                      "finalized_at": now_iso, "updated_at": now_iso}})
        rev["status"] = "finalized"
        if rev.get("effective_month", "9999-99") <= current_month:
            await _apply_revision_to_employee(rev)
            applied_now += 1
    await log_audit(current_user, "finalize", "salary_revision", "bulk",
                    f"Finalized {len(revs)} salary revision(s); {applied_now} applied to master immediately")
    return {"finalized": len(revs), "applied_now": applied_now,
            "message": f"{len(revs)} revision(s) finalized & locked"
                       + (f" — {applied_now} applied to salary master now" if applied_now else
                          " — will apply automatically from the effective month")}


@router.delete("/salary-revisions/{revision_id}")
async def delete_salary_revision(revision_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a revision that is not yet finalized."""
    role = current_user.get("role")
    if role not in ("finance", "hr", "admin", "super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Access denied")
    rev = await db.salary_revisions.find_one({"revision_id": revision_id}, {"_id": 0})
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")
    if rev.get("status") == "finalized":
        raise HTTPException(status_code=400, detail="Finalized revisions are locked and cannot be deleted")
    await db.salary_revisions.delete_one({"revision_id": revision_id})
    await log_audit(current_user, "delete", "salary_revision", revision_id,
                    f"Deleted salary revision for {rev.get('employee_name')}")
    return {"message": "Revision deleted"}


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
