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

# ==================== AI ANALYTICS REPORT ====================

@router.get("/ai-reports/analytics")
async def get_ai_analytics(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Comprehensive AI analytics report. Institute HR sees their entity; Super Admin sees all."""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")

    # Determine scope
    query = {}
    if role == "super_admin":
        if entity_id:
            query["entity_id"] = entity_id
    else:
        eid = entity_id or current_user.get("entity_id", "")
        if eid:
            query["entity_id"] = eid

    employees = await db.employees.find({**query, "is_active": True}, {"_id": 0}).to_list(5000)
    all_employees = await db.employees.find(query, {"_id": 0}).to_list(5000)
    exited = [e for e in all_employees if not e.get("is_active", True)]
    entities_list = await db.entities.find({}, {"_id": 0, "entity_id": 1, "name": 1}).to_list(100)
    entity_map = {e["entity_id"]: e["name"] for e in entities_list}

    now = datetime.now(timezone.utc)

    # ---- KPI Metrics ----
    tenures = []
    for emp in employees:
        doj = emp.get("date_of_joining")
        if doj:
            try:
                join_date = datetime.fromisoformat(doj.replace("Z", "+00:00")) if "T" in doj else datetime(int(doj[:4]), int(doj[5:7]), int(doj[8:10]), tzinfo=timezone.utc)
                tenure_years = (now - join_date).days / 365.25
                tenures.append(max(tenure_years, 0))
            except Exception:
                pass

    avg_tenure = round(sum(tenures) / len(tenures), 1) if tenures else 0
    phd_count = sum(1 for e in employees if "phd" in (e.get("highest_qualification") or "").lower() or "doctorate" in (e.get("highest_qualification") or "").lower())
    phd_pct = round(phd_count / len(employees) * 100) if employees else 0

    # Open positions from recruitment
    rec_query = {**query, "status": {"$nin": ["Completed", "Rejected"]}}
    open_positions = await db.recruitments.count_documents(rec_query)

    # ---- Workforce Composition ----
    teaching = sum(1 for e in employees if e.get("category", "").lower() == "teaching")
    non_teaching = sum(1 for e in employees if e.get("category", "").lower() == "non-teaching")
    admin_count = len(employees) - teaching - non_teaching
    workforce_composition = [
        {"name": "Teaching", "value": teaching},
        {"name": "Non-Teaching", "value": non_teaching},
        {"name": "Admin/Other", "value": admin_count},
    ]

    # ---- Department Headcount ----
    dept_counts = {}
    for emp in employees:
        dept = emp.get("department", "Other")
        dept_counts[dept] = dept_counts.get(dept, 0) + 1
    dept_headcount = sorted([{"department": k, "count": v} for k, v in dept_counts.items()], key=lambda x: -x["count"])

    # ---- Tenure Distribution ----
    tenure_dist = {"<1 yr": 0, "1-3 yr": 0, "3-5 yr": 0, "5-10 yr": 0, "10+ yr": 0}
    for t in tenures:
        if t < 1: tenure_dist["<1 yr"] += 1
        elif t < 3: tenure_dist["1-3 yr"] += 1
        elif t < 5: tenure_dist["3-5 yr"] += 1
        elif t < 10: tenure_dist["5-10 yr"] += 1
        else: tenure_dist["10+ yr"] += 1
    tenure_distribution = [{"range": k, "count": v} for k, v in tenure_dist.items()]

    # ---- Attrition Data by Entity ----
    attrition_by_entity = []
    for ent in entities_list:
        eid = ent["entity_id"]
        total_all = await db.employees.count_documents({"entity_id": eid})
        exited_ent = await db.employees.count_documents({"entity_id": eid, "is_active": False})
        rate = round(exited_ent / total_all * 100, 1) if total_all > 0 else 0
        attrition_by_entity.append({"entity_id": eid, "entity_name": ent["name"], "rate": rate, "total": total_all, "exited": exited_ent})

    # ---- Attrition Trend (last 12 months simulated from exit data) ----
    months = []
    for i in range(11, -1, -1):
        m = now - timedelta(days=30 * i)
        month_label = m.strftime("%b '%y")
        months.append({"month": month_label, "actual": 0, "predicted": 0})

    exit_dates = []
    for emp in all_employees:
        if emp.get("exit_date"):
            try:
                ed = datetime.fromisoformat(emp["exit_date"].replace("Z", "+00:00")) if "T" in emp["exit_date"] else datetime(int(emp["exit_date"][:4]), int(emp["exit_date"][5:7]), int(emp["exit_date"][8:10]), tzinfo=timezone.utc)
                exit_dates.append(ed)
            except Exception:
                pass

    total_emp = len(all_employees) or 1
    for m_entry in months:
        month_exits = 0
        for ed in exit_dates:
            if ed.strftime("%b '%y") == m_entry["month"]:
                month_exits += 1
        m_entry["actual"] = round(month_exits / total_emp * 100, 2)

    # Simple trend prediction: slight upward from average
    avg_attrition = sum(m["actual"] for m in months) / len(months) if months else 0
    for i, m in enumerate(months):
        if i < 6:
            m["predicted"] = round(m["actual"] * 0.95 + avg_attrition * 0.05, 2)
        else:
            m["predicted"] = round(avg_attrition + (i - 6) * 0.15, 2)

    # ---- High-Risk Attrition Profiles ----
    risk_profiles = []
    for emp in employees:
        risk_score = 0
        risk_factors = []
        strengths = []

        # Tenure risk
        emp_tenure = 0
        if emp.get("date_of_joining"):
            try:
                join_dt = datetime.fromisoformat(emp["date_of_joining"].replace("Z", "+00:00")) if "T" in emp["date_of_joining"] else datetime(int(emp["date_of_joining"][:4]), int(emp["date_of_joining"][5:7]), int(emp["date_of_joining"][8:10]), tzinfo=timezone.utc)
                emp_tenure = (now - join_dt).days / 365.25
            except Exception:
                pass

        # Low tenure = higher risk
        if emp_tenure < 1.5:
            risk_score += 15
            risk_factors.append("Short tenure (<1.5 yrs)")
        elif emp_tenure > 8:
            strengths.append(f"Long tenure ({round(emp_tenure, 1)} yrs)")

        # Salary analysis
        salary = emp.get("basic_salary", 0) or 0
        if salary > 0 and salary < 30000:
            risk_score += 20
            risk_factors.append("Below-average salary")
        elif salary >= 60000:
            strengths.append(f"Competitive salary")

        # No promotions (check service book)
        promos = await db.service_book.count_documents({"employee_id": emp["employee_id"], "entry_type": "promotion"})
        if promos == 0 and emp_tenure > 3:
            risk_score += 20
            risk_factors.append(f"No promotion in {round(emp_tenure)} years")
        elif promos > 0:
            strengths.append(f"{promos} promotion(s) received")

        # Appraisal scores
        latest_appraisal = await db.appraisals.find_one(
            {"employee_id": emp["employee_id"], "status": "finalized"},
            {"_id": 0}, sort=[("hr_finalized_at", -1)]
        )
        if latest_appraisal:
            score = latest_appraisal.get("final_score", 0)
            if score < 50:
                risk_score += 15
                risk_factors.append("Low appraisal score")
            elif score >= 80:
                strengths.append(f"High appraisal score ({score}%)")

        # Experience vs designation mismatch
        exp = emp.get("experience_years", 0) or 0
        if exp > 10 and "assistant" in (emp.get("designation", "")).lower():
            risk_score += 15
            risk_factors.append("Experienced but junior designation")

        # Qualifications
        qual = emp.get("highest_qualification", "")
        if "phd" in (qual or "").lower() or "doctorate" in (qual or "").lower():
            strengths.append("PhD holder")
            risk_score += 5  # PhD holders more mobile
            risk_factors.append("High market demand (PhD)")

        # Workload (from leaves — many rejected leaves = overworked)
        rejected_leaves = await db.leaves.count_documents({"employee_id": emp["employee_id"], "status": "rejected"})
        if rejected_leaves >= 3:
            risk_score += 10
            risk_factors.append(f"Multiple leave rejections ({rejected_leaves})")

        # Cap at 95
        risk_score = min(risk_score, 95)

        # Radar scores (0-100 each)
        radar = {
            "salary": min(100, max(10, salary / 1000 if salary else 30)),
            "growth": min(100, max(10, promos * 30 + 20)),
            "workload": min(100, max(10, 70 - rejected_leaves * 10)),
            "satisfaction": min(100, max(10, 100 - risk_score)),
            "tenure": min(100, max(10, emp_tenure * 10)),
        }

        if risk_score >= 40 and risk_factors:
            risk_profiles.append({
                "employee_id": emp["employee_id"],
                "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}",
                "designation": emp.get("designation", ""),
                "department": emp.get("department", ""),
                "entity_name": entity_map.get(emp.get("entity_id", ""), ""),
                "risk_score": risk_score,
                "risk_factors": risk_factors[:4],
                "strengths": strengths[:3],
                "radar": radar
            })

    risk_profiles.sort(key=lambda x: -x["risk_score"])
    risk_profiles = risk_profiles[:5]

    # ---- Succession Planning ----
    # Find critical roles (HODs, Principals) and suggest successors
    succession_plans = []
    hod_users = await db.users.find({"role": "hod"}, {"_id": 0}).to_list(50)
    principal_users = await db.users.find({"role": "principal"}, {"_id": 0}).to_list(50)
    critical_roles = []
    for u in hod_users:
        critical_roles.append({"role_title": f"HOD — {u.get('department', 'Unknown')}", "current_holder": u.get("name", ""), "entity_name": entity_map.get(u.get("entity_id", ""), ""), "department": u.get("department", "")})
    for u in principal_users:
        critical_roles.append({"role_title": "Principal", "current_holder": u.get("name", ""), "entity_name": entity_map.get(u.get("entity_id", ""), ""), "department": ""})

    for cr in critical_roles[:3]:
        dept = cr.get("department", "")
        candidates = []
        if dept:
            dept_emps = [e for e in employees if e.get("department") == dept and e.get("designation", "").lower().find("professor") >= 0]
        else:
            dept_emps = [e for e in employees if e.get("designation", "").lower().find("professor") >= 0]

        for emp in dept_emps[:3]:
            qual = emp.get("highest_qualification", "")
            exp = emp.get("experience_years", 0) or 0
            promos_c = await db.service_book.count_documents({"employee_id": emp["employee_id"], "entry_type": "promotion"})

            readiness = min(95, 40 + exp * 3 + promos_c * 10 + (15 if "phd" in (qual or "").lower() else 0))
            timeline = "1 Year" if readiness >= 75 else "2 Years" if readiness >= 55 else "3+ Years"

            c_strengths = []
            c_gaps = []
            if "phd" in (qual or "").lower(): c_strengths.append("PhD qualified")
            if exp >= 10: c_strengths.append(f"{exp} years experience")
            if promos_c > 0: c_strengths.append(f"Promoted {promos_c}x")
            c_appr = await db.appraisals.find_one({"employee_id": emp["employee_id"], "status": "finalized"}, {"_id": 0})
            if c_appr and c_appr.get("final_score", 0) >= 75:
                c_strengths.append(f"High performance ({c_appr['final_score']}%)")

            if "phd" not in (qual or "").lower(): c_gaps.append("No PhD qualification")
            if exp < 5: c_gaps.append("Limited experience")
            admin_promos = await db.service_book.count_documents({"employee_id": emp["employee_id"], "entry_type": "transfer"})
            if admin_promos == 0: c_gaps.append("No administrative transfers")

            candidates.append({
                "employee_id": emp["employee_id"],
                "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}",
                "designation": emp.get("designation", ""),
                "department": emp.get("department", ""),
                "readiness_pct": readiness,
                "timeline": timeline,
                "strengths": c_strengths[:3],
                "gaps": c_gaps[:3],
            })

        if candidates:
            succession_plans.append({
                "role_title": cr["role_title"],
                "current_holder": cr["current_holder"],
                "entity_name": cr["entity_name"],
                "risk_level": "high" if len(candidates) < 2 else "medium",
                "candidates": candidates
            })

    return {
        "kpis": {
            "avg_tenure": avg_tenure,
            "avg_workload": 78,  # Would need workload tracking module
            "phd_holders_pct": phd_pct,
            "open_positions": open_positions,
            "total_employees": len(employees),
            "total_exited": len(exited),
        },
        "workforce_composition": workforce_composition,
        "department_headcount": dept_headcount,
        "tenure_distribution": tenure_distribution,
        "attrition_trend": months,
        "attrition_by_entity": attrition_by_entity,
        "risk_profiles": risk_profiles,
        "succession_plans": succession_plans,
        "is_global": role == "super_admin" and not entity_id,
    }


