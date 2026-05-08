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

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== PERFORMANCE APPRAISAL ENDPOINTS ====================

# ==================== APPRAISAL TEMPLATES ====================

COMPLIANCE_TYPES = ["AICTE", "UGC", "CBSE", "Custom"]
SCORING_TYPES = ["rating_5", "rating_10", "numeric_100", "yes_no", "text"]

@router.post("/appraisal-templates")
async def create_appraisal_template(current_user: dict = Depends(get_current_user)):
    """Create blank appraisal template (HR only)"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can create templates")
    entity_id = current_user.get("entity_id", "")
    template = {
        "template_id": f"tpl_{uuid.uuid4().hex[:12]}",
        "entity_id": entity_id,
        "name": "New Appraisal Template",
        "compliance_type": "Custom",
        "description": "",
        "sections": [],
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.appraisal_templates.insert_one(template)
    template.pop("_id", None)
    return template

@router.get("/appraisal-templates")
async def get_appraisal_templates(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get appraisal templates. Super Admin sees all, others see own entity."""
    query = {}
    role = current_user.get("role")
    if entity_id:
        query["entity_id"] = entity_id
    elif role == "super_admin":
        pass  # See all
    elif current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    templates = await db.appraisal_templates.find(query, {"_id": 0}).sort("created_at", -1).to_list(100)
    return templates

@router.get("/appraisal-templates/{template_id}")
async def get_appraisal_template(template_id: str, current_user: dict = Depends(get_current_user)):
    tpl = await db.appraisal_templates.find_one({"template_id": template_id}, {"_id": 0})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    return tpl

@router.put("/appraisal-templates/{template_id}")
async def update_appraisal_template(template_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Update appraisal template (name, compliance_type, description, sections)"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can edit templates")
    tpl = await db.appraisal_templates.find_one({"template_id": template_id}, {"_id": 0})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")
    body = await request.json()
    allowed = {"name", "compliance_type", "description", "sections", "is_active"}
    update = {k: v for k, v in body.items() if k in allowed}
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.appraisal_templates.update_one({"template_id": template_id}, {"$set": update})
    updated = await db.appraisal_templates.find_one({"template_id": template_id}, {"_id": 0})
    return updated

@router.delete("/appraisal-templates/{template_id}")
async def delete_appraisal_template(template_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can delete templates")
    result = await db.appraisal_templates.delete_one({"template_id": template_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Template not found")
    return {"message": "Template deleted"}

@router.post("/appraisal-templates/seed-defaults")
async def seed_default_templates(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Seed pre-built AICTE, UGC, CBSE templates for an entity"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can seed templates")

    def sec(title, weightage, criteria_list):
        return {
            "section_id": f"sec_{uuid.uuid4().hex[:8]}",
            "title": title, "weightage": weightage,
            "criteria": [{
                "criteria_id": f"crt_{uuid.uuid4().hex[:8]}",
                "name": c[0], "description": c[1],
                "scoring_type": c[2] if len(c) > 2 else "rating_5",
                "max_score": c[3] if len(c) > 3 else 5
            } for c in criteria_list]
        }

    defaults = [
        {
            "name": "AICTE Faculty Performance Appraisal",
            "compliance_type": "AICTE",
            "description": "Standard appraisal form aligned with AICTE regulations for engineering faculty.",
            "sections": [
                sec("Teaching, Learning & Evaluation", 30, [
                    ("Lectures/Tutorials Conducted", "Total lectures delivered vs scheduled", "rating_5", 5),
                    ("Course Material Preparation", "Quality of notes, PPTs, question banks", "rating_5", 5),
                    ("Student Feedback Score", "Average student feedback rating", "rating_5", 5),
                    ("Result Analysis", "Pass percentage and distinction rate", "rating_5", 5),
                    ("Innovative Teaching Methods", "Use of ICT, flipped classroom, etc.", "rating_5", 5),
                ]),
                sec("Research & Publications", 25, [
                    ("Journal Publications", "Papers in SCI/Scopus/UGC-listed journals", "numeric_100", 100),
                    ("Conference Papers", "Papers presented at national/international conferences", "numeric_100", 100),
                    ("Patents Filed/Granted", "IP contributions", "numeric_100", 100),
                    ("Funded Research Projects", "Grants received from AICTE/DST/DRDO etc.", "numeric_100", 100),
                ]),
                sec("Professional Development", 15, [
                    ("FDPs/Workshops Attended", "Faculty development programmes completed", "rating_5", 5),
                    ("Certifications Earned", "Online/offline certifications", "rating_5", 5),
                    ("FDPs/Workshops Organized", "Events organized for department", "rating_5", 5),
                ]),
                sec("Institutional Services", 15, [
                    ("Committee Participation", "Active roles in institutional committees", "rating_5", 5),
                    ("Mentoring & Counselling", "Student mentoring activities", "rating_5", 5),
                    ("Examination Duties", "Paper setting, evaluation, invigilation", "rating_5", 5),
                ]),
                sec("Industry & Society Interaction", 15, [
                    ("Industry Consultancy", "Consultancy projects and MoUs", "rating_5", 5),
                    ("Industry Visits Organized", "Student industrial visits arranged", "rating_5", 5),
                    ("Community Outreach", "Extension activities, NSS, social initiatives", "rating_5", 5),
                ]),
            ]
        },
        {
            "name": "UGC Academic Performance Indicator (API)",
            "compliance_type": "UGC",
            "description": "API Score-based appraisal as per UGC regulations for university faculty.",
            "sections": [
                sec("Category I: Teaching & Learning", 40, [
                    ("Lectures/Practicals Delivered", "Percentage of allotted classes taken", "numeric_100", 100),
                    ("Reading/Instructional Material", "Published teaching material", "numeric_100", 100),
                    ("Use of Participatory Methods", "ICT, experiential learning", "numeric_100", 100),
                    ("Examination Duties", "Paper setting, evaluation, result analysis", "numeric_100", 100),
                    ("Student Mentoring", "Tutor/mentor roles, project guidance", "numeric_100", 100),
                ]),
                sec("Category II: Professional Development", 25, [
                    ("Conferences/Seminars Attended", "National and international participation", "numeric_100", 100),
                    ("Papers Presented", "Research papers presented at events", "numeric_100", 100),
                    ("Invited Lectures/Talks", "Resource person at academic events", "numeric_100", 100),
                    ("Training/Refresher Courses", "Orientation, refresher, short-term courses", "numeric_100", 100),
                ]),
                sec("Category III: Research & Publications", 35, [
                    ("Research Papers Published", "Journals with ISSN, impact factor", "numeric_100", 100),
                    ("Books/Chapters Published", "Authored or edited books with ISBN", "numeric_100", 100),
                    ("Research Projects", "Completed and ongoing funded projects", "numeric_100", 100),
                    ("PhD Guidance", "Students guided for PhD completion", "numeric_100", 100),
                    ("Policy Documents/Awards", "Academic awards, policy contributions", "numeric_100", 100),
                ]),
            ]
        },
        {
            "name": "CBSE School Teacher Appraisal",
            "compliance_type": "CBSE",
            "description": "Performance appraisal form for CBSE-affiliated school teachers.",
            "sections": [
                sec("Teaching Effectiveness", 35, [
                    ("Lesson Planning", "Quality and regularity of lesson plans", "rating_5", 5),
                    ("Classroom Delivery", "Engagement, clarity, and pace", "rating_5", 5),
                    ("Assessment & Evaluation", "Regular tests, assignments, feedback", "rating_5", 5),
                    ("Student Performance", "Class average, improvement trends", "rating_5", 5),
                    ("Use of Teaching Aids", "Smart boards, labs, digital tools", "rating_5", 5),
                ]),
                sec("Student Development", 25, [
                    ("Inclusive Education", "Support for slow learners, special needs", "rating_5", 5),
                    ("Student Counselling", "Guidance and emotional support", "rating_5", 5),
                    ("Parent Interaction", "Regular PTMs, communication", "rating_5", 5),
                    ("Values & Life Skills", "Inculcating discipline, ethics", "rating_5", 5),
                ]),
                sec("Co-curricular Activities", 15, [
                    ("Club/Activity Coordination", "Managing school clubs, sports, arts", "rating_5", 5),
                    ("Events & Competitions", "Organizing/participating in events", "rating_5", 5),
                    ("Community Service", "Social responsibility activities", "rating_5", 5),
                ]),
                sec("Professional Growth", 15, [
                    ("Workshops/Training", "Attended professional development programs", "rating_5", 5),
                    ("Curriculum Development", "Contribution to syllabus/material", "rating_5", 5),
                    ("Peer Learning", "Collaborative teaching, mentoring juniors", "rating_5", 5),
                ]),
                sec("Administrative Contribution", 10, [
                    ("Duty Compliance", "Punctuality, adherence to schedules", "rating_5", 5),
                    ("Record Maintenance", "Attendance, marks, documentation", "rating_5", 5),
                    ("School Functions", "Participation in school events", "rating_5", 5),
                ]),
            ]
        }
    ]

    created = []
    for d in defaults:
        existing = await db.appraisal_templates.find_one(
            {"entity_id": entity_id, "compliance_type": d["compliance_type"]}, {"_id": 0}
        )
        if existing:
            continue
        tpl = {
            "template_id": f"tpl_{uuid.uuid4().hex[:12]}",
            "entity_id": entity_id,
            **d,
            "is_active": True,
            "created_by": current_user.get("user_id"),
            "created_by_name": current_user.get("name", ""),
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        await db.appraisal_templates.insert_one(tpl)
        tpl.pop("_id", None)
        created.append(tpl["name"])
    return {"message": f"Seeded {len(created)} templates", "templates": created}


# ==================== APPRAISAL CYCLES & APPRAISALS (TEMPLATE-BASED) ====================

@router.post("/appraisal/cycles")
async def create_appraisal_cycle_v2(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """Create a new appraisal cycle linked to a template"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can create cycles")
    body = await request.json()
    name = body.get("name")
    entity_id = body.get("entity_id") or current_user.get("entity_id", "")
    template_id = body.get("template_id")
    start_date = body.get("start_date")
    end_date = body.get("end_date")

    if not name or not template_id or not start_date or not end_date:
        raise HTTPException(status_code=400, detail="name, template_id, start_date, end_date required")

    tpl = await db.appraisal_templates.find_one({"template_id": template_id}, {"_id": 0})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")

    cycle = {
        "cycle_id": f"cycle_{uuid.uuid4().hex[:10]}",
        "entity_id": entity_id,
        "name": name,
        "template_id": template_id,
        "template_name": tpl.get("name", ""),
        "compliance_type": tpl.get("compliance_type", ""),
        "start_date": start_date,
        "end_date": end_date,
        "status": "Active",
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.appraisal_cycles.insert_one(cycle)
    cycle.pop("_id", None)
    return cycle

@router.get("/appraisal/cycles")
async def get_appraisal_cycles(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get appraisal cycles"""
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    cycles = await db.appraisal_cycles.find(query, {"_id": 0}).sort("created_at", -1).to_list(100)
    return cycles

@router.post("/appraisals")
async def create_appraisal_v2(request: Request, current_user: dict = Depends(get_current_user)):
    """Create appraisals from a cycle + template. Can create for one employee or bulk."""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can create appraisals")
    body = await request.json()
    cycle_id = body.get("cycle_id")
    employee_ids = body.get("employee_ids", [])

    if not cycle_id or not employee_ids:
        raise HTTPException(status_code=400, detail="cycle_id and employee_ids required")

    cycle = await db.appraisal_cycles.find_one({"cycle_id": cycle_id}, {"_id": 0})
    if not cycle:
        raise HTTPException(status_code=404, detail="Cycle not found")

    tpl = await db.appraisal_templates.find_one({"template_id": cycle.get("template_id")}, {"_id": 0})
    if not tpl:
        raise HTTPException(status_code=404, detail="Template not found")

    # Build clean sections with empty scores
    clean_sections = []
    for sec in tpl.get("sections", []):
        clean_criteria = []
        for crit in sec.get("criteria", []):
            clean_criteria.append({
                "criteria_id": crit["criteria_id"],
                "name": crit["name"],
                "description": crit.get("description", ""),
                "scoring_type": crit.get("scoring_type", "rating_5"),
                "max_score": crit.get("max_score", 5),
                "self_score": None,
                "self_comment": "",
                "hod_score": None,
                "hod_comment": ""
            })
        clean_sections.append({
            "section_id": sec["section_id"],
            "title": sec["title"],
            "weightage": sec.get("weightage", 0),
            "criteria": clean_criteria
        })

    created = []
    for emp_id in employee_ids:
        existing = await db.appraisals.find_one({"cycle_id": cycle_id, "employee_id": emp_id}, {"_id": 0})
        if existing:
            continue
        emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1, "department": 1, "entity_id": 1, "designation": 1})
        if not emp:
            continue
        appraisal = {
            "appraisal_id": f"appr_{uuid.uuid4().hex[:10]}",
            "cycle_id": cycle_id,
            "cycle_name": cycle.get("name", ""),
            "template_id": tpl["template_id"],
            "template_name": tpl.get("name", ""),
            "compliance_type": tpl.get("compliance_type", ""),
            "employee_id": emp_id,
            "employee_name": f"{emp.get('first_name','')} {emp.get('last_name','')}",
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "entity_id": emp.get("entity_id", ""),
            "period": cycle.get("name", ""),
            "status": "draft",
            "sections": clean_sections,
            "self_total_score": 0,
            "hod_total_score": 0,
            "final_score": 0,
            "final_grade": "",
            "self_submitted_at": None,
            "hod_reviewed_at": None,
            "hr_finalized_at": None,
            "hod_overall_comment": "",
            "hr_final_comment": "",
            "hr_recommendation": "",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        await db.appraisals.insert_one(appraisal)
        appraisal.pop("_id", None)
        created.append(appraisal["appraisal_id"])
    return {"message": f"Created {len(created)} appraisals", "appraisal_ids": created}

@router.get("/appraisals")
async def get_appraisals(
    employee_id: Optional[str] = None,
    cycle_id: Optional[str] = None,
    status: Optional[str] = None,
    entity_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get appraisals based on role"""
    query = {}
    user_role = current_user.get("role")

    if user_role == "employee":
        emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
        if emp:
            query["employee_id"] = emp["employee_id"]
        else:
            return []
    elif user_role == "hod":
        user_dept = current_user.get("department")
        user_entity = current_user.get("entity_id")
        if user_dept:
            dept_employees = await db.employees.find(
                {"department": user_dept, "entity_id": user_entity},
                {"employee_id": 1, "_id": 0}
            ).to_list(1000)
            emp_ids = [e["employee_id"] for e in dept_employees]
            own_emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
            if own_emp and own_emp["employee_id"] not in emp_ids:
                emp_ids.append(own_emp["employee_id"])
            query["employee_id"] = {"$in": emp_ids}
        if user_entity:
            query["entity_id"] = user_entity
    elif user_role in ["principal", "dean"]:
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role == "super_admin":
        if entity_id:
            query["entity_id"] = entity_id
    elif user_role in ["hr", "admin"]:
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]

    if employee_id and "employee_id" not in query:
        query["employee_id"] = employee_id
    if cycle_id:
        query["cycle_id"] = cycle_id
    if status:
        query["status"] = status

    appraisals = await db.appraisals.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return appraisals

@router.get("/appraisals/cross-institute-summary")
async def cross_institute_summary(current_user: dict = Depends(get_current_user)):
    """Super Admin: Summary of appraisals across all institutes"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    entities = await db.entities.find({}, {"_id": 0, "entity_id": 1, "name": 1}).to_list(100)
    result = []
    for ent in entities:
        eid = ent["entity_id"]
        total = await db.appraisals.count_documents({"entity_id": eid})
        draft = await db.appraisals.count_documents({"entity_id": eid, "status": "draft"})
        submitted = await db.appraisals.count_documents({"entity_id": eid, "status": "self_submitted"})
        reviewed = await db.appraisals.count_documents({"entity_id": eid, "status": "hod_reviewed"})
        finalized = await db.appraisals.count_documents({"entity_id": eid, "status": "finalized"})
        templates = await db.appraisal_templates.count_documents({"entity_id": eid})
        result.append({
            "entity_id": eid,
            "entity_name": ent.get("name", ""),
            "total_appraisals": total,
            "draft": draft,
            "self_submitted": submitted,
            "hod_reviewed": reviewed,
            "finalized": finalized,
            "templates_count": templates
        })
    return result

@router.get("/appraisals/{appraisal_id}")
async def get_appraisal(appraisal_id: str, current_user: dict = Depends(get_current_user)):
    appraisal = await db.appraisals.find_one({"appraisal_id": appraisal_id}, {"_id": 0})
    if not appraisal:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    # Auto-populate attendance metrics
    emp_id = appraisal.get("employee_id")
    if emp_id:
        records = await db.attendance.find({"employee_id": emp_id}, {"_id": 0}).to_list(500)
        total = len(records)
        present = sum(1 for r in records if r.get("status") == "present")
        late = sum(1 for r in records if r.get("late_mark"))
        on_time = max(0, present - late)
        wh = [r.get("work_hours", 0) for r in records if r.get("work_hours")]
        appraisal["attendance_metrics"] = {
            "total_days": total,
            "present_days": present,
            "absent_days": sum(1 for r in records if r.get("status") == "absent"),
            "late_count": late,
            "punctuality_score": round((on_time / present * 100), 1) if present > 0 else 0,
            "attendance_percentage": round((present / total * 100), 1) if total > 0 else 0,
            "avg_work_hours": round(sum(wh) / len(wh), 2) if wh else 0
        }
    return appraisal

@router.put("/appraisals/{appraisal_id}/self-submit")
async def self_submit_appraisal(appraisal_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Employee submits self-assessment scores for template criteria"""
    appraisal = await db.appraisals.find_one({"appraisal_id": appraisal_id}, {"_id": 0})
    if not appraisal:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
    if not emp or emp["employee_id"] != appraisal["employee_id"]:
        raise HTTPException(status_code=403, detail="Not your appraisal")
    if appraisal.get("status") not in ["draft", "self_submitted"]:
        raise HTTPException(status_code=400, detail="Cannot modify at this stage")

    body = await request.json()
    sections_data = body.get("sections", [])
    achievements = body.get("achievements", "")
    improvements = body.get("improvements", "")

    # Merge self scores into appraisal sections
    sections = appraisal.get("sections", [])
    score_map = {}
    for sd in sections_data:
        for c in sd.get("criteria", []):
            score_map[c["criteria_id"]] = (c.get("self_score"), c.get("self_comment", ""))

    total_weighted = 0
    total_weight = 0
    for sec in sections:
        sec_score = 0
        sec_max = 0
        for crit in sec.get("criteria", []):
            if crit["criteria_id"] in score_map:
                crit["self_score"], crit["self_comment"] = score_map[crit["criteria_id"]]
            if crit["self_score"] is not None and crit.get("scoring_type") != "text":
                sec_score += float(crit["self_score"])
                sec_max += float(crit["max_score"])
        sec_pct = (sec_score / sec_max * 100) if sec_max > 0 else 0
        total_weighted += sec_pct * sec.get("weightage", 0)
        total_weight += sec.get("weightage", 0)

    self_total = total_weighted / total_weight if total_weight > 0 else 0

    update = {
        "sections": sections,
        "self_total_score": round(self_total, 2),
        "self_achievements": achievements,
        "self_improvements": improvements,
        "status": "self_submitted",
        "self_submitted_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.appraisals.update_one({"appraisal_id": appraisal_id}, {"$set": update})
    return {"message": "Self-assessment submitted", "self_total_score": self_total}

@router.put("/appraisals/{appraisal_id}/hod-review")
async def hod_review_appraisal_v2(appraisal_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HOD reviews and scores the appraisal"""
    if current_user.get("role") not in ["hod", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HOD can review")
    appraisal = await db.appraisals.find_one({"appraisal_id": appraisal_id}, {"_id": 0})
    if not appraisal:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    if appraisal.get("status") not in ["self_submitted", "hod_reviewed"]:
        raise HTTPException(status_code=400, detail="Appraisal not ready for HOD review")

    body = await request.json()
    sections_data = body.get("sections", [])
    overall_comment = body.get("overall_comment", "")

    score_map = {}
    for sd in sections_data:
        for c in sd.get("criteria", []):
            score_map[c["criteria_id"]] = (c.get("hod_score"), c.get("hod_comment", ""))

    sections = appraisal.get("sections", [])
    total_weighted = 0
    total_weight = 0
    for sec in sections:
        sec_score = 0
        sec_max = 0
        for crit in sec.get("criteria", []):
            if crit["criteria_id"] in score_map:
                crit["hod_score"], crit["hod_comment"] = score_map[crit["criteria_id"]]
            if crit["hod_score"] is not None and crit.get("scoring_type") != "text":
                sec_score += float(crit["hod_score"])
                sec_max += float(crit["max_score"])
        sec_pct = (sec_score / sec_max * 100) if sec_max > 0 else 0
        total_weighted += sec_pct * sec.get("weightage", 0)
        total_weight += sec.get("weightage", 0)

    hod_total = total_weighted / total_weight if total_weight > 0 else 0
    # Final = average of self and HOD
    final = (appraisal.get("self_total_score", 0) + hod_total) / 2

    if final >= 90: grade = "A+"
    elif final >= 80: grade = "A"
    elif final >= 70: grade = "B+"
    elif final >= 60: grade = "B"
    elif final >= 50: grade = "C"
    else: grade = "D"

    update = {
        "sections": sections,
        "hod_total_score": round(hod_total, 2),
        "final_score": round(final, 2),
        "final_grade": grade,
        "hod_overall_comment": overall_comment,
        "hod_reviewer_name": current_user.get("name", ""),
        "status": "hod_reviewed",
        "hod_reviewed_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.appraisals.update_one({"appraisal_id": appraisal_id}, {"$set": update})
    return {"message": "HOD review completed", "hod_total_score": hod_total, "final_score": final, "grade": grade}

@router.put("/appraisals/{appraisal_id}/hr-finalize")
async def hr_finalize_appraisal(appraisal_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR finalizes the appraisal"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can finalize")
    appraisal = await db.appraisals.find_one({"appraisal_id": appraisal_id}, {"_id": 0})
    if not appraisal:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    if appraisal.get("status") != "hod_reviewed":
        raise HTTPException(status_code=400, detail="Appraisal must be reviewed by HOD first")

    body = await request.json()
    comment = body.get("comment", "")
    recommendation = body.get("recommendation", "approve")
    final_grade_override = body.get("final_grade_override")

    grade = final_grade_override or appraisal.get("final_grade", "")

    # Update employee API score
    await db.employees.update_one(
        {"employee_id": appraisal["employee_id"]},
        {"$set": {"api_score": appraisal.get("final_score", 0)}}
    )

    update = {
        "status": "finalized",
        "final_grade": grade,
        "hr_final_comment": comment,
        "hr_recommendation": recommendation,
        "hr_finalized_at": datetime.now(timezone.utc).isoformat(),
        "hr_finalizer_name": current_user.get("name", ""),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.appraisals.update_one({"appraisal_id": appraisal_id}, {"$set": update})
    return {"message": "Appraisal finalized", "grade": grade}


