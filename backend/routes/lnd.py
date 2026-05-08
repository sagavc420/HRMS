from fastapi import APIRouter, HTTPException, Depends
from typing import Optional
from datetime import datetime, timezone
import logging

from database import db
from auth import get_current_user, check_permission
from models import LndActivity, LndActivityCreate, LND_CATEGORIES
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()


# ==================== L&D ACTIVITY CRUD ====================

@router.post("/lnd/activities")
async def create_lnd_activity(data: LndActivityCreate, current_user: dict = Depends(get_current_user)):
    """Employee adds a new L&D activity."""
    employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee profile not found. Contact HR.")

    activity = LndActivity(
        employee_id=employee["employee_id"],
        entity_id=employee["entity_id"],
        **data.model_dump()
    )
    d = activity.model_dump()
    d["created_at"] = d["created_at"].isoformat()
    d["updated_at"] = d["updated_at"].isoformat()
    await db.lnd_activities.insert_one(d)
    d.pop("_id", None)
    await log_audit(current_user, "create", "lnd_activity", activity.activity_id, f"Created L&D activity: {data.category} - {data.title}")
    return d


@router.get("/lnd/activities")
async def get_lnd_activities(
    employee_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    category: Optional[str] = None,
    year: Optional[int] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """List L&D activities. Employees see their own; HR/Principal see entity-wide."""
    query = {}

    is_privileged = current_user.get("role") in ("super_admin", "admin", "hr", "principal", "hod")

    if employee_id and is_privileged:
        query["employee_id"] = employee_id
    elif not is_privileged:
        employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        if not employee:
            return []
        query["employee_id"] = employee["employee_id"]

    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]

    if category:
        query["category"] = category
    if status:
        query["status"] = status
    if year:
        query["date"] = {"$regex": f"^{year}"}

    activities = await db.lnd_activities.find(query, {"_id": 0}).sort("date", -1).to_list(5000)

    # Enrich with employee names for privileged users
    if is_privileged:
        emp_ids = list(set(a["employee_id"] for a in activities))
        employees = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1, "department": 1, "designation": 1}).to_list(5000)
        emp_map = {e["employee_id"]: e for e in employees}
        for a in activities:
            emp = emp_map.get(a["employee_id"], {})
            a["employee_name"] = f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip()
            a["department"] = emp.get("department", "")
            a["designation"] = emp.get("designation", "")

    return activities


@router.get("/lnd/activities/{activity_id}")
async def get_lnd_activity(activity_id: str, current_user: dict = Depends(get_current_user)):
    activity = await db.lnd_activities.find_one({"activity_id": activity_id}, {"_id": 0})
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")
    return activity


@router.put("/lnd/activities/{activity_id}")
async def update_lnd_activity(activity_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    """Employee updates their own activity, or HR verifies/rejects."""
    activity = await db.lnd_activities.find_one({"activity_id": activity_id}, {"_id": 0})
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    is_privileged = current_user.get("role") in ("super_admin", "admin", "hr", "principal")

    # Non-privileged users can only edit their own submitted activities
    if not is_privileged:
        employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        if not employee or employee["employee_id"] != activity["employee_id"]:
            raise HTTPException(status_code=403, detail="You can only edit your own activities")
        if activity.get("status") != "submitted":
            raise HTTPException(status_code=400, detail="Cannot edit a verified/rejected activity")

    update = {k: v for k, v in data.items() if k not in ("activity_id", "employee_id", "entity_id", "created_at")}
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.lnd_activities.update_one({"activity_id": activity_id}, {"$set": update})
    return await db.lnd_activities.find_one({"activity_id": activity_id}, {"_id": 0})


@router.delete("/lnd/activities/{activity_id}")
async def delete_lnd_activity(activity_id: str, current_user: dict = Depends(get_current_user)):
    activity = await db.lnd_activities.find_one({"activity_id": activity_id}, {"_id": 0})
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")

    is_privileged = current_user.get("role") in ("super_admin", "admin", "hr")
    if not is_privileged:
        employee = await db.employees.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        if not employee or employee["employee_id"] != activity["employee_id"]:
            raise HTTPException(status_code=403, detail="You can only delete your own activities")

    await db.lnd_activities.delete_one({"activity_id": activity_id})
    return {"message": "Activity deleted"}


# ==================== VERIFY / REJECT ====================

@router.put("/lnd/activities/{activity_id}/verify")
async def verify_lnd_activity(activity_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ("super_admin", "admin", "hr", "principal"):
        raise HTTPException(status_code=403, detail="Only HR/Principal can verify activities")

    result = await db.lnd_activities.update_one(
        {"activity_id": activity_id},
        {"$set": {"status": "verified", "verified_by": current_user["user_id"], "verified_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Activity not found")
    await log_audit(current_user, "verify", "lnd_activity", activity_id, f"Verified L&D activity {activity_id}")
    return {"message": "Activity verified"}


@router.put("/lnd/activities/{activity_id}/reject")
async def reject_lnd_activity(activity_id: str, reason: str = "", current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ("super_admin", "admin", "hr", "principal"):
        raise HTTPException(status_code=403, detail="Only HR/Principal can reject activities")

    result = await db.lnd_activities.update_one(
        {"activity_id": activity_id},
        {"$set": {"status": "rejected", "rejection_reason": reason, "verified_by": current_user["user_id"], "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Activity not found")
    await log_audit(current_user, "reject", "lnd_activity", activity_id, f"Rejected L&D activity {activity_id}: {reason}")
    return {"message": "Activity rejected"}


# ==================== SUMMARIES / ANALYTICS ====================

@router.get("/lnd/summary/{employee_id}")
async def get_employee_lnd_summary(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Get L&D summary for a single employee."""
    activities = await db.lnd_activities.find({"employee_id": employee_id}, {"_id": 0}).to_list(5000)

    cat_counts = {}
    year_counts = {}
    for a in activities:
        cat = a.get("category", "Other")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        yr = a.get("date", "")[:4]
        if yr:
            year_counts[yr] = year_counts.get(yr, 0) + 1

    verified = sum(1 for a in activities if a.get("status") == "verified")
    submitted = sum(1 for a in activities if a.get("status") == "submitted")

    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})

    return {
        "employee_id": employee_id,
        "employee_name": f"{employee.get('first_name', '')} {employee.get('last_name', '')}" if employee else "",
        "department": employee.get("department", "") if employee else "",
        "total_activities": len(activities),
        "verified": verified,
        "pending": submitted,
        "category_breakdown": cat_counts,
        "year_breakdown": year_counts
    }


@router.get("/lnd/entity-summary")
async def get_entity_lnd_summary(
    entity_id: Optional[str] = None,
    year: Optional[int] = None,
    current_user: dict = Depends(get_current_user)
):
    """Entity-wide L&D summary for HR/Principal."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "principal", "hod"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    if year:
        query["date"] = {"$regex": f"^{year}"}

    activities = await db.lnd_activities.find(query, {"_id": 0}).to_list(10000)

    # Per-employee counts
    emp_counts = {}
    dept_counts = {}
    cat_counts = {}
    for a in activities:
        eid = a["employee_id"]
        emp_counts[eid] = emp_counts.get(eid, 0) + 1
        cat = a.get("category", "Other")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1

    # Enrich with employee data
    emp_ids = list(emp_counts.keys())
    employees = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(5000)
    emp_map = {e["employee_id"]: e for e in employees}

    employee_summary = []
    for eid, count in sorted(emp_counts.items(), key=lambda x: -x[1]):
        emp = emp_map.get(eid, {})
        dept = emp.get("department", "Unknown")
        dept_counts[dept] = dept_counts.get(dept, 0) + count
        employee_summary.append({
            "employee_id": eid,
            "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "department": dept,
            "total_activities": count
        })

    dept_summary = [{"department": k, "total_activities": v} for k, v in sorted(dept_counts.items(), key=lambda x: -x[1])]

    return {
        "total_activities": len(activities),
        "total_employees_with_activities": len(emp_counts),
        "verified": sum(1 for a in activities if a.get("status") == "verified"),
        "pending": sum(1 for a in activities if a.get("status") == "submitted"),
        "category_breakdown": cat_counts,
        "department_summary": dept_summary,
        "top_contributors": employee_summary[:10],
    }


@router.get("/lnd/categories")
async def get_lnd_categories(current_user: dict = Depends(get_current_user)):
    return LND_CATEGORIES


# ==================== AICTE API SCORE AUTO-CALCULATION ====================

AICTE_SCORING = {
    "Journal Paper Published": {"Scopus": 15, "SCI": 15, "UGC": 10, "Web of Science": 12, "IEEE": 12, "Other": 5, "default": 5},
    "Conference Paper Presented": {"default": 10},
    "Conference/Seminar Attended": {"default": 3},
    "Faculty Development Program (FDP)": {"default": 10},
    "Guest Lecture / Invited Talk": {"default": 5},
    "Session Chair / Keynote Speaker": {"default": 5},
    "Workshop Conducted": {"default": 10},
    "Workshop Attended": {"default": 5},
    "Book / Chapter Published": {"default": 15},
    "Patent Filed / Granted": {"Filed": 10, "Published": 12, "Granted": 15, "default": 10},
    "Online Certification / Course": {"default": 5},
    "Custom": {"default": 2}
}

def compute_aicte_api_score(activities):
    """Compute AICTE API Score from verified L&D activities."""
    cat1_research = 0
    cat2_teaching = 0
    cat3_service = 0

    for a in activities:
        if a.get("status") != "verified":
            continue
        cat = a.get("category", "")
        scoring = AICTE_SCORING.get(cat, {"default": 2})

        if cat in ("Journal Paper Published",):
            idx = a.get("indexing", "")
            pts = scoring.get(idx, scoring["default"])
            cat1_research += pts
        elif cat in ("Conference Paper Presented", "Book / Chapter Published"):
            cat1_research += scoring["default"]
        elif cat in ("Patent Filed / Granted",):
            ps = a.get("patent_status", "")
            pts = scoring.get(ps, scoring["default"])
            cat1_research += pts
        elif cat in ("Guest Lecture / Invited Talk", "Faculty Development Program (FDP)", "Workshop Conducted"):
            cat2_teaching += scoring["default"]
        elif cat in ("Session Chair / Keynote Speaker", "Online Certification / Course", "Conference/Seminar Attended", "Custom"):
            cat3_service += scoring["default"]
        elif cat in ("Workshop Attended",):
            cat2_teaching += scoring["default"]
        else:
            cat3_service += scoring.get("default", 2)

    total = cat1_research + cat2_teaching + cat3_service
    return {
        "total_api_score": total,
        "category_1_research": cat1_research,
        "category_2_teaching": cat2_teaching,
        "category_3_service": cat3_service,
        "breakdown": {
            "research_publications": cat1_research,
            "teaching_learning": cat2_teaching,
            "extension_service": cat3_service
        }
    }


@router.get("/lnd/api-score/{employee_id}")
async def get_aicte_api_score(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Auto-calculate AICTE API Score from verified L&D activities."""
    activities = await db.lnd_activities.find({"employee_id": employee_id}, {"_id": 0}).to_list(5000)
    score = compute_aicte_api_score(activities)

    # Also update the employee's api_score in the database
    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"api_score": score["total_api_score"]}}
    )

    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    score["employee_name"] = f"{employee.get('first_name', '')} {employee.get('last_name', '')}" if employee else ""
    score["total_activities"] = len(activities)
    score["verified_activities"] = sum(1 for a in activities if a.get("status") == "verified")
    return score



# ==================== UGC API SCORE AUTO-CALCULATION ====================

UGC_SCORING = {
    # Category III-A: Publications
    "Journal Paper Published": {
        "SCI": 25, "Scopus": 20, "Web of Science": 20, "IEEE": 20,
        "UGC": 15, "Other": 5, "default": 5
    },
    "Conference Paper Presented": {"default": 10},
    "Book / Chapter Published": {"default": 15},
    # Category III-D: Patents
    "Patent Filed / Granted": {"Filed": 10, "Published": 15, "Granted": 20, "default": 10},
    # Category II: Professional Development
    "Conference/Seminar Attended": {"default": 5},
    "Faculty Development Program (FDP)": {"default": 10},
    "Online Certification / Course": {"default": 5},
    "Session Chair / Keynote Speaker": {"default": 10},
    # Category I: Teaching-Learning
    "Guest Lecture / Invited Talk": {"default": 10},
    "Workshop Conducted": {"default": 15},
    "Workshop Attended": {"default": 5},
    "Custom": {"default": 2},
}

# UGC Category III sub-caps (as percentage of total Cat III)
UGC_CAT3_SUBCAPS = {
    "publications": 0.55,     # 55% cap
    "projects": 0.20,         # 20% cap
    "guidance": 0.10,         # 10% cap
    "training": 0.15,         # 15% cap
}


def compute_ugc_api_score(activities):
    """Compute UGC API Score from verified L&D activities.

    Category I  – Teaching, Learning & Evaluation (capped at 120/year)
    Category II – Professional Development & Co-curricular (capped at 50/year)
    Category III – Research & Academic Contributions (sub-capped)
      III-A Publications (55%), III-B Projects (20%),
      III-C Guidance (10%), III-D Training/Patents (15%)
    """
    cat1_teaching = 0
    cat2_professional = 0
    cat3a_publications = 0
    cat3b_projects = 0
    cat3c_guidance = 0
    cat3d_training = 0

    for a in activities:
        if a.get("status") != "verified":
            continue
        cat = a.get("category", "")
        scoring = UGC_SCORING.get(cat, {"default": 2})

        # Category I — Teaching-Learning
        if cat in ("Guest Lecture / Invited Talk", "Workshop Conducted", "Workshop Attended"):
            cat1_teaching += scoring["default"]

        # Category II — Professional Development
        elif cat in ("Conference/Seminar Attended", "Faculty Development Program (FDP)",
                      "Online Certification / Course", "Session Chair / Keynote Speaker"):
            cat2_professional += scoring["default"]

        # Category III-A — Publications
        elif cat == "Journal Paper Published":
            idx = a.get("indexing", "")
            pts = scoring.get(idx, scoring["default"])
            cat3a_publications += pts
        elif cat in ("Conference Paper Presented", "Book / Chapter Published"):
            cat3a_publications += scoring["default"]

        # Category III-D — Patents & Training
        elif cat == "Patent Filed / Granted":
            ps = a.get("patent_status", "")
            cat3d_training += scoring.get(ps, scoring["default"])

        # Default → Category II
        else:
            cat2_professional += scoring.get("default", 2)

    # Apply UGC caps
    cat1_teaching = min(cat1_teaching, 120)
    cat2_professional = min(cat2_professional, 50)

    # Category III total and sub-cap enforcement
    raw_cat3 = cat3a_publications + cat3b_projects + cat3c_guidance + cat3d_training
    if raw_cat3 > 0:
        pub_cap = raw_cat3 * UGC_CAT3_SUBCAPS["publications"]
        proj_cap = raw_cat3 * UGC_CAT3_SUBCAPS["projects"]
        guid_cap = raw_cat3 * UGC_CAT3_SUBCAPS["guidance"]
        train_cap = raw_cat3 * UGC_CAT3_SUBCAPS["training"]
        cat3a_publications = min(cat3a_publications, pub_cap)
        cat3b_projects = min(cat3b_projects, proj_cap)
        cat3c_guidance = min(cat3c_guidance, guid_cap)
        cat3d_training = min(cat3d_training, train_cap)

    cat3_total = round(cat3a_publications + cat3b_projects + cat3c_guidance + cat3d_training, 1)
    total = round(cat1_teaching + cat2_professional + cat3_total, 1)

    return {
        "total_ugc_score": total,
        "category_1_teaching": cat1_teaching,
        "category_2_professional": cat2_professional,
        "category_3_research": cat3_total,
        "category_3_breakdown": {
            "publications": round(cat3a_publications, 1),
            "projects": round(cat3b_projects, 1),
            "guidance": round(cat3c_guidance, 1),
            "training_patents": round(cat3d_training, 1),
        },
        "caps_applied": {
            "cat1_cap": 120,
            "cat2_cap": 50,
            "cat3_subcaps": UGC_CAT3_SUBCAPS,
        },
    }


@router.get("/lnd/ugc-score/{employee_id}")
async def get_ugc_api_score(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Auto-calculate UGC API Score from verified L&D activities."""
    activities = await db.lnd_activities.find({"employee_id": employee_id}, {"_id": 0}).to_list(5000)
    score = compute_ugc_api_score(activities)

    await db.employees.update_one(
        {"employee_id": employee_id},
        {"$set": {"ugc_api_score": score["total_ugc_score"]}}
    )

    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    score["employee_name"] = f"{employee.get('first_name', '')} {employee.get('last_name', '')}" if employee else ""
    score["total_activities"] = len(activities)
    score["verified_activities"] = sum(1 for a in activities if a.get("status") == "verified")
    return score
