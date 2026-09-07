"""SGI Faculty Performance Appraisal.

Workflow:
  HR creates a cycle (academic year) + eligibility rule (date of joining) and assigns staff
  -> Staff fills PART I (A) + PART I (B) and submits
  -> HOD scores PART II (24 parameters x multiplying factor, out of 700) with guidelines
     (for a HOD's own form, the Director does this scoring instead)
  -> Director fills PART III (agree / differ) + Final Remarks (recommended / not recommended)
  -> HR prints the consolidated report.
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter()

HR_ROLES = ("hr", "admin", "super_admin")
DIRECTOR_ROLES = ("director", "principal", "super_admin")
MAX_POINTS = 700
ELIGIBLE_CUTOFF = 420

# ---------------------------------------------------------------- PART II config
# (parameter, multiplying factor, guideline rows as [criteria, points], note)
HOD_PARAMS: List[Dict[str, Any]] = [
    {"sn": 1, "key": "result_theory", "label": "Result in MSBTE Final exams for Theory courses taught", "factor": 12,
     "guideline": [["> 90 %", 5], ["80 to 90 %", 4], ["65 to 80 %", 3], ["50 to 65 %", 2], ["< 50 %", 1]]},
    {"sn": 2, "key": "result_practical", "label": "Result in MSBTE Final exams for Practical courses taught", "factor": 8,
     "guideline": [["> 95 %", 5], ["85 to 95 %", 4], ["75 to 85 %", 3], ["60 to 75 %", 2], ["< 60 %", 1]]},
    {"sn": 3, "key": "learning_material", "label": "Contribution in Subject learning material development", "factor": 10,
     "items": ["5 Question Papers with Solutions (self prepared as per MSBTE norms)",
               "Handwritten notes",
               "Video Lectures on YouTube Channel",
               "Study material available in digital format (Classroom / Drive / other technology)",
               "Self-prepared PowerPoint presentations of lectures"],
     "guideline": [["All 5 available", 5], ["Any 4 available", 4], ["Any 3 available", 3], ["Any 2 available", 2], ["Any 1 available", 1]],
     "note": "Attach / provide links, sample formats of available materials."},
    {"sn": 4, "key": "lab_development", "label": "Contribution to the Lab Development", "factor": 8,
     "items": ["Self-prepared at least 1 open ended assignment / practical related to course (not covered in manuals)",
               "Program source code / readings / measurements or any relevant demonstration material (hard or soft copy)",
               "Involvement in calibration of equipment / devices, repair & maintenance of lab equipment",
               "Getting sponsorship / grant for equipment",
               "Taking students to industry to show real-time execution of practicals"],
     "guideline": [["All 5 available", 5], ["Any 4 available", 4], ["Any 3 available", 3], ["Any 2 available", 2], ["Any 1 available", 1]],
     "note": "Attach / provide links, sample formats of available materials."},
    {"sn": 5, "key": "sgf_class_teacher", "label": "Performance as SGF / Class teacher", "factor": 10,
     "guideline": [["Regular meetings (signed by HOD/Principal same day) + well documented + 80% all-clear students + >80% attendance of all students", "4 + 1 (Class Teacher)"],
                   ["Regular meetings + > 60% all-clear students + 60% to 80% attendance", "3 + 1 (Class Teacher)"],
                   ["Regular meetings + > 40% all-clear students + 40% to 60% attendance", "2 + 1 (Class Teacher)"],
                   ["Regular meetings + > 30% all-clear students + 30% to 40% attendance", "1 + 1 (Class Teacher)"],
                   ["No regularity in conduct of meeting", 0]],
     "note": "All HODs should ensure uniform distribution of students to SGFs. At least 1 batch per year should be considered for assessment."},
    {"sn": 6, "key": "publications_books", "label": "Publications - Books", "factor": 5,
     "guideline": [["Reference / Text book by National Publication with ISBN/ISSN as single author", 5],
                   ["Reference / Text book by National Publication with ISBN/ISSN as co-author", 4],
                   ["Text book with local publication as author/s", 3]],
     "note": "Only new publications; revised editions are not considered."},
    {"sn": 7, "key": "publications_papers", "label": "Publications - Research Papers", "factor": 5,
     "guideline": [["2 papers in refereed international journal (free publication with SCOPUS/SCI/Q1/Q2 indexing & citation)", 5],
                   ["4 papers in any journal", 4],
                   ["3 papers in any journal", 3],
                   ["2 papers in any journal", 2],
                   ["1 paper in any journal", 1]],
     "note": "Google Scholar profile link must be mentioned."},
    {"sn": 8, "key": "portfolios", "label": "Portfolios", "factor": 10,
     "guideline": [["Handling 3 institute level portfolios", 5], ["Handling 2 institute level portfolios", 4],
                   ["Handling 1 institute level portfolio", 3], ["Any 2 department level portfolios", 2],
                   ["Any 1 department level portfolio", 1]],
     "note": "Order of portfolio should be attached with the form, duly signed by HOD / Principal."},
    {"sn": 9, "key": "cocurricular", "label": "Contribution in Co-curricular / Extracurricular / Extension activities", "factor": 5,
     "guideline": [["Active involvement in organizing / participating 5 activities", 5],
                   ["4 activities", 4], ["3 activities", 3], ["2 activities", 2], ["1 activity", 1]],
     "note": "Order duly signed by HOD/Principal to be attached. Separate activities not covered under portfolios."},
    {"sn": 10, "key": "student_feedback", "label": "Student feedback", "factor": 5,
     "guideline": [["> 80 % feedback index", 5], ["60 to 80 %", 4], ["50 to 60 %", 3], ["40 to 50 %", 2], ["< 40 %", 0]]},
    {"sn": 11, "key": "participation_workshops", "label": "Participation in workshop / Seminars / STTPs / Orientation", "factor": 5,
     "guideline": [["3 (greater than 5 days)", 5], ["3 (3 to 5 days)", 4], ["3 (2 to 3 days)", 3], ["2 (one day)", 2], ["Nil", 0]],
     "note": "Two extra marks if the same workshop is delivered as an expert / students motivated to participate / same workshop organized for students (any two workshops). Certificate must be signed by HOD/Principal within 8 days."},
    {"sn": 12, "key": "organization_workshops", "label": "Organization of workshops / Seminars / Webinars", "factor": 8,
     "guideline": [["2 (greater than 5 days)", 5], ["2 (3 to 5 days)", 4], ["1 (2 to 3 days)", 3], ["1 (one day)", 2]],
     "note": "Marks awarded only if he/she worked as coordinator. Attach order / workshop flyer."},
    {"sn": 13, "key": "innovation", "label": "Innovation Introduced in the Institute", "factor": 8,
     "guideline": [["5 activities in the year", 5], ["4 activities", 4], ["3 activities", 3], ["2 activities", 2], ["1 activity", 1]],
     "note": "Attach approval letter of innovation signed by Principal/HOD. Only innovations directly benefitting the institute, students and staff, and which are unique."},
    {"sn": 14, "key": "research_guidance", "label": "Research Guidance to the students", "factor": 5,
     "guideline": [["Per year 1 group of students participated, paper presented and won prize", 5],
                   ["Per year 2 groups participated, paper presented and participated in any competition", 4],
                   ["Research guidance for final year student", 2]]},
    {"sn": 15, "key": "consultancy", "label": "Industrial Consultancies / Revenue Generation", "factor": 7,
     "guideline": [["Revenue generated for college > Rs. 1 Lakh", 5], ["> Rs. 50,000", 4], ["> Rs. 25,000", 3],
                   ["> Rs. 15,000", 2], ["> Rs. 5,000", 1]],
     "note": "Attach statement of account duly signed by Accounts Officer and Principal."},
    {"sn": 16, "key": "examination_activities", "label": "Performance in Examination related activities", "factor": 5,
     "guideline": [["5 activities", 5], ["4 activities", 4], ["3 activities", 3], ["2 activities", 2], ["1 activity", 1]]},
    {"sn": 17, "key": "higher_education", "label": "Pursual of Higher Education", "factor": 4,
     "guideline": [["Ph.D. awarded", 5], ["Ph.D. registered", 4], ["PET qualified / ME / MTech / SET / NET", 3]],
     "note": "Attach proofs / certificates or documents."},
    {"sn": 18, "key": "awards", "label": "Individual Awards & Recognition", "factor": 2,
     "guideline": [["State or Central Govt. body award", 5], ["National level professional body award", 4],
                   ["State level professional body award", 3], ["State level local body award", 2], ["Local level award", 1]]},
    {"sn": 19, "key": "student_competitions", "label": "Guidance to students for various Competitions", "factor": 7,
     "guideline": [["Guided 10 students", 5], ["Guided 8 students", 4], ["Guided 5 students", 3],
                   ["Guided 3 students", 2], ["Guided 2 students", 1]],
     "note": "Attach approval letter of HOD mentioning the list of students with signature."},
    {"sn": 20, "key": "admission", "label": "Admission (only provisional admission)", "factor": 7,
     "guideline": [["15 and above admissions", 5], ["11 to 15 admissions", 4], ["6 to 10 admissions", 3],
                   ["3 to 5 admissions", 2], ["1 to 2 admissions", 1]],
     "note": "Attach statement duly signed by Accounts Officer and Principal."},
    {"sn": 21, "key": "professional_body", "label": "Professional Body membership", "factor": 1,
     "guideline": [["National level professional body membership with active participation in events", 5],
                   ["National level professional body membership with participation", 4],
                   ["National level professional body membership", 3],
                   ["State / local professional body membership with participation", 2],
                   ["State / local professional body membership", 1]]},
    {"sn": 22, "key": "other_contribution", "label": "Any Other Contribution", "factor": 1,
     "guideline": [["Award 1 to 5 points based on any other contribution to Department / Institute / Trust (at least 1 per activity)", "1 - 5"]],
     "note": "Attach proofs / certificates or documents."},
    {"sn": 23, "key": "next_period_planning", "label": "Planning for Next evaluation Period", "factor": 1,
     "guideline": [["Completed all previous year plans & detailed planning for current year activities", 5],
                   ["Completed most previous year plans & planning for current year", 4],
                   ["Partially completed previous plans & planning for current year", 3],
                   ["Limited completion & basic planning", 2], ["Minimal planning", 1]]},
    {"sn": 24, "key": "strength_weakness", "label": "Declaring Strength & weakness", "factor": 1,
     "guideline": [["3 strengths and 3 weaknesses declared", 5], ["2 strengths and 2 weaknesses declared", 3],
                   ["1 strength and 1 weakness declared", 1]]},
]
PARAM_BY_KEY = {p["key"]: p for p in HOD_PARAMS}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_hr(u: dict) -> bool:
    return u.get("role") in HR_ROLES


def _is_director(u: dict) -> bool:
    return u.get("role") in DIRECTOR_ROLES


async def _own_employee(u: dict) -> Optional[dict]:
    return await db.employees.find_one({"email": u.get("email")}, {"_id": 0})


def _blank_eval() -> Dict[str, Any]:
    return {
        "params": [{"key": p["key"], "sn": p["sn"], "label": p["label"], "factor": p["factor"],
                    "score": None, "points": 0, "remark": ""} for p in HOD_PARAMS],
        "total_points": 0, "max_points": MAX_POINTS, "eligible": False,
        "overall_remark": "", "unsatisfactory_reasons": "",
        "evaluator_name": "", "evaluator_role": "", "evaluated_at": None,
    }


async def _entity_scope(entity_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Match the entity and every descendant institute, so a cycle created at the
    trust/parent level still covers staff sitting in child institutes."""
    if not entity_id:
        return None
    from helpers.entity_tree import get_descendant_entity_ids
    return {"$in": await get_descendant_entity_ids(entity_id)}


# ================================================================ META
@router.get("/faculty-appraisal/meta")
async def fa_meta(current_user: dict = Depends(get_current_user)):
    """Part II parameters + HOD evaluation guidelines + workflow constants."""
    return {
        "params": HOD_PARAMS,
        "max_points": MAX_POINTS,
        "eligible_cutoff": ELIGIBLE_CUTOFF,
        "statuses": ["pending", "submitted", "hod_evaluated", "approved", "returned"],
    }


# ================================================================ CYCLES
@router.post("/faculty-appraisal/cycles")
async def fa_create_cycle(request: Request, current_user: dict = Depends(get_current_user)):
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can create appraisal cycles")
    body = await request.json()
    academic_year = (body.get("academic_year") or "").strip()
    if not academic_year:
        raise HTTPException(status_code=400, detail="academic_year is required (e.g. 2024-25)")
    cycle = {
        "cycle_id": f"facy_{uuid.uuid4().hex[:10]}",
        "entity_id": body.get("entity_id") or current_user.get("entity_id", ""),
        "academic_year": academic_year,
        "name": body.get("name") or f"Faculty Performance Appraisal {academic_year}",
        "joined_on_or_before": body.get("joined_on_or_before") or "",
        "min_service_months": int(body.get("min_service_months") or 0),
        "as_on_date": body.get("as_on_date") or "",
        "submission_deadline": body.get("submission_deadline") or "",
        "status": "open",
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": _now(),
    }
    await db.fa_cycles.insert_one(cycle)
    cycle.pop("_id", None)
    return cycle


@router.get("/faculty-appraisal/cycles")
async def fa_list_cycles(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query: Dict[str, Any] = {}
    if entity_id:
        query["entity_id"] = await _entity_scope(entity_id)
    elif current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = await _entity_scope(current_user["entity_id"])
    cycles = await db.fa_cycles.find(query, {"_id": 0}).sort("created_at", -1).to_list(200)
    for c in cycles:
        c["assigned_count"] = await db.fa_forms.count_documents({"cycle_id": c["cycle_id"]})
        c["submitted_count"] = await db.fa_forms.count_documents(
            {"cycle_id": c["cycle_id"], "status": {"$in": ["submitted", "hod_evaluated", "approved"]}})
        c["approved_count"] = await db.fa_forms.count_documents({"cycle_id": c["cycle_id"], "status": "approved"})
    return cycles


@router.put("/faculty-appraisal/cycles/{cycle_id}")
async def fa_update_cycle(cycle_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit appraisal cycles")
    body = await request.json()
    allowed = {"name", "academic_year", "joined_on_or_before", "min_service_months",
               "as_on_date", "submission_deadline", "status"}
    update = {k: v for k, v in body.items() if k in allowed}
    update["updated_at"] = _now()
    r = await db.fa_cycles.update_one({"cycle_id": cycle_id}, {"$set": update})
    if r.matched_count == 0:
        raise HTTPException(status_code=404, detail="Cycle not found")
    return await db.fa_cycles.find_one({"cycle_id": cycle_id}, {"_id": 0})


@router.delete("/faculty-appraisal/cycles/{cycle_id}")
async def fa_delete_cycle(cycle_id: str, current_user: dict = Depends(get_current_user)):
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can delete appraisal cycles")
    await db.fa_forms.delete_many({"cycle_id": cycle_id})
    r = await db.fa_cycles.delete_one({"cycle_id": cycle_id})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Cycle not found")
    return {"message": "Cycle and its appraisal forms deleted"}


def _months_between(joining: str, as_on: str) -> Optional[int]:
    try:
        j = datetime.fromisoformat(str(joining)[:10])
        a = datetime.fromisoformat(str(as_on)[:10])
    except Exception:
        return None
    return (a.year - j.year) * 12 + (a.month - j.month) - (1 if a.day < j.day else 0)


@router.get("/faculty-appraisal/cycles/{cycle_id}/eligible-employees")
async def fa_eligible_employees(cycle_id: str, current_user: dict = Depends(get_current_user)):
    """Staff list with an `eligible` flag computed from the cycle's date-of-joining rule.
    HR can still tick / untick individuals before assigning."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view eligibility")
    cycle = await db.fa_cycles.find_one({"cycle_id": cycle_id}, {"_id": 0})
    if not cycle:
        raise HTTPException(status_code=404, detail="Cycle not found")

    q: Dict[str, Any] = {"is_active": True}
    if cycle.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        scope = await get_descendant_entity_ids(cycle["entity_id"])
        q["entity_id"] = {"$in": scope}
    emps = await db.employees.find(q, {
        "_id": 0, "employee_id": 1, "employee_code": 1, "first_name": 1, "last_name": 1,
        "department": 1, "designation": 1, "date_of_joining": 1, "email": 1, "entity_id": 1,
    }).sort("department", 1).to_list(5000)

    assigned = {f["employee_id"]: f for f in await db.fa_forms.find(
        {"cycle_id": cycle_id}, {"_id": 0, "employee_id": 1, "form_id": 1, "status": 1}).to_list(5000)}

    cutoff = cycle.get("joined_on_or_before") or ""
    min_months = int(cycle.get("min_service_months") or 0)
    as_on = cycle.get("as_on_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    out = []
    for e in emps:
        doj = (e.get("date_of_joining") or "")[:10]
        eligible = True
        reason = ""
        if not doj:
            eligible, reason = False, "Date of joining missing"
        else:
            if cutoff and doj > cutoff:
                eligible, reason = False, f"Joined after {cutoff}"
            if eligible and min_months > 0:
                m = _months_between(doj, as_on)
                if m is None or m < min_months:
                    eligible, reason = False, f"Service {m if m is not None else '?'} months < {min_months}"
        f = assigned.get(e["employee_id"])
        out.append({
            "employee_id": e["employee_id"],
            "employee_code": e.get("employee_code", ""),
            "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
            "department": e.get("department", ""),
            "designation": e.get("designation", ""),
            "date_of_joining": doj,
            "eligible": eligible,
            "ineligible_reason": reason,
            "assigned": bool(f),
            "form_id": (f or {}).get("form_id"),
            "form_status": (f or {}).get("status"),
        })
    return {"cycle": cycle, "employees": out}


@router.post("/faculty-appraisal/cycles/{cycle_id}/assign")
async def fa_assign(cycle_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Create blank appraisal forms for the selected employees (idempotent)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can assign appraisal forms")
    cycle = await db.fa_cycles.find_one({"cycle_id": cycle_id}, {"_id": 0})
    if not cycle:
        raise HTTPException(status_code=404, detail="Cycle not found")
    body = await request.json()
    employee_ids: List[str] = body.get("employee_ids") or []
    if not employee_ids:
        raise HTTPException(status_code=400, detail="employee_ids required")

    created = 0
    for emp_id in employee_ids:
        if await db.fa_forms.find_one({"cycle_id": cycle_id, "employee_id": emp_id}, {"_id": 1}):
            continue
        emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
        if not emp:
            continue
        user = await db.users.find_one({"email": emp.get("email")}, {"_id": 0, "role": 1}) if emp.get("email") else None
        is_hod = (user or {}).get("role") == "hod" or "hod" in (emp.get("designation") or "").lower()
        ent = await db.entities.find_one({"entity_id": emp.get("entity_id")}, {"_id": 0, "name": 1})
        form = {
            "form_id": f"fafm_{uuid.uuid4().hex[:10]}",
            "cycle_id": cycle_id,
            "academic_year": cycle.get("academic_year", ""),
            "cycle_name": cycle.get("name", ""),
            "entity_id": emp.get("entity_id", ""),
            "employee_id": emp_id,
            "employee_name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
            "employee_email": emp.get("email", ""),
            "employee_code": emp.get("employee_code", ""),
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "is_hod": bool(is_hod),
            "status": "pending",
            "part_a": {
                "name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                "institute": (ent or {}).get("name", ""),
                "designation": emp.get("designation", ""),
                "department": emp.get("department", ""),
                "email": emp.get("email", ""),
                "contact_no": emp.get("phone", "") or emp.get("mobile", ""),
                "address": emp.get("address", ""),
                "date_of_birth": (emp.get("date_of_birth") or "")[:10],
                "doj_institution": (emp.get("date_of_joining") or "")[:10],
                "doj_present_post": (emp.get("date_of_joining") or "")[:10],
            },
            "part_b": {},
            "hr_absence": {"cl": "", "ml": "", "lwp": "", "late_marks": "", "hr_name": "", "hr_date": ""},
            "evaluation": _blank_eval(),
            "review": {"agreement": "", "reasons": "", "reviewer_name": "", "reviewed_at": None},
            "director": {"decision": "", "remarks": "", "director_name": "", "approved_at": None},
            "return_note": "",
            "submitted_at": None,
            "created_by": current_user.get("user_id"),
            "created_at": _now(),
            "updated_at": _now(),
        }
        await db.fa_forms.insert_one(form)
        created += 1
    return {"message": f"Assigned appraisal form to {created} staff", "created": created}


@router.delete("/faculty-appraisal/forms/{form_id}")
async def fa_delete_form(form_id: str, current_user: dict = Depends(get_current_user)):
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can remove appraisal forms")
    r = await db.fa_forms.delete_one({"form_id": form_id})
    if r.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Form not found")
    return {"message": "Appraisal form removed"}


# ================================================================ FORMS
async def _hod_scope(current_user: dict):
    """Every department this HOD heads (own department + all departments whose
    `hod_id` points at them, e.g. the same HOD for Degree AND Diploma CSE), plus
    the institutes those departments belong to. Names are matched case- and
    spacing-insensitively because Degree/Diploma lists are often typed slightly
    differently ("CSE " vs "cse")."""
    emp = await _own_employee(current_user)
    names, entity_ids = set(), set()
    if current_user.get("department"):
        names.add(current_user["department"])
    if emp and emp.get("department"):
        names.add(emp["department"])
    ids = [v for v in (current_user.get("user_id"), current_user.get("employee_id"),
                       (emp or {}).get("employee_id"), current_user.get("email")) if v]
    if ids:
        docs = await db.departments.find(
            {"$or": [{"hod_id": {"$in": ids}}, {"hod_email": {"$in": ids}}]},
            {"_id": 0, "name": 1, "entity_id": 1}).to_list(200)
        for d in docs:
            if d.get("name"):
                names.add(d["name"])
            if d.get("entity_id"):
                entity_ids.add(d["entity_id"])
    if current_user.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        entity_ids.update(await get_descendant_entity_ids(current_user["entity_id"]))
    return emp, sorted(names), sorted(entity_ids)


def _name_regexes(names: List[str]) -> List[Dict[str, Any]]:
    import re as _re
    return [{"$regex": f"^\\s*{_re.escape(n.strip())}\\s*$", "$options": "i"} for n in names if n and n.strip()]


@router.get("/faculty-appraisal/forms")
async def fa_list_forms(
    cycle_id: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    role = current_user.get("role")
    query: Dict[str, Any] = {}
    if cycle_id:
        query["cycle_id"] = cycle_id
    if status:
        query["status"] = status

    if role == "hod":
        emp, dept_names, entity_ids = await _hod_scope(current_user)
        or_clause: List[Dict[str, Any]] = []
        for rx in _name_regexes(dept_names):
            d: Dict[str, Any] = {"department": rx, "is_hod": False}
            if entity_ids:
                d["entity_id"] = {"$in": entity_ids}
            or_clause.append(d)
        if emp:
            or_clause.append({"employee_id": emp["employee_id"]})
        if not or_clause:
            return []
        query["$or"] = or_clause
    elif _is_hr(current_user) or _is_director(current_user):
        if role != "super_admin" and current_user.get("entity_id"):
            query["entity_id"] = await _entity_scope(current_user["entity_id"])
    else:
        emp = await _own_employee(current_user)
        if not emp:
            return []
        query["employee_id"] = emp["employee_id"]

    forms = await db.fa_forms.find(query, {"_id": 0}).sort("created_at", -1).to_list(3000)
    return forms


@router.get("/faculty-appraisal/forms/{form_id}")
async def fa_get_form(form_id: str, current_user: dict = Depends(get_current_user)):
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    role = current_user.get("role")
    if not (_is_hr(current_user) or _is_director(current_user) or role == "hod"):
        emp = await _own_employee(current_user)
        if not emp or emp["employee_id"] != form["employee_id"]:
            raise HTTPException(status_code=403, detail="Not your appraisal form")
    return form


async def _assert_own_form(form: dict, current_user: dict):
    if _is_hr(current_user):
        return
    emp = await _own_employee(current_user)
    if not emp or emp["employee_id"] != form["employee_id"]:
        raise HTTPException(status_code=403, detail="Not your appraisal form")


@router.put("/faculty-appraisal/forms/{form_id}/save")
async def fa_save_form(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Staff saves a draft of PART I (A) and PART I (B)."""
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    await _assert_own_form(form, current_user)
    if form.get("status") not in ("pending", "returned"):
        raise HTTPException(status_code=400, detail="Form is already submitted and cannot be edited")
    body = await request.json()
    update = {"updated_at": _now()}
    if "part_a" in body:
        update["part_a"] = body["part_a"]
    if "part_b" in body:
        update["part_b"] = body["part_b"]
    await db.fa_forms.update_one({"form_id": form_id}, {"$set": update})
    return {"message": "Draft saved"}


@router.put("/faculty-appraisal/forms/{form_id}/submit")
async def fa_submit_form(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Staff submits the form. HOD forms go straight to the Director."""
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    await _assert_own_form(form, current_user)
    if form.get("status") not in ("pending", "returned"):
        raise HTTPException(status_code=400, detail="Form is already submitted")
    body = await request.json()
    part_a = body.get("part_a") or form.get("part_a") or {}
    if not (part_a.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="Name of Faculty is required")
    await db.fa_forms.update_one({"form_id": form_id}, {"$set": {
        "part_a": part_a,
        "part_b": body.get("part_b") or form.get("part_b") or {},
        "status": "submitted",
        "return_note": "",
        "submitted_at": _now(),
        "updated_at": _now(),
    }})
    return {"message": "Appraisal form submitted",
            "next_stage": "Director evaluation" if form.get("is_hod") else "HOD evaluation"}


@router.put("/faculty-appraisal/forms/{form_id}/hr-absence")
async def fa_hr_absence(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR fills the Records of Absence block (CL / ML / LWP / late marks)."""
    if not _is_hr(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can fill records of absence")
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    body = await request.json()
    absence = {
        "cl": body.get("cl", ""), "ml": body.get("ml", ""), "lwp": body.get("lwp", ""),
        "late_marks": body.get("late_marks", ""),
        "hr_name": body.get("hr_name") or current_user.get("name", ""),
        "hr_date": body.get("hr_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
    await db.fa_forms.update_one({"form_id": form_id},
                                {"$set": {"hr_absence": absence, "updated_at": _now()}})
    return {"message": "Records of absence saved", "hr_absence": absence}


@router.put("/faculty-appraisal/forms/{form_id}/evaluate")
async def fa_evaluate(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """PART II scoring. HOD scores staff of their department; the Director scores HOD forms."""
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    role = current_user.get("role")
    if form.get("is_hod"):
        if not _is_director(current_user):
            raise HTTPException(status_code=403, detail="A HOD's appraisal can only be evaluated by the Director")
    else:
        if role != "hod" and not _is_director(current_user):
            raise HTTPException(status_code=403, detail="Only the HOD (or Director) can evaluate this appraisal")
        if role == "hod":
            emp = await _own_employee(current_user)
            if emp and emp["employee_id"] == form["employee_id"]:
                raise HTTPException(status_code=403, detail="You cannot evaluate your own appraisal")
    if form.get("status") not in ("submitted", "hod_evaluated"):
        raise HTTPException(status_code=400, detail="Staff has not submitted this form yet")
    # Once the HOD confirms Part II the scores are locked. Re-scoring needs the
    # Principal / Super Admin to unlock the form first.
    if form.get("evaluation_locked"):
        raise HTTPException(
            status_code=403,
            detail="This evaluation is locked after submission. The Principal / Super Admin must unlock it before the scores can be changed.")

    body = await request.json()
    incoming = {p.get("key"): p for p in (body.get("params") or [])}
    params = []
    total = 0
    for spec in HOD_PARAMS:
        raw = incoming.get(spec["key"], {})
        score = raw.get("score")
        try:
            score = None if score in (None, "") else float(score)
        except (TypeError, ValueError):
            score = None
        if score is not None:
            score = max(0.0, min(5.0, score))
        points = round((score or 0) * spec["factor"], 2)
        total += points
        params.append({"key": spec["key"], "sn": spec["sn"], "label": spec["label"], "factor": spec["factor"],
                       "score": score, "points": points, "remark": raw.get("remark", "")})
    total = round(total, 2)
    missing = [p["sn"] for p in params if p["score"] is None]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Please score all {len(HOD_PARAMS)} parameters before confirming. "
                   f"Missing: parameter {', '.join(str(m) for m in missing[:8])}"
                   + (" ..." if len(missing) > 8 else ""))
    evaluation = {
        "params": params,
        "total_points": total,
        "max_points": MAX_POINTS,
        "percentage": round(total / MAX_POINTS * 100, 2),
        "eligible": total >= ELIGIBLE_CUTOFF,
        "overall_remark": body.get("overall_remark", ""),
        "unsatisfactory_reasons": body.get("unsatisfactory_reasons", ""),
        "evaluator_name": current_user.get("name", ""),
        "evaluator_role": role,
        "evaluated_at": _now(),
    }
    await db.fa_forms.update_one({"form_id": form_id}, {"$set": {
        "evaluation": evaluation, "status": "hod_evaluated",
        "evaluation_locked": True,
        "evaluation_locked_at": _now(),
        "evaluation_locked_by": current_user.get("name", ""),
        "updated_at": _now()}})
    return {"message": "Evaluation submitted, locked and forwarded to Director",
            "total_points": total, "eligible": evaluation["eligible"], "locked": True}


@router.put("/faculty-appraisal/forms/{form_id}/unlock-evaluation")
async def fa_unlock_evaluation(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Principal / Director / Super Admin consent to reopen a locked Part II evaluation."""
    if not _is_director(current_user):
        raise HTTPException(status_code=403,
                            detail="Only the Principal / Director / Super Admin can unlock a submitted evaluation")
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    if not form.get("evaluation_locked"):
        raise HTTPException(status_code=400, detail="This evaluation is not locked")
    if form.get("status") == "approved":
        raise HTTPException(status_code=400, detail="A finalised appraisal cannot be unlocked")
    body = await request.json()
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Please state why this evaluation is being unlocked")
    entry = {"reason": reason, "by": current_user.get("name", ""), "role": current_user.get("role"),
             "at": _now(), "previous_total": (form.get("evaluation") or {}).get("total_points")}
    await db.fa_forms.update_one({"form_id": form_id}, {
        "$set": {"evaluation_locked": False, "status": "submitted", "updated_at": _now()},
        "$push": {"unlock_history": entry},
    })
    return {"message": "Evaluation unlocked — the HOD can now revise Part II"}


@router.put("/faculty-appraisal/forms/{form_id}/director-approve")
async def fa_director_approve(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """PART III (agree / differ) + Final Remarks (recommended / not recommended)."""
    if not _is_director(current_user):
        raise HTTPException(status_code=403, detail="Only the Director / Principal can give final approval")
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    if form.get("status") != "hod_evaluated":
        raise HTTPException(status_code=400, detail="Evaluation (Part II) must be completed first")
    body = await request.json()
    decision = body.get("decision")
    if decision not in ("recommended", "not_recommended"):
        raise HTTPException(status_code=400, detail="decision must be 'recommended' or 'not_recommended'")
    agreement = body.get("agreement") or "agree"
    if agreement == "differ" and not (body.get("reasons") or "").strip():
        raise HTTPException(status_code=400, detail="Reasons are required when differing from the HOD assessment")
    await db.fa_forms.update_one({"form_id": form_id}, {"$set": {
        "review": {
            "agreement": agreement,
            "reasons": body.get("reasons", ""),
            "reviewer_name": body.get("reviewer_name") or current_user.get("name", ""),
            "reviewed_at": _now(),
        },
        "director": {
            "decision": decision,
            "remarks": body.get("remarks", ""),
            "director_name": body.get("director_name") or current_user.get("name", ""),
            "approved_at": _now(),
        },
        "status": "approved",
        "updated_at": _now(),
    }})
    return {"message": f"Appraisal {decision.replace('_', ' ')} and finalised"}


@router.put("/faculty-appraisal/forms/{form_id}/return")
async def fa_return_form(form_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Send a submitted form back to the staff member for correction."""
    if not (current_user.get("role") == "hod" or _is_hr(current_user) or _is_director(current_user)):
        raise HTTPException(status_code=403, detail="Not authorized")
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    if form.get("status") == "approved":
        raise HTTPException(status_code=400, detail="An approved appraisal cannot be returned")
    # A locked Part II cannot be reverted by the HOD / HR on their own.
    if form.get("evaluation_locked") and not _is_director(current_user):
        raise HTTPException(
            status_code=403,
            detail="This appraisal is locked after the HOD evaluation. Ask the Principal / Super Admin to unlock it first.")
    body = await request.json()
    await db.fa_forms.update_one({"form_id": form_id}, {"$set": {
        "status": "returned",
        "evaluation_locked": False,
        "return_note": body.get("note", ""),
        "returned_by": current_user.get("name", ""),
        "updated_at": _now(),
    }})
    return {"message": "Form returned to staff for correction"}


@router.get("/faculty-appraisal/forms/{form_id}/report")
async def fa_report(form_id: str, current_user: dict = Depends(get_current_user)):
    """Consolidated printable report: staff form + Part II evaluation + Director approval."""
    form = await db.fa_forms.find_one({"form_id": form_id}, {"_id": 0})
    if not form:
        raise HTTPException(status_code=404, detail="Appraisal form not found")
    role = current_user.get("role")
    if not (_is_hr(current_user) or _is_director(current_user) or role == "hod"):
        emp = await _own_employee(current_user)
        if not emp or emp["employee_id"] != form["employee_id"]:
            raise HTTPException(status_code=403, detail="Not your appraisal form")
    cycle = await db.fa_cycles.find_one({"cycle_id": form.get("cycle_id")}, {"_id": 0})
    ent = await db.entities.find_one({"entity_id": form.get("entity_id")}, {"_id": 0, "name": 1, "code": 1})
    return {"form": form, "cycle": cycle or {}, "entity": ent or {}, "params": HOD_PARAMS,
            "max_points": MAX_POINTS, "eligible_cutoff": ELIGIBLE_CUTOFF}
