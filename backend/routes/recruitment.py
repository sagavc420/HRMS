from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from config import *
from models import *
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== ACADEMIC ATS (Applicant Tracking System) ====================

ATS_PIPELINE_STAGES = ["Applied", "Screening", "Credential_Review", "Demo_Lecture", "Interview", "Offer", "Hired"]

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


