from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from config import LEAVE_TYPES
from models import Employee
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()


# ==================== META — Department & HOD lookups for the Create Job form ====================

@router.get("/recruitment/meta/departments")
async def rc_meta_departments(current_user: dict = Depends(get_current_user)):
    """Distinct department names drawn from employees + previous job postings.
    Used to pre-populate the chip input on the Create Job form so HR cannot typo
    a department name (preventing department-mismatch routing bugs)."""
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr", "branch_admin", "principal", "director"):
        raise HTTPException(status_code=403, detail="Not authorized")

    # Optional scope by institute/branch for non-super-admin
    scope_filter: Dict[str, Any] = {}
    if role != "super_admin" and current_user.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        ids = await get_descendant_entity_ids(current_user["entity_id"])
        scope_filter["entity_id"] = {"$in": ids}

    emp_depts = await db.employees.distinct("department", scope_filter)
    job_depts_a = await db.recruitment_jobs.distinct("department", scope_filter)
    # job.departments is an array — distinct unwinds automatically
    job_depts_b = await db.recruitment_jobs.distinct("departments", scope_filter)

    seen = set()
    out = []
    for src in (emp_depts, job_depts_a, job_depts_b):
        for d in (src or []):
            if not d:
                continue
            key = str(d).strip()
            if not key:
                continue
            lk = key.lower()
            if lk in seen:
                continue
            seen.add(lk)
            out.append(key)
    out.sort(key=lambda s: s.lower())
    return {"departments": out}


@router.get("/recruitment/meta/hods")
async def rc_meta_hods(current_user: dict = Depends(get_current_user)):
    """List of HOD users (users with role='hod') the current user is allowed to assign
    a job to. Returns name, email, department, entity_id, employee_id. Used by the
    'Assign HOD' dropdown on the Create Job form."""
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized")

    query: Dict[str, Any] = {"role": "hod", "is_active": True}
    if role != "super_admin" and current_user.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        ids = await get_descendant_entity_ids(current_user["entity_id"])
        query["entity_id"] = {"$in": ids}

    hods = await db.users.find(query, {"_id": 0, "user_id": 1, "email": 1, "name": 1, "department": 1, "entity_id": 1}).to_list(500)

    # Enrich with employee_id so the Create Job form can store it as assigned_hod_employee_id
    emails = [(h.get("email") or "").lower() for h in hods if h.get("email")]
    emp_lookup: Dict[str, Dict[str, Any]] = {}
    if emails:
        emps = await db.employees.find(
            {"email": {"$in": emails}},
            {"_id": 0, "employee_id": 1, "email": 1, "department": 1, "first_name": 1, "last_name": 1}
        ).to_list(1000)
        for e in emps:
            emp_lookup[(e.get("email") or "").lower()] = e

    out = []
    for h in hods:
        emp = emp_lookup.get((h.get("email") or "").lower(), {})
        out.append({
            "user_id": h.get("user_id"),
            "employee_id": emp.get("employee_id", ""),
            "email": h.get("email"),
            "name": h.get("name") or (f"{emp.get('first_name','').strip()} {emp.get('last_name','').strip()}".strip() or h.get("email")),
            "department": emp.get("department") or h.get("department") or "",
            "entity_id": h.get("entity_id", ""),
        })
    out.sort(key=lambda x: (x["department"].lower() if x.get("department") else "", (x.get("name") or "").lower()))
    return {"hods": out}


# ==================== ACADEMIC ATS (Applicant Tracking System) ====================

ATS_PIPELINE_STAGES = ["Applied", "Screening", "Credential_Review", "Demo_Lecture", "Interview", "Offer", "Hired"]


@router.get("/recruitment/teaching-meta")
async def rc_teaching_meta(current_user: dict = Depends(get_current_user)):
    """Returns the wing → designation catalog used by the Create Teaching Job form."""
    return {
        "wings": [
            {"value": "Diploma (Polytechnic)", "designations": ["Lecturer"]},
            {"value": "Degree", "designations": ["Professor", "Associate Professor", "Assistant Professor"]},
        ],
        "allow_custom_designation": True,
    }

@router.post("/ats/positions")
async def create_ats_position(request: Request, current_user: dict = Depends(get_current_user)):
    """Create a new job posting position"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can create positions")
    body = await request.json()
    entity_id = body.get("entity_id") or current_user.get("entity_id", "")
    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0, "name": 1})
    position = {
        "position_id": f"pos_{uuid.uuid4().hex[:10]}",
        "title": body.get("title", ""),
        "entity_id": entity_id,
        "entity_name": entity.get("name", "") if entity else "",
        "department": body.get("department", ""),
        "vacancies": body.get("vacancies", 1),
        "deadline": body.get("deadline", ""),
        "status": "Open",
        "requirements": body.get("requirements", []),
        "min_experience": body.get("min_experience", 0),
        "description": body.get("description", ""),
        "candidates_count": 0,
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.ats_positions.insert_one(position)
    position.pop("_id", None)
    await log_audit(current_user, "create", "ats_position", position["position_id"], f"Created ATS position: {body.get('title')}")
    return position

@router.get("/ats/positions")
async def get_ats_positions(entity_id: Optional[str] = None, status: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    if status:
        query["status"] = status
    positions = await db.ats_positions.find(query, {"_id": 0}).sort("created_at", -1).to_list(200)
    # Update candidate counts
    for p in positions:
        p["candidates_count"] = await db.ats_candidates.count_documents({"position_id": p["position_id"]})
    return positions

@router.put("/ats/positions/{position_id}")
async def update_ats_position(position_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin")
    body = await request.json()
    allowed = {"title", "department", "vacancies", "deadline", "status", "requirements", "min_experience", "description"}
    update = {k: v for k, v in body.items() if k in allowed}
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.ats_positions.update_one({"position_id": position_id}, {"$set": update})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Position not found")
    pos = await db.ats_positions.find_one({"position_id": position_id}, {"_id": 0})
    return pos

@router.delete("/ats/positions/{position_id}")
async def delete_ats_position(position_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin")
    await db.ats_positions.delete_one({"position_id": position_id})
    await db.ats_candidates.delete_many({"position_id": position_id})
    return {"message": "Position and candidates deleted"}

@router.post("/ats/candidates")
async def add_ats_candidate(request: Request, current_user: dict = Depends(get_current_user)):
    """Add a candidate to a position"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "hod"]:
        raise HTTPException(status_code=403, detail="Access denied")
    body = await request.json()
    position_id = body.get("position_id")
    pos = await db.ats_positions.find_one({"position_id": position_id}, {"_id": 0})
    if not pos:
        raise HTTPException(status_code=404, detail="Position not found")

    cred = body.get("academic_credentials", {})
    candidate = {
        "candidate_id": f"cand_{uuid.uuid4().hex[:10]}",
        "position_id": position_id,
        "name": body.get("name", ""),
        "email": body.get("email", ""),
        "phone": body.get("phone", ""),
        "pipeline_stage": "Applied",
        "academic_credentials": {
            "highest_qualification": cred.get("highest_qualification", ""),
            "phd_status": cred.get("phd_status", "None"),
            "experience_years": cred.get("experience_years", 0),
            "publications": cred.get("publications", 0),
            "certifications": cred.get("certifications", []),
            "specializations": cred.get("specializations", []),
        },
        "stage_history": [{"stage": "Applied", "at": datetime.now(timezone.utc).isoformat(), "by": current_user.get("name", "")}],
        "rejected": False,
        "reject_reason": "",
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.ats_candidates.insert_one(candidate)
    candidate.pop("_id", None)
    return candidate

@router.get("/ats/positions/{position_id}/candidates")
async def get_position_candidates(position_id: str, current_user: dict = Depends(get_current_user)):
    candidates = await db.ats_candidates.find({"position_id": position_id}, {"_id": 0}).sort("applied_at", -1).to_list(500)
    return candidates

@router.get("/ats/candidates/{candidate_id}")
async def get_ats_candidate(candidate_id: str, current_user: dict = Depends(get_current_user)):
    cand = await db.ats_candidates.find_one({"candidate_id": candidate_id}, {"_id": 0})
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    # Get evaluations
    evals = await db.ats_evaluations.find({"candidate_id": candidate_id}, {"_id": 0}).sort("created_at", -1).to_list(50)
    cand["evaluations"] = evals
    return cand

@router.put("/ats/candidates/{candidate_id}/advance")
async def advance_ats_candidate(candidate_id: str, current_user: dict = Depends(get_current_user)):
    """Advance candidate to next pipeline stage"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "hod", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    cand = await db.ats_candidates.find_one({"candidate_id": candidate_id}, {"_id": 0})
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    if cand.get("rejected"):
        raise HTTPException(status_code=400, detail="Cannot advance rejected candidate")
    current_stage = cand.get("pipeline_stage", "Applied")
    if current_stage not in ATS_PIPELINE_STAGES:
        raise HTTPException(status_code=400, detail="Invalid current stage")
    idx = ATS_PIPELINE_STAGES.index(current_stage)
    if idx >= len(ATS_PIPELINE_STAGES) - 1:
        raise HTTPException(status_code=400, detail="Already at final stage")
    next_stage = ATS_PIPELINE_STAGES[idx + 1]
    history_entry = {"stage": next_stage, "at": datetime.now(timezone.utc).isoformat(), "by": current_user.get("name", "")}
    await db.ats_candidates.update_one({"candidate_id": candidate_id}, {
        "$set": {"pipeline_stage": next_stage, "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"stage_history": history_entry}
    })
    return {"message": f"Advanced to {next_stage}", "new_stage": next_stage}

@router.put("/ats/candidates/{candidate_id}/reject")
async def reject_ats_candidate(candidate_id: str, reason: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Reject a candidate"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "hod", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    cand = await db.ats_candidates.find_one({"candidate_id": candidate_id}, {"_id": 0})
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    history_entry = {"stage": "Rejected", "at": datetime.now(timezone.utc).isoformat(), "by": current_user.get("name", ""), "reason": reason or ""}
    await db.ats_candidates.update_one({"candidate_id": candidate_id}, {
        "$set": {"rejected": True, "reject_reason": reason or "", "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"stage_history": history_entry}
    })
    return {"message": "Candidate rejected"}

@router.post("/ats/evaluations")
async def add_ats_evaluation(request: Request, current_user: dict = Depends(get_current_user)):
    """Add a demo lecture evaluation for a candidate"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "hod", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    body = await request.json()
    candidate_id = body.get("candidate_id")
    cand = await db.ats_candidates.find_one({"candidate_id": candidate_id}, {"_id": 0})
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    scores = body.get("scores", {})
    evaluation = {
        "evaluation_id": f"eval_{uuid.uuid4().hex[:10]}",
        "candidate_id": candidate_id,
        "position_id": cand.get("position_id"),
        "evaluator_name": current_user.get("name", ""),
        "evaluator_role": current_user.get("role", ""),
        "scores": {
            "topic_knowledge": scores.get("topic_knowledge", 0),
            "presentation": scores.get("presentation", 0),
            "interaction": scores.get("interaction", 0),
            "pedagogy": scores.get("pedagogy", 0),
            "overall": scores.get("overall", 0),
        },
        "comments": body.get("comments", ""),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.ats_evaluations.insert_one(evaluation)
    evaluation.pop("_id", None)
    return evaluation

@router.get("/ats/evaluations/{candidate_id}")
async def get_ats_evaluations(candidate_id: str, current_user: dict = Depends(get_current_user)):
    evals = await db.ats_evaluations.find({"candidate_id": candidate_id}, {"_id": 0}).sort("created_at", -1).to_list(50)
    return evals


# ==================== RECRUITMENT & ONBOARDING ====================

RECRUITMENT_STATUSES = ["Draft", "HOD_Pending", "Principal_Pending", "Approved", "Onboarding_Sent", "Completed", "Rejected"]

@router.post("/recruitments")
async def create_recruitment(
    candidate_name: str, position: str, department: str,
    entity_id: str, email: Optional[str] = None, phone: Optional[str] = None,
    qualifications: Optional[str] = None, experience_years: Optional[int] = 0,
    notes: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """HR creates a new recruitment request"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can create recruitment requests")
    
    recruitment = {
        "recruitment_id": f"rec_{uuid.uuid4().hex[:12]}",
        "candidate_name": candidate_name, "position": position,
        "department": department, "entity_id": entity_id,
        "email": email, "phone": phone,
        "qualifications": qualifications, "experience_years": experience_years,
        "notes": notes, "status": "Draft",
        "approval_logs": [],
        "onboarding_token": None, "onboarding_data": None,
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.recruitments.insert_one(recruitment)
    recruitment.pop("_id", None)
    return recruitment

@router.get("/recruitments")
async def get_recruitments(
    entity_id: Optional[str] = None, status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get recruitment requests based on role"""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "hod", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and role != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    if role == "hod":
        query["department"] = current_user.get("department")
        query["status"] = {"$in": ["HOD_Pending", "Principal_Pending", "Approved", "Onboarding_Sent", "Completed", "Rejected"]}
    elif role == "principal":
        query["status"] = {"$in": ["Principal_Pending", "Approved", "Onboarding_Sent", "Completed", "Rejected"]}
    
    if status:
        query["status"] = status
    
    recs = await db.recruitments.find(query, {"_id": 0}).sort("created_at", -1).to_list(200)
    return recs

@router.get("/recruitments/stats")
async def get_recruitment_stats(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get recruitment pipeline stats"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    all_recs = await db.recruitments.find(query, {"_id": 0, "status": 1}).to_list(1000)
    stats = {}
    for s in RECRUITMENT_STATUSES:
        stats[s] = sum(1 for r in all_recs if r.get("status") == s)
    stats["total"] = len(all_recs)
    return stats

@router.get("/recruitments/{recruitment_id}")
async def get_recruitment(recruitment_id: str, current_user: dict = Depends(get_current_user)):
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Recruitment not found")
    return rec

@router.put("/recruitments/{recruitment_id}")
async def update_recruitment(
    recruitment_id: str, candidate_name: Optional[str] = None,
    position: Optional[str] = None, department: Optional[str] = None,
    email: Optional[str] = None, phone: Optional[str] = None,
    qualifications: Optional[str] = None, experience_years: Optional[int] = None,
    notes: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Update draft recruitment"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can update")
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Not found")
    if rec["status"] not in ["Draft", "Rejected"]:
        raise HTTPException(status_code=400, detail="Can only edit Draft or Rejected recruitments")
    updates = {"updated_at": datetime.now(timezone.utc).isoformat()}
    for k, v in {"candidate_name": candidate_name, "position": position, "department": department, "email": email, "phone": phone, "qualifications": qualifications, "experience_years": experience_years, "notes": notes}.items():
        if v is not None:
            updates[k] = v
    await db.recruitments.update_one({"recruitment_id": recruitment_id}, {"$set": updates})
    return {"message": "Updated"}

@router.put("/recruitments/{recruitment_id}/submit")
async def submit_recruitment(recruitment_id: str, current_user: dict = Depends(get_current_user)):
    """HR submits Draft -> HOD_Pending"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can submit")
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Not found")
    if rec["status"] not in ["Draft", "Rejected"]:
        raise HTTPException(status_code=400, detail=f"Cannot submit from status '{rec['status']}'")
    
    log = {"action": "submitted", "from": rec["status"], "to": "HOD_Pending", "by": current_user.get("name",""), "user_id": current_user.get("user_id"), "at": datetime.now(timezone.utc).isoformat()}
    await db.recruitments.update_one({"recruitment_id": recruitment_id}, {
        "$set": {"status": "HOD_Pending", "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"approval_logs": log}
    })
    return {"message": "Submitted for HOD assessment", "status": "HOD_Pending"}

@router.put("/recruitments/{recruitment_id}/hod-review")
async def hod_review_recruitment(
    recruitment_id: str, action: str, comment: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """HOD approves/rejects recruitment. action: approve | reject"""
    if current_user.get("role") not in ["hod", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HOD can assess")
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Not found")
    if rec["status"] != "HOD_Pending":
        raise HTTPException(status_code=400, detail=f"HOD cannot review in status '{rec['status']}'")
    
    new_status = "Principal_Pending" if action == "approve" else "Rejected"
    log = {"action": f"hod_{action}", "from": "HOD_Pending", "to": new_status, "by": current_user.get("name",""), "user_id": current_user.get("user_id"), "comment": comment or "", "at": datetime.now(timezone.utc).isoformat()}
    await db.recruitments.update_one({"recruitment_id": recruitment_id}, {
        "$set": {"status": new_status, "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"approval_logs": log}
    })
    return {"message": f"HOD {'approved' if action == 'approve' else 'rejected'}", "status": new_status}

@router.put("/recruitments/{recruitment_id}/principal-review")
async def principal_review_recruitment(
    recruitment_id: str, action: str, comment: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Principal approves/rejects. STATE GATE: Must be Principal_Pending (HOD must have cleared)"""
    if current_user.get("role") not in ["principal", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only Principal can approve")
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Not found")
    if rec["status"] != "Principal_Pending":
        raise HTTPException(status_code=400, detail=f"Principal cannot review in status '{rec['status']}'. HOD must clear first.")
    
    # STATE GATE: Verify HOD has approved
    hod_approved = any(l.get("action") == "hod_approve" for l in rec.get("approval_logs", []))
    if not hod_approved:
        raise HTTPException(status_code=400, detail="Cannot approve: HOD assessment not found")
    
    new_status = "Approved" if action == "approve" else "Rejected"
    log = {"action": f"principal_{action}", "from": "Principal_Pending", "to": new_status, "by": current_user.get("name",""), "user_id": current_user.get("user_id"), "comment": comment or "", "at": datetime.now(timezone.utc).isoformat()}
    
    update_set = {"status": new_status, "updated_at": datetime.now(timezone.utc).isoformat()}
    
    # Generate onboarding token if approved
    if action == "approve":
        token = uuid.uuid4().hex
        update_set["onboarding_token"] = token
        update_set["status"] = "Approved"
        log["to"] = "Approved"
    
    await db.recruitments.update_one({"recruitment_id": recruitment_id}, {
        "$set": update_set, "$push": {"approval_logs": log}
    })
    
    result = {"message": f"Principal {'approved' if action == 'approve' else 'rejected'}", "status": new_status}
    if action == "approve":
        result["onboarding_token"] = update_set.get("onboarding_token")
    return result

@router.put("/recruitments/{recruitment_id}/send-onboarding")
async def send_onboarding_link(recruitment_id: str, current_user: dict = Depends(get_current_user)):
    """HR sends onboarding link to candidate"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR can send onboarding link")
    rec = await db.recruitments.find_one({"recruitment_id": recruitment_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Not found")
    if rec["status"] != "Approved":
        raise HTTPException(status_code=400, detail="Can only send link for Approved recruitments")
    
    token = rec.get("onboarding_token") or uuid.uuid4().hex
    log = {"action": "onboarding_sent", "from": "Approved", "to": "Onboarding_Sent", "by": current_user.get("name",""), "user_id": current_user.get("user_id"), "at": datetime.now(timezone.utc).isoformat()}
    await db.recruitments.update_one({"recruitment_id": recruitment_id}, {
        "$set": {"status": "Onboarding_Sent", "onboarding_token": token, "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"approval_logs": log}
    })
    return {"message": "Onboarding link ready", "token": token, "link": f"/onboarding/{token}"}

# PUBLIC onboarding endpoints (no auth required)
@router.get("/onboarding/{token}")
async def get_onboarding_info(token: str):
    """Public: Get recruitment info for onboarding form"""
    rec = await db.recruitments.find_one({"onboarding_token": token}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Invalid onboarding link")
    if rec["status"] not in ["Approved", "Onboarding_Sent"]:
        raise HTTPException(status_code=400, detail="This onboarding link is no longer active")
    
    entity = await db.entities.find_one({"entity_id": rec.get("entity_id")}, {"_id": 0}) or {}
    return {
        "recruitment_id": rec["recruitment_id"],
        "candidate_name": rec["candidate_name"],
        "position": rec["position"],
        "department": rec["department"],
        "entity_name": entity.get("name", ""),
        "entity_id": rec.get("entity_id"),
        "status": rec["status"]
    }

@router.post("/onboarding/{token}/submit")
async def submit_onboarding_form(token: str, request: Request):
    """Public: Candidate submits onboarding form -> auto-creates employee record"""
    rec = await db.recruitments.find_one({"onboarding_token": token}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Invalid onboarding link")
    if rec["status"] not in ["Approved", "Onboarding_Sent"]:
        raise HTTPException(status_code=400, detail="This onboarding link is no longer active")
    
    data = await request.json()
    
    # Validate required fields
    required = ["first_name", "last_name", "email", "phone", "date_of_birth", "gender", "address"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing fields: {', '.join(missing)}")
    
    # Store onboarding data
    await db.recruitments.update_one({"onboarding_token": token}, {
        "$set": {"onboarding_data": data, "updated_at": datetime.now(timezone.utc).isoformat()}
    })
    
    # Auto-create employee record
    emp = Employee(
        entity_id=rec.get("entity_id", ""),
        first_name=data["first_name"],
        last_name=data["last_name"],
        email=data["email"],
        phone=data.get("phone", ""),
        date_of_birth=data.get("date_of_birth", ""),
        gender=data.get("gender", ""),
        category=data.get("category", "Teaching"),
        department=rec.get("department", ""),
        designation=rec.get("position", ""),
        date_of_joining=data.get("date_of_joining", datetime.now().strftime("%Y-%m-%d")),
        appointment_type=data.get("appointment_type", "Permanent"),
        basic_salary=float(data.get("basic_salary", 0)),
        highest_qualification=data.get("highest_qualification", ""),
        experience_years=int(data.get("experience_years", 0)),
        address=data.get("address", ""),
        emergency_contact=data.get("emergency_contact", ""),
        blood_group=data.get("blood_group", ""),
        pan_number=data.get("pan_number", ""),
        aadhar_number=data.get("aadhar_number", ""),
        bank_account=data.get("bank_account", ""),
        bank_name=data.get("bank_name", ""),
        ifsc_code=data.get("ifsc_code", ""),
    )
    emp_dict = emp.model_dump()
    emp_dict["created_at"] = emp_dict["created_at"].isoformat()
    emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
    emp_dict["recruitment_id"] = rec["recruitment_id"]
    emp_dict["is_active"] = True
    await db.employees.insert_one(emp_dict)
    
    # Create user account
    temp_password = f"Welcome@{uuid.uuid4().hex[:6]}"
    user = {
        "user_id": f"user_{uuid.uuid4().hex[:12]}",
        "email": data["email"],
        "name": f"{data['first_name']} {data['last_name']}",
        "role": "employee",
        "entity_id": rec.get("entity_id", ""),
        "department": rec.get("department", ""),
        "password_hash": hash_password(temp_password),
        "is_active": True, "is_approved": True, "approval_status": "approved",
        "custom_permissions": [], "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(user)
    
    # Initialize leave balances
    default_leaves = {"Casual Leave": 12, "Earned Leave": 15, "Medical Leave": 10, "Maternity Leave": 180, "Paternity Leave": 15, "Study Leave": 10, "Academic Leave": 12, "On-Duty": 12, "Vacation Leave": 12}
    leave_balances = [{"employee_id": emp_dict["employee_id"], "leave_type": lt, "total": t, "used": 0, "balance": t} for lt, t in default_leaves.items()]
    if leave_balances:
        await db.leave_balances.insert_many(leave_balances)
    
    # Mark recruitment as completed
    log = {"action": "onboarding_completed", "from": rec["status"], "to": "Completed", "by": data.get("first_name","Candidate"), "at": datetime.now(timezone.utc).isoformat()}
    await db.recruitments.update_one({"onboarding_token": token}, {
        "$set": {"status": "Completed", "updated_at": datetime.now(timezone.utc).isoformat()},
        "$push": {"approval_logs": log}
    })
    
    return {
        "message": "Onboarding complete! Your employee account has been created.",
        "employee_id": emp_dict["employee_id"],
        "login_email": data["email"],
        "temp_password": temp_password
    }




# ==================== NEW RECRUITMENT MODULE (QR-based public application) ====================
# Phase 1: HR creates job → public QR-shareable link → candidate fills biodata → HR exports Excel.

import io as _io
import secrets as _secrets
import qrcode as _qrcode
from fastapi import Query as _Query
from fastapi.responses import StreamingResponse as _StreamingResponse


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _generate_job_code() -> str:
    """Short, URL-safe, human-shareable code — exactly 8 alphanumeric chars."""
    import string as _string
    import random as _random
    alphabet = _string.ascii_uppercase + _string.digits
    # avoid visually confusing chars
    alphabet = alphabet.replace("0", "").replace("O", "").replace("1", "").replace("I", "")
    return "".join(_random.choices(alphabet, k=8))


def _is_hr_or_admin(user: dict) -> bool:
    return user.get("role") in ("hr", "admin", "super_admin")


@router.post("/recruitment/jobs")
async def rc_create_job(request: Request, current_user: dict = Depends(get_current_user)):
    """Create a new job posting. Returns the public apply URL + QR PNG (base64)."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can create job postings")

    body = await request.json()
    title = (body.get("title") or "").strip()
    category = (body.get("category") or "").strip()  # Teaching | Non-Teaching | Technical | Admin
    if not title or category not in ("Teaching", "Non-Teaching", "Technical", "Admin"):
        raise HTTPException(status_code=400, detail="title and category (Teaching/Non-Teaching/Technical/Admin) are required")

    # Wing — only used for Teaching category
    ALLOWED_WINGS = {"Diploma (Polytechnic)", "Degree"}
    DIPLOMA_DESIGNATIONS = {"Lecturer"}
    DEGREE_DESIGNATIONS = {"Professor", "Associate Professor", "Assistant Professor"}
    wing = (body.get("wing") or "").strip() or None
    designation = (body.get("designation") or "").strip()
    designation_custom = bool(body.get("designation_custom", False))
    if category == "Teaching":
        if wing not in ALLOWED_WINGS:
            raise HTTPException(status_code=400, detail=f"Teaching jobs require wing to be one of: {sorted(ALLOWED_WINGS)}")
        # Strict designation check unless designation_custom flag is set
        if not designation_custom:
            allowed = DIPLOMA_DESIGNATIONS if wing == "Diploma (Polytechnic)" else DEGREE_DESIGNATIONS
            if designation not in allowed:
                raise HTTPException(
                    status_code=400,
                    detail=f"For Teaching / {wing}, designation must be one of {sorted(allowed)} OR set designation_custom=true for a custom value.",
                )
    else:
        wing = None  # never store wing on non-teaching jobs

    # Determine biodata schema:
    # Teaching → 'teaching' schema. All others → 'non_teaching' schema.
    schema = "teaching" if category == "Teaching" else "non_teaching"

    # Normalise departments: accept either `departments: [...]` (multi) or `department: "..."` (legacy).
    raw_depts = body.get("departments")
    if isinstance(raw_depts, list):
        departments = [str(d).strip() for d in raw_depts if str(d).strip()]
    else:
        single = (body.get("department") or "").strip()
        departments = [single] if single else []
    # Keep singular `department` for backward compatibility = first item or empty.
    department = departments[0] if departments else ""

    # Ensure unique job_code
    for _ in range(5):
        code = _generate_job_code()
        if not await db.recruitment_jobs.find_one({"job_code": code}):
            break
    else:
        raise HTTPException(status_code=500, detail="Could not generate unique job code")

    public_base = (body.get("public_base_url") or "https://hrms.sginstitute.in").rstrip("/")
    apply_url = f"{public_base}/apply/{code}"

    job = {
        "job_id": f"job_{uuid.uuid4().hex[:10]}",
        "job_code": code,
        "title": title,
        "category": category,
        "wing": wing,
        "schema": schema,
        "entity_id": body.get("entity_id") or current_user.get("entity_id", ""),
        "department": department,
        "departments": departments,
        "designation": designation,
        "designation_custom": designation_custom,
        "vacancies": int(body.get("vacancies") or 1),
        "min_experience_years": float(body.get("min_experience_years") or 0),
        "pay_scale": (body.get("pay_scale") or "").strip(),
        "eligibility": (body.get("eligibility") or "").strip(),
        "description": (body.get("description") or "").strip(),
        "deadline": (body.get("deadline") or "").strip(),  # YYYY-MM-DD
        "assigned_hod_employee_id": (body.get("assigned_hod_employee_id") or "").strip() or None,
        "status": "active",   # active | closed
        "apply_url": apply_url,
        "applications_count": 0,
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }
    await db.recruitment_jobs.insert_one(job)
    job.pop("_id", None)
    await log_audit(current_user, "create", "recruitment_job", job["job_id"], f"Created recruitment job '{title}' [{code}]")
    return job


@router.get("/recruitment/jobs")
async def rc_list_jobs(
    status: Optional[str] = None,
    category: Optional[str] = None,
    department: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if not _is_hr_or_admin(current_user) and current_user.get("role") not in ("hod", "principal", "director"):
        raise HTTPException(status_code=403, detail="Not authorized to view job postings")
    q: Dict[str, Any] = {}
    if status:
        q["status"] = status
    if category:
        q["category"] = category
    if department:
        q["department"] = department
    jobs = await db.recruitment_jobs.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    # attach live applications_count
    for j in jobs:
        j["applications_count"] = await db.recruitment_applications.count_documents({"job_code": j["job_code"]})
    return jobs


@router.delete("/recruitment/purge-all")
async def rc_purge_all(request: Request, current_user: dict = Depends(get_current_user)):
    """Destructive: deletes EVERY job posting + EVERY application from the database.
    Super Admin only. Requires JSON body {"confirm":"DELETE"} as a safety check.
    Logged in audit trail."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    body = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    if (body.get("confirm") or "").strip() != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE in the confirmation box to proceed.")
    jobs_before = await db.recruitment_jobs.count_documents({})
    apps_before = await db.recruitment_applications.count_documents({})
    res_apps = await db.recruitment_applications.delete_many({})
    res_jobs = await db.recruitment_jobs.delete_many({})
    # Also clear any legacy ATS positions/candidates if they exist
    legacy_a = await db.ats_positions.delete_many({}) if "ats_positions" in await db.list_collection_names() else None
    legacy_b = await db.ats_candidates.delete_many({}) if "ats_candidates" in await db.list_collection_names() else None
    await log_audit(
        current_user, "purge", "recruitment", "ALL",
        f"Purged {res_jobs.deleted_count} jobs + {res_apps.deleted_count} applications "
        f"(before: jobs={jobs_before}, apps={apps_before})"
    )
    return {
        "deleted_jobs": res_jobs.deleted_count,
        "deleted_applications": res_apps.deleted_count,
        "legacy_positions_deleted": (legacy_a.deleted_count if legacy_a else 0),
        "legacy_candidates_deleted": (legacy_b.deleted_count if legacy_b else 0),
    }


@router.put("/recruitment/jobs/{job_id}")
async def rc_update_job(job_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can edit job postings")
    body = await request.json()
    allowed = {"title", "category", "department", "departments", "designation", "designation_custom",
               "wing", "vacancies", "min_experience_years",
               "pay_scale", "eligibility", "description", "deadline", "assigned_hod_employee_id", "status"}
    updates = {k: v for k, v in body.items() if k in allowed}
    if not updates:
        raise HTTPException(status_code=400, detail="No editable fields provided")
    if "category" in updates:
        updates["schema"] = "teaching" if updates["category"] == "Teaching" else "non_teaching"
    # Normalise multi-department updates
    if "departments" in updates:
        raw = updates["departments"]
        if isinstance(raw, list):
            depts = [str(d).strip() for d in raw if str(d).strip()]
            updates["departments"] = depts
            updates["department"] = depts[0] if depts else ""
        else:
            updates.pop("departments", None)
    elif "department" in updates:
        # Legacy single-dept callers — mirror to departments[] so HOD queue stays consistent
        d = (updates["department"] or "").strip()
        updates["department"] = d
        updates["departments"] = [d] if d else []
    updates["updated_at"] = _now_iso()
    res = await db.recruitment_jobs.update_one({"job_id": job_id}, {"$set": updates})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Job not found")
    await log_audit(current_user, "update", "recruitment_job", job_id, f"Updated fields: {list(updates.keys())}")
    return await db.recruitment_jobs.find_one({"job_id": job_id}, {"_id": 0})


@router.delete("/recruitment/jobs/{job_id}")
async def rc_delete_job(job_id: str, current_user: dict = Depends(get_current_user)):
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can delete job postings")
    job = await db.recruitment_jobs.find_one({"job_id": job_id}, {"_id": 0, "job_code": 1, "title": 1})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    cnt = await db.recruitment_applications.count_documents({"job_code": job["job_code"]})
    if cnt > 0:
        raise HTTPException(status_code=400, detail=f"Cannot delete: {cnt} application(s) already submitted. Close the posting instead.")
    await db.recruitment_jobs.delete_one({"job_id": job_id})
    await log_audit(current_user, "delete", "recruitment_job", job_id, f"Deleted recruitment job '{job.get('title')}'")
    return {"message": "Job deleted"}


# ---------- PUBLIC endpoints (no auth) ----------

@router.get("/recruitment/public/jobs/{job_code}")
async def rc_public_job_detail(job_code: str):
    """PUBLIC. Returns minimal job info needed by the application form. No auth."""
    job = await db.recruitment_jobs.find_one(
        {"job_code": job_code.upper()},
        {"_id": 0, "job_code": 1, "title": 1, "category": 1, "schema": 1, "department": 1, "departments": 1,
         "designation": 1, "pay_scale": 1, "eligibility": 1, "description": 1, "deadline": 1,
         "vacancies": 1, "min_experience_years": 1, "status": 1}
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") != "active":
        raise HTTPException(status_code=410, detail="This job posting is no longer accepting applications")
    return job


@router.get("/recruitment/public/jobs/{job_code}/qr")
async def rc_public_job_qr(job_code: str):
    """PUBLIC. Returns a QR PNG that points to the public apply URL."""
    job = await db.recruitment_jobs.find_one({"job_code": job_code.upper()}, {"_id": 0, "apply_url": 1})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    img = _qrcode.make(job["apply_url"])
    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return _StreamingResponse(buf, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.post("/recruitment/public/jobs/{job_code}/apply")
async def rc_public_apply(job_code: str, request: Request):
    """PUBLIC. Submit a biodata application. No auth. Email-based duplicate check per job."""
    job = await db.recruitment_jobs.find_one({"job_code": job_code.upper()}, {"_id": 0})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") != "active":
        raise HTTPException(status_code=410, detail="This job posting is closed")

    body = await request.json()
    biodata = body.get("biodata") or {}

    # Common required fields
    name = (biodata.get("name") or "").strip()
    email = (biodata.get("email") or "").strip().lower()
    phone = (biodata.get("phone1") or biodata.get("phone") or "").strip()
    if not name or not email or not phone:
        raise HTTPException(status_code=400, detail="Name, email and phone are required")
    # Lightweight format checks (defense-in-depth alongside frontend validation)
    import re as _re
    if not _re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=400, detail="Please provide a valid email address")
    if not _re.fullmatch(r"[0-9+\-\s]{7,15}", phone):
        raise HTTPException(status_code=400, detail="Please provide a valid phone number (7–15 digits)")

    # Duplicate check: same email + same job_code
    existing = await db.recruitment_applications.find_one({"job_code": job["job_code"], "email": email})
    if existing:
        raise HTTPException(status_code=409, detail="You have already applied for this position with this email.")

    # Department: if job has multiple departments, candidate MUST pick one of them
    allowed_depts = job.get("departments") or ([job.get("department")] if job.get("department") else [])
    chosen_dept = (body.get("selected_department") or biodata.get("department") or "").strip()
    if len(allowed_depts) > 1:
        if not chosen_dept:
            raise HTTPException(status_code=400, detail="Please select a department for this application")
        if chosen_dept not in allowed_depts:
            raise HTTPException(status_code=400, detail=f"Selected department must be one of: {', '.join(allowed_depts)}")
    elif allowed_depts:
        chosen_dept = chosen_dept or allowed_depts[0]

    # Optional resume (PDF base64). Cap at 5 MB.
    resume_b64 = body.get("resume_base64") or biodata.get("resume_base64") or ""
    resume_name = (body.get("resume_filename") or biodata.get("resume_filename") or "").strip()
    resume_mime = (body.get("resume_mime") or biodata.get("resume_mime") or "application/pdf").strip()
    resume_size = 0
    if resume_b64:
        # Strip data URL prefix if present
        if "," in resume_b64 and resume_b64.startswith("data:"):
            resume_b64 = resume_b64.split(",", 1)[1]
        # Rough decoded size in bytes
        resume_size = int(len(resume_b64) * 3 / 4)
        if resume_size > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Resume file must be 5 MB or smaller")

    app_doc = {
        "application_id": f"app_{uuid.uuid4().hex[:10]}",
        "job_code": job["job_code"],
        "job_id": job["job_id"],
        "job_title": job["title"],
        "category": job["category"],
        "schema": job["schema"],
        "department": chosen_dept,
        "designation": job["designation"],
        "candidate_name": name,
        "email": email,
        "phone": phone,
        "biodata": biodata,                         # full structured form payload
        "resume_base64": resume_b64,                # PDF as base64 (no data: prefix)
        "resume_filename": resume_name,
        "resume_mime": resume_mime,
        "resume_size": resume_size,
        "status": "submitted",                      # submitted | shortlisted | hod_review | forwarded_to_director | recommended | approved | hired | rejected
        "stage_history": [
            {"stage": "submitted", "at": _now_iso(), "by": "candidate", "note": ""}
        ],
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }
    await db.recruitment_applications.insert_one(app_doc)
    await db.recruitment_jobs.update_one({"job_code": job["job_code"]}, {"$inc": {"applications_count": 1}})
    return {
        "message": "Application submitted successfully",
        "application_id": app_doc["application_id"],
        "job_title": job["title"],
        "candidate_name": name,
    }


# ---------- HR-side application listing & export ----------

@router.get("/recruitment/applications")
async def rc_list_applications(
    job_code: Optional[str] = None,
    department: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    role = current_user.get("role")
    # HR / Super Admin / Admin → see all. HOD / Principal / Director → see scoped to
    # the jobs they're authorized for (matches the routing logic used by /queue/hod).
    if not (_is_hr_or_admin(current_user) or role in ("hod", "principal", "director")):
        raise HTTPException(status_code=403, detail="Not authorized to view applications")

    q: Dict[str, Any] = {}
    if job_code:
        q["job_code"] = job_code.upper()
    if department:
        q["department"] = department
    if category:
        q["category"] = category
    if status:
        q["status"] = status

    # Scope an HOD to their own department / pinned jobs (mirrors /queue/hod).
    if role == "hod":
        import re as _re
        hod_email = (current_user.get("email") or "").lower()
        hod_emp = await db.employees.find_one(
            {"email": hod_email},
            {"_id": 0, "employee_id": 1, "department": 1}
        )
        if not hod_emp:
            return []
        dept = (hod_emp.get("department") or "").strip()
        dept_re = {"$regex": f"^{_re.escape(dept)}$", "$options": "i"} if dept else None
        or_filters = [{"assigned_hod_employee_id": hod_emp["employee_id"]}]
        if dept_re:
            or_filters.append({"department": dept_re})
            or_filters.append({"departments": dept_re})
        jobs = await db.recruitment_jobs.find(
            {"$or": or_filters},
            {"_id": 0, "job_code": 1}
        ).to_list(500)
        if not jobs:
            return []
        q["job_code"] = {"$in": [j["job_code"] for j in jobs]} if "job_code" not in q else q["job_code"]

    apps = await db.recruitment_applications.find(q, {"_id": 0}).sort("created_at", -1).to_list(2000)
    return apps


@router.get("/recruitment/applications/{application_id}")
async def rc_get_application(application_id: str, current_user: dict = Depends(get_current_user)):
    if not _is_hr_or_admin(current_user) and current_user.get("role") not in ("hod", "principal", "director"):
        raise HTTPException(status_code=403, detail="Not authorized")
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    return app_doc


@router.get("/recruitment/applications-export")
async def rc_export_applications(
    job_code: Optional[str] = None,
    department: Optional[str] = None,
    category: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Excel export of applications. Returns a multi-sheet workbook:
       Sheet 1 = Teaching, Sheet 2 = Non-Teaching."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can export")
    import pandas as pd  # already in requirements

    q: Dict[str, Any] = {}
    if job_code:
        q["job_code"] = job_code.upper()
    if department:
        q["department"] = department
    if category:
        q["category"] = category
    apps = await db.recruitment_applications.find(q, {"_id": 0}).sort("created_at", -1).to_list(5000)

    def _flatten(a: dict) -> dict:
        bio = a.get("biodata") or {}
        # Flatten table fields to comma-joined / first-row dump for Excel readability
        def _join_table(rows, cols):
            if not rows: return ""
            try:
                return " | ".join([" / ".join([str(r.get(c, "")) for c in cols]) for r in rows])
            except Exception:
                return str(rows)
        qual_cols = ["degree_branch", "university_board", "year_of_passing", "marks_percent", "college_name", "class"]
        exp_cols = ["employer", "designation", "from_date", "to_date", "gross_salary", "reason_for_leaving", "place"]
        flat = {
            "Application ID": a.get("application_id"),
            "Job Code": a.get("job_code"),
            "Job Title": a.get("job_title"),
            "Category": a.get("category"),
            "Status": a.get("status"),
            "Submitted On": a.get("created_at"),
            "Name": a.get("candidate_name"),
            "Email": a.get("email"),
            "Phone 1": bio.get("phone1") or a.get("phone"),
            "Phone 2": bio.get("phone2", ""),
            "Address": bio.get("address", ""),
            "Post Applied": bio.get("post_applied", a.get("job_title", "")),
            "Department": a.get("department"),
            "Religion": bio.get("religion", ""),
            "Cast": bio.get("cast", ""),
            "Category (Caste)": bio.get("caste_category", ""),
            "Qualifications": _join_table(bio.get("qualifications", []), qual_cols),
            "Teaching Experience (yrs)": bio.get("teaching_experience_years", ""),
            "Industrial Experience (yrs)": bio.get("industrial_experience_years", ""),
            "Total Experience": bio.get("total_experience", ""),
            "Employment History": _join_table(bio.get("employment_history", []), exp_cols),
            "Current Salary": bio.get("current_salary", ""),
            "Expected Salary": bio.get("expected_salary", ""),
            "Date": bio.get("application_date", ""),
            "Place": bio.get("application_place", ""),
        }
        if a.get("schema") == "teaching":
            flat.update({
                "Area of Specialization": bio.get("area_of_specialization", ""),
                "Subjects (Diploma)": bio.get("subjects_diploma", ""),
                "Subjects (Graduate)": bio.get("subjects_graduate", ""),
                "Ph.D. Status": bio.get("phd_status", ""),
                "Books Published": bio.get("books_published", ""),
                "Intl Journal Papers": bio.get("intl_journal_papers", ""),
                "Natl Journal Papers": bio.get("natl_journal_papers", ""),
                "Conference Papers": bio.get("conference_papers", ""),
                "Projects": bio.get("projects", ""),
                "Patents": bio.get("patents", ""),
            })
        else:
            flat["Any Other Remark"] = bio.get("remarks", "")
        return flat

    teaching = [_flatten(a) for a in apps if a.get("schema") == "teaching"]
    non_teaching = [_flatten(a) for a in apps if a.get("schema") != "teaching"]

    buf = _io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if teaching:
            pd.DataFrame(teaching).to_excel(writer, sheet_name="Teaching", index=False)
        else:
            pd.DataFrame([{"info": "No teaching applications"}]).to_excel(writer, sheet_name="Teaching", index=False)
        if non_teaching:
            pd.DataFrame(non_teaching).to_excel(writer, sheet_name="Non-Teaching", index=False)
        else:
            pd.DataFrame([{"info": "No non-teaching applications"}]).to_excel(writer, sheet_name="Non-Teaching", index=False)
    buf.seek(0)
    fname = f"recruitment_applications_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.xlsx"
    return _StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'}
    )


# ---------- HR action: shortlist / reject (Phase-1 minimum) ----------

@router.put("/recruitment/applications/{application_id}/status")
async def rc_set_application_status(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    body = await request.json()
    new_status = (body.get("status") or "").strip()
    allowed_status = {"submitted", "shortlisted", "hod_review", "forwarded_to_director",
                      "recommended", "approved", "hired", "rejected"}
    if new_status not in allowed_status:
        raise HTTPException(status_code=400, detail=f"Invalid status. Allowed: {sorted(allowed_status)}")
    # Permission policy: HR / Super Admin can move to ANY status. HOD / Principal / Director
    # can REJECT or move to hod_review (their own queue actions). Other roles forbidden.
    role = current_user.get("role")
    if not (_is_hr_or_admin(current_user)
            or (role in ("hod", "principal", "director") and new_status in ("rejected", "hod_review", "shortlisted"))):
        raise HTTPException(status_code=403, detail="Not authorized to set this status")
    note = (body.get("note") or "").strip()
    res = await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {"status": new_status, "updated_at": _now_iso()},
         "$push": {"stage_history": {
             "stage": new_status, "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": note
         }}}
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Application not found")
    await log_audit(current_user, "update", "recruitment_application", application_id, f"Status -> {new_status}: {note}")
    return await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})


# ==================== RECRUITMENT PHASE 2 — HOD / Director / Hire ====================

def _is_hod(user: dict) -> bool:
    return user.get("role") in ("hod", "super_admin", "admin")


def _is_director(user: dict) -> bool:
    # Trustee / Director equivalence: principal or super_admin perform the final interview.
    return user.get("role") in ("director", "principal", "super_admin")


def _has_role(user: dict, *roles) -> bool:
    return user.get("role") in roles


@router.get("/recruitment/queue/hod")
async def rc_hod_queue(current_user: dict = Depends(get_current_user)):
    """Applications waiting for HOD review. HOD sees only their department's applications
    (matched against the candidate's selected_department OR the job's allowed depts).
    Super Admin / Director see everything pending HOD action.

    Includes `submitted` (new), `shortlisted` and `hod_review` so freshly applied
    candidates show up immediately without HR pre-shortlisting. Department matching
    is case-insensitive and also honours the job's `assigned_hod_employee_id` (HR
    can pin a specific HOD on the post to bypass dept-string mismatches entirely).
    """
    if not _is_hod(current_user):
        raise HTTPException(status_code=403, detail="Only HOD / Super Admin can view this queue")
    q: Dict[str, Any] = {"status": {"$in": ["submitted", "shortlisted", "hod_review"]}}
    if current_user.get("role") == "hod":
        import re as _re
        hod_email = (current_user.get("email") or "").lower()
        hod_emp = await db.employees.find_one({"email": hod_email}, {"_id": 0, "employee_id": 1, "department": 1})
        if not hod_emp:
            return []
        dept = (hod_emp.get("department") or "").strip()
        # 1) Resolve which jobs route to this HOD — pinned-HOD overrides any department string.
        dept_re = {"$regex": f"^{_re.escape(dept)}$", "$options": "i"} if dept else None
        or_filters = [{"assigned_hod_employee_id": hod_emp["employee_id"]}]
        if dept_re:
            or_filters.append({"department": dept_re})
            or_filters.append({"departments": dept_re})
        jobs = await db.recruitment_jobs.find({"$or": or_filters}, {"_id": 0, "job_code": 1, "assigned_hod_employee_id": 1}).to_list(500)
        if not jobs:
            return []
        allowed = [j["job_code"] for j in jobs]
        pinned = [j["job_code"] for j in jobs if j.get("assigned_hod_employee_id") == hod_emp["employee_id"]]
        q["job_code"] = {"$in": allowed}
        # 2) Department guard — applies only when the job ISN'T explicitly pinned to this HOD.
        #    For pinned jobs we trust HR's assignment and show everything regardless of dept string.
        if dept_re and pinned:
            q["$or"] = [
                {"job_code": {"$in": pinned}},
                {"department": dept_re},
                {"department": {"$in": ["", None]}},
                {"department": {"$exists": False}},
            ]
        elif dept_re:
            q["$or"] = [
                {"department": dept_re},
                {"department": {"$in": ["", None]}},
                {"department": {"$exists": False}},
            ]
    apps = await db.recruitment_applications.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    return apps


@router.put("/recruitment/applications/{application_id}/hod-score")
async def rc_hod_score(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HOD records demo+interview scoring per the Performa Sheet (Teaching) or
    rating sheet (Non-Teaching)."""
    if not _is_hod(current_user):
        raise HTTPException(status_code=403, detail="Only HOD / Super Admin can score applications")
    body = await request.json()
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if app_doc.get("status") in ("hired", "rejected"):
        raise HTTPException(status_code=400, detail="Cannot score an application that is already hired or rejected")

    is_teaching = app_doc.get("schema") == "teaching"
    score: Dict[str, Any] = {
        "demo_topic": (body.get("demo_topic") or "").strip(),
        "demo_date": (body.get("demo_date") or "").strip(),
        "remark": (body.get("remark") or "").strip(),
        "by_user_id": current_user.get("user_id"),
        "by_name": current_user.get("name", ""),
        "scored_at": _now_iso(),
    }
    if is_teaching:
        # Each 0..10 per Teaching.docx Performa Sheet
        keys = ["subject_knowledge", "communication", "board_work", "handling_queries", "body_language", "presentation"]
        for k in keys:
            v = body.get(k)
            if v is None: continue
            try:
                v = float(v)
            except Exception:
                raise HTTPException(status_code=400, detail=f"{k} must be a number")
            if v < 0 or v > 10:
                raise HTTPException(status_code=400, detail=f"{k} must be between 0 and 10")
            score[k] = v
        score["total"] = round(sum(float(score.get(k, 0)) for k in keys), 2)
        score["max_total"] = 60
    else:
        # Non-Teaching: 0..5 per rating per docx
        keys = ["personality", "communication", "knowledge", "body_language"]
        for k in keys:
            v = body.get(k)
            if v is None: continue
            try:
                v = float(v)
            except Exception:
                raise HTTPException(status_code=400, detail=f"{k} must be a number")
            if v < 0 or v > 5:
                raise HTTPException(status_code=400, detail=f"{k} must be between 0 and 5")
            score[k] = v
        score["total"] = round(sum(float(score.get(k, 0)) for k in keys), 2)
        score["max_total"] = 20
        suit = (body.get("suitability") or "").strip()
        if suit:
            if suit not in ("Suitable", "Not Suitable", "Other"):
                raise HTTPException(status_code=400, detail="suitability must be Suitable, Not Suitable, or Other")
            score["suitability"] = suit

    new_status = "hod_review"
    await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {"hod_score": score, "status": new_status, "updated_at": _now_iso()},
         "$push": {"stage_history": {
             "stage": "hod_review", "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": f"HOD score recorded: {score['total']}/{score['max_total']}"
         }}}
    )
    await log_audit(current_user, "score", "recruitment_application", application_id,
                    f"HOD scoring: total={score['total']}/{score['max_total']}")
    return await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})


@router.put("/recruitment/applications/{application_id}/forward-to-director")
async def rc_forward_to_director(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HOD forwards a scored candidate to the Director for the final interview."""
    if not _is_hod(current_user):
        raise HTTPException(status_code=403, detail="Only HOD / Super Admin can forward to Director")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    note = (body.get("note") or "").strip() if isinstance(body, dict) else ""
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0, "hod_score": 1, "status": 1})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_doc.get("hod_score"):
        raise HTTPException(status_code=400, detail="HOD must score the candidate before forwarding")
    await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {"status": "forwarded_to_director", "updated_at": _now_iso()},
         "$push": {"stage_history": {
             "stage": "forwarded_to_director", "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": note or "Forwarded for Director interview"
         }}}
    )
    await log_audit(current_user, "forward", "recruitment_application", application_id, "HOD -> Director")
    return await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})


@router.get("/recruitment/queue/director")
async def rc_director_queue(current_user: dict = Depends(get_current_user)):
    """Director's queue: applications awaiting final interview."""
    if not _is_director(current_user):
        raise HTTPException(status_code=403, detail="Only Director (Principal/Super Admin) can view this queue")
    apps = await db.recruitment_applications.find(
        {"status": {"$in": ["forwarded_to_director", "director_review"]}}, {"_id": 0}
    ).sort("created_at", -1).to_list(500)
    return apps


@router.put("/recruitment/applications/{application_id}/director-review")
async def rc_director_review(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Director records final interview decision."""
    if not _is_director(current_user):
        raise HTTPException(status_code=403, detail="Only Director can submit final review")
    body = await request.json()
    recommendation = (body.get("recommendation") or "").strip()
    if recommendation not in ("recommend", "reject"):
        raise HTTPException(status_code=400, detail="recommendation must be 'recommend' or 'reject'")
    review = {
        "recommendation": recommendation,
        "remark": (body.get("remark") or "").strip(),
        "score": body.get("score"),
        "by_user_id": current_user.get("user_id"),
        "by_name": current_user.get("name", ""),
        "reviewed_at": _now_iso(),
    }
    new_status = "recommended" if recommendation == "recommend" else "rejected"
    await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {"director_review": review, "status": new_status, "updated_at": _now_iso()},
         "$push": {"stage_history": {
             "stage": new_status, "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": f"Director: {recommendation} — {review['remark']}"
         }}}
    )
    await log_audit(current_user, "review", "recruitment_application", application_id, f"Director {recommendation}")
    return await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})


@router.put("/recruitment/applications/{application_id}/offer")
async def rc_set_offer(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR fills the offer details (salary / joining date / entity / appointment_type)."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can set offer details")
    body = await request.json()
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0, "status": 1})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if app_doc.get("status") not in ("recommended", "approved"):
        raise HTTPException(status_code=400, detail="Offer can only be set after Director recommendation")
    # Validate joining_date format YYYY-MM-DD
    joining_date = (body.get("joining_date") or "").strip()
    if joining_date:
        try:
            datetime.strptime(joining_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="joining_date must be in YYYY-MM-DD format")
    # Validate non-negative numeric fields
    for k in ("gross_salary", "basic_salary", "consolidated_salary"):
        v = body.get(k)
        if v is not None and v != "":
            try:
                if float(v) < 0:
                    raise HTTPException(status_code=400, detail=f"{k} cannot be negative")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail=f"{k} must be a number")
    offer = {
        "gross_salary": float(body.get("gross_salary") or 0) or None,
        "basic_salary": float(body.get("basic_salary") or 0) or None,
        "joining_date": joining_date,
        "entity_id": (body.get("entity_id") or "").strip(),
        "appointment_type": (body.get("appointment_type") or "Permanent").strip(),
        "department": (body.get("department") or "").strip(),
        "designation": (body.get("designation") or "").strip(),
        "salary_type": (body.get("salary_type") or "breakdown").strip(),
        "consolidated_salary": float(body.get("consolidated_salary") or 0) or 0,
        "set_by_user_id": current_user.get("user_id"),
        "set_by_name": current_user.get("name", ""),
        "set_at": _now_iso(),
    }
    await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {"offer": offer, "updated_at": _now_iso()},
         "$push": {"stage_history": {
             "stage": "offer_set", "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": f"Offer: ₹{offer.get('gross_salary') or offer.get('consolidated_salary')}/mo, joining {offer['joining_date']}"
         }}}
    )
    await log_audit(current_user, "offer", "recruitment_application", application_id, "Offer details captured")
    return await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})


@router.put("/recruitment/applications/{application_id}/hire-approve")
async def rc_hire_approve(application_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Super Admin final approval. Auto-creates an Employee record + User account using
    biodata + offer details, then marks the application as 'hired'."""
    if not _has_role(current_user, "super_admin"):
        raise HTTPException(status_code=403, detail="Only Super Admin can finalize hiring")
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if app_doc.get("status") == "hired":
        raise HTTPException(status_code=409, detail="This application is already hired")
    if app_doc.get("status") not in ("recommended", "approved"):
        raise HTTPException(status_code=400, detail="Only Director-recommended candidates can be hired")
    offer = app_doc.get("offer") or {}
    if not offer or not offer.get("joining_date"):
        raise HTTPException(status_code=400, detail="HR must set offer details (joining_date / salary) before hiring")

    bio = app_doc.get("biodata") or {}
    # Parse name into first/last
    full_name = (app_doc.get("candidate_name") or bio.get("name") or "").strip()
    parts = full_name.split()
    first_name = parts[0] if parts else "Candidate"
    last_name = " ".join(parts[1:]) if len(parts) > 1 else "—"

    # Resolve entity_id
    entity_id = offer.get("entity_id") or app_doc.get("entity_id") or ""
    if not entity_id:
        # Fallback to first active entity
        first_entity = await db.entities.find_one({}, {"_id": 0, "entity_id": 1})
        entity_id = first_entity.get("entity_id") if first_entity else ""

    # Duplicate guard
    email = (app_doc.get("email") or "").lower()
    existing_emp = await db.employees.find_one({"email": email}, {"_id": 0, "employee_id": 1})
    if existing_emp:
        raise HTTPException(status_code=409, detail=f"Employee with this email already exists ({existing_emp['employee_id']})")

    salary_type = offer.get("salary_type") or "breakdown"
    employee = {
        "employee_id": f"EMP{uuid.uuid4().hex[:8].upper()}",
        "entity_id": entity_id,
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "phone": app_doc.get("phone") or bio.get("phone1") or "",
        "address": bio.get("address") or "",
        "date_of_birth": bio.get("date_of_birth") or None,
        "gender": bio.get("gender") or None,
        "category": offer.get("appointment_type") or "Permanent",
        "department": offer.get("department") or app_doc.get("department") or "",
        "designation": offer.get("designation") or app_doc.get("designation") or app_doc.get("job_title") or "",
        "date_of_joining": offer["joining_date"],
        "appointment_type": offer.get("appointment_type") or "Permanent",
        "salary_type": salary_type,
        "consolidated_salary": float(offer.get("consolidated_salary") or 0) if salary_type == "consolidated" else 0,
        "basic_salary": float(offer.get("basic_salary") or 0) if salary_type == "breakdown" else 0,
        "gross_salary": float(offer.get("gross_salary") or 0) if salary_type == "breakdown" else 0,
        "is_active": True,
        "hired_from_application_id": application_id,
        "created_by": current_user.get("user_id"),
        "created_at": _now_iso(),
    }
    await db.employees.insert_one(employee)
    employee.pop("_id", None)

    # Create login User (with auto-generated temp password). is_approved=True so the
    # candidate can immediately log in with the temp_password printed in the response.
    temp_password = uuid.uuid4().hex[:10]
    user_doc = {
        "user_id": f"user_{uuid.uuid4().hex[:12]}",
        "email": email,
        "name": full_name,
        "role": "employee",
        "entity_id": entity_id,
        "employee_id": employee["employee_id"],
        "password_hash": hash_password(temp_password),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "must_change_password": True,
        "created_at": _now_iso(),
        "created_by": current_user.get("user_id"),
    }
    await db.users.insert_one(user_doc)

    # Seed leave balances using LEAVE_TYPES
    bals = []
    for lt in LEAVE_TYPES:
        bals.append({"employee_id": employee["employee_id"], "leave_type": lt, "total": 0, "used": 0, "balance": 0})
    if bals:
        await db.leave_balances.insert_many(bals)

    # Update application
    await db.recruitment_applications.update_one(
        {"application_id": application_id},
        {"$set": {
            "status": "hired",
            "updated_at": _now_iso(),
            "hire_result": {
                "employee_id": employee["employee_id"],
                "user_id": user_doc["user_id"],
                "temp_password": temp_password,
                "approved_by": current_user.get("user_id"),
                "approved_at": _now_iso(),
            }
        },
         "$push": {"stage_history": {
             "stage": "hired", "at": _now_iso(),
             "by": current_user.get("user_id"), "by_name": current_user.get("name", ""),
             "note": f"Hired — employee_id={employee['employee_id']}"
         }}}
    )
    await log_audit(current_user, "hire", "recruitment_application", application_id,
                    f"Hired -> employee_id={employee['employee_id']}")
    return {
        "message": "Candidate hired and Employee record created",
        "application_id": application_id,
        "employee_id": employee["employee_id"],
        "user_id": user_doc["user_id"],
        "login_email": email,
        "temp_password": temp_password,
    }


@router.get("/recruitment/queue/hr-approval")
async def rc_hr_approval_queue(current_user: dict = Depends(get_current_user)):
    """Director-recommended candidates awaiting HR offer / Super Admin approval."""
    if not _is_hr_or_admin(current_user):
        raise HTTPException(status_code=403, detail="Not authorized")
    apps = await db.recruitment_applications.find(
        {"status": {"$in": ["recommended", "approved"]}}, {"_id": 0}
    ).sort("created_at", -1).to_list(500)
    return apps



# ==================== RESUME DOWNLOAD + RECOMMENDATION PDF ====================

import base64 as _b64
import io as _resume_io


@router.get("/recruitment/applications/{application_id}/resume")
async def rc_get_resume(application_id: str, current_user: dict = Depends(get_current_user)):
    """Return the candidate's resume binary stream. HR / HOD / Director / Super Admin only."""
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "hr", "hod", "principal", "director", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized to view resume")
    app_doc = await db.recruitment_applications.find_one(
        {"application_id": application_id},
        {"_id": 0, "resume_base64": 1, "resume_filename": 1, "resume_mime": 1, "candidate_name": 1, "department": 1}
    )
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_doc.get("resume_base64"):
        raise HTTPException(status_code=404, detail="No resume was uploaded for this application")

    # HOD can only see resumes in their own department
    if role == "hod":
        hod_emp = await db.employees.find_one({"email": (current_user.get("email") or "").lower()},
                                              {"_id": 0, "department": 1})
        if hod_emp and app_doc.get("department") and hod_emp.get("department") != app_doc["department"]:
            raise HTTPException(status_code=403, detail="HOD can only view resumes of their own department")

    try:
        binary = _b64.b64decode(app_doc["resume_base64"])
    except Exception:
        raise HTTPException(status_code=500, detail="Stored resume is corrupted")

    fname = app_doc.get("resume_filename") or f"resume_{application_id}.pdf"
    mime = app_doc.get("resume_mime") or "application/pdf"
    return StreamingResponse(
        _resume_io.BytesIO(binary),
        media_type=mime,
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


def _build_recommendation_pdf(app_doc: Dict[str, Any]) -> bytes:
    """Build a one-page recommendation sheet PDF with candidate details + HOD score + Director note."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    buf = _resume_io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("title", parent=styles["Heading1"], alignment=TA_CENTER, fontSize=15, spaceAfter=4)
    sub_style = ParagraphStyle("sub", parent=styles["Normal"], alignment=TA_CENTER, fontSize=10, textColor=colors.grey, spaceAfter=10)
    h2 = ParagraphStyle("h2", parent=styles["Heading3"], fontSize=11, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor("#1e3a8a"))
    body = ParagraphStyle("body", parent=styles["Normal"], fontSize=9, leading=12)

    story = []
    story.append(Paragraph("Recommendation for Appointment", title_style))
    story.append(Paragraph(f"Application ID: {app_doc.get('application_id','')}  &nbsp;|&nbsp;  Generated: {datetime.now(timezone.utc).strftime('%d %b %Y')}", sub_style))

    # Candidate snapshot
    bio = app_doc.get("biodata") or {}
    rows = [
        ["Candidate Name", app_doc.get("candidate_name") or bio.get("name", "")],
        ["Email", app_doc.get("email", "")],
        ["Phone", app_doc.get("phone", "")],
        ["Position", app_doc.get("job_title", "")],
        ["Category", app_doc.get("category", "")],
        ["Department", app_doc.get("department", "")],
        ["Designation", app_doc.get("designation", "")],
        ["Highest Qualification", bio.get("highest_qualification") or bio.get("phd_status") or "—"],
        ["Experience (years)", str(bio.get("total_experience") or bio.get("experience_years") or "—")],
    ]
    t = Table(rows, colWidths=[140, 360])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t)

    # HOD evaluation
    hod = app_doc.get("hod_score") or {}
    story.append(Paragraph("HOD Evaluation", h2))
    if not hod:
        story.append(Paragraph("<i>No HOD evaluation recorded.</i>", body))
    else:
        hod_rows = [["Criterion", "Score"]]
        for k in ("subject_knowledge", "communication", "board_work", "handling_queries", "body_language",
                  "presentation", "personality", "knowledge"):
            if k in hod:
                hod_rows.append([k.replace("_", " ").title(), f"{hod[k]}"])
        hod_rows.append(["Total", f"{hod.get('total', 0)} / {hod.get('max_total', 0)}"])
        ht = Table(hod_rows, colWidths=[260, 240])
        ht.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a8a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9),
            ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#fef3c7")),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(ht)
        if hod.get("remark"):
            story.append(Spacer(1, 4))
            story.append(Paragraph(f"<b>HOD Remark:</b> {hod['remark']}", body))
        if hod.get("by_name"):
            story.append(Paragraph(f"<i>Recorded by: {hod['by_name']}  •  {hod.get('scored_at','')[:10]}</i>", body))

    # Director review
    direc = app_doc.get("director_review") or {}
    story.append(Paragraph("Director Final Review", h2))
    if not direc:
        story.append(Paragraph("<i>No Director review recorded.</i>", body))
    else:
        rec = (direc.get("recommendation") or "").upper()
        color = colors.HexColor("#16a34a") if rec == "RECOMMEND" else colors.HexColor("#dc2626")
        verdict_para = ParagraphStyle("verdict", parent=body, textColor=color, fontSize=11)
        story.append(Paragraph(f"<b>Decision: {rec}</b>", verdict_para))
        if direc.get("remark"):
            story.append(Paragraph(f"<b>Director Remark:</b> {direc['remark']}", body))
        if direc.get("by_name"):
            story.append(Paragraph(f"<i>Reviewed by: {direc['by_name']}  •  {direc.get('reviewed_at','')[:10]}</i>", body))

    # Signature block
    story.append(Spacer(1, 30))
    sig = Table([
        ["__________________________", "", "__________________________"],
        ["HOD Signature", "", "Director Signature"],
    ], colWidths=[200, 100, 200])
    sig.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.grey),
    ]))
    story.append(sig)

    doc.build(story)
    return buf.getvalue()


@router.get("/recruitment/applications/{application_id}/recommendation")
async def rc_get_recommendation_pdf(application_id: str, current_user: dict = Depends(get_current_user)):
    """Generate (or re-generate) the one-page recommendation sheet PDF for an application.
    Requires Director review to be complete."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "hod", "principal", "director", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized")
    app_doc = await db.recruitment_applications.find_one({"application_id": application_id}, {"_id": 0})
    if not app_doc:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app_doc.get("director_review"):
        raise HTTPException(status_code=400, detail="Director review is required before generating the recommendation sheet")

    pdf_bytes = _build_recommendation_pdf(app_doc)
    fname = f"Recommendation_{app_doc.get('candidate_name','candidate').replace(' ', '_')}_{application_id}.pdf"
    return StreamingResponse(
        _resume_io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )
