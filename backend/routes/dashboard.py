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

IST = timezone(timedelta(hours=5, minutes=30))

def now_ist():
    return datetime.now(IST)

# ==================== DASHBOARD ENDPOINTS ====================

@router.get("/dashboard/stats")
async def get_dashboard_stats(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    user_role = current_user.get("role")
    query = {}
    
    # Role-based filtering for dashboard stats
    if user_role == "hod":
        # HOD sees only their department stats
        user_dept = current_user.get("department")
        if user_dept:
            query["department"] = user_dept
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role in ["principal", "dean"]:
        # Principal sees entity-wide stats
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif user_role not in ["super_admin", "admin", "hr"]:
        # Other roles see entity-filtered stats
        if current_user.get("entity_id"):
            query["entity_id"] = current_user["entity_id"]
    elif entity_id:
        query["entity_id"] = entity_id
    
    total_employees = await db.employees.count_documents({**query, "is_active": True})
    
    today = now_ist().strftime("%Y-%m-%d")
    
    # For attendance, we need to match employee IDs from filtered employees
    if query:
        filtered_emps = await db.employees.find({**query, "is_active": True}, {"employee_id": 1, "_id": 0}).to_list(1000)
        emp_ids = [e["employee_id"] for e in filtered_emps]
        att_query = {"employee_id": {"$in": emp_ids}, "date": today}
    else:
        att_query = {"date": today}
    
    present_today = await db.attendance.count_documents({**att_query, "status": "present"})
    absent_today = await db.attendance.count_documents({**att_query, "status": "absent"})
    on_leave_today = await db.attendance.count_documents({**att_query, "status": "on_leave"})
    
    # Leave query - also filtered by department for HOD
    leave_query = {}
    if user_role == "hod" and current_user.get("department"):
        # Get department employees for leave filtering
        dept_emps = await db.employees.find(
            {"department": current_user["department"], "entity_id": current_user.get("entity_id")},
            {"employee_id": 1, "_id": 0}
        ).to_list(1000)
        leave_emp_ids = [e["employee_id"] for e in dept_emps]
        leave_query = {"employee_id": {"$in": leave_emp_ids}}
    elif current_user.get("entity_id") and user_role not in ["super_admin"]:
        leave_query = {"entity_id": current_user["entity_id"]}
    
    pending_leaves = await db.leave_requests.count_documents({**leave_query, "status": {"$in": ["pending", "pending_l2", "pending_l3"]}})
    
    # Pending users only for HR/Admin
    pending_users = 0
    if user_role in ["hr", "admin", "super_admin"]:
        user_query = {"approval_status": "pending"}
        if current_user.get("entity_id") and user_role != "super_admin":
            user_query["entity_id"] = current_user["entity_id"]
        pending_users = await db.users.count_documents(user_query)
    
    pipeline = [
        {"$match": {**query, "is_active": True}},
        {"$group": {"_id": "$department", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
        {"$limit": 10}
    ]
    dept_stats = await db.employees.aggregate(pipeline).to_list(10)
    
    category_pipeline = [
        {"$match": {**query, "is_active": True}},
        {"$group": {"_id": "$category", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}
    ]
    category_stats = await db.employees.aggregate(category_pipeline).to_list(20)
    
    # Entity stats only for super_admin
    entity_stats = []
    if user_role == "super_admin":
        entity_pipeline = [
            {"$match": {"is_active": True}},
            {"$group": {"_id": "$entity_id", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}}
        ]
        entity_stats = await db.employees.aggregate(entity_pipeline).to_list(10)
    
    return {
        "total_employees": total_employees,
        "present_today": present_today,
        "absent_today": absent_today,
        "on_leave_today": on_leave_today,
        "pending_leaves": pending_leaves,
        "pending_users": pending_users,
        "department_stats": [{"_id": d["_id"] or "Unassigned", "count": d["count"]} for d in dept_stats],
        "category_stats": [{"_id": c["_id"] or "Unassigned", "count": c["count"]} for c in category_stats],
        "entity_stats": [{"_id": e["_id"] or "Unassigned", "count": e["count"]} for e in entity_stats],
        "attendance_rate": round((present_today / total_employees * 100) if total_employees > 0 else 0, 2),
        "user_role": user_role,
        "user_department": current_user.get("department")
    }

@router.get("/dashboard/attendance-trend")
async def get_attendance_trend(days: int = 30, entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    end_date = now_ist()
    start_date = end_date - timedelta(days=days)
    
    query = {
        "date": {
            "$gte": start_date.strftime("%Y-%m-%d"),
            "$lte": end_date.strftime("%Y-%m-%d")
        }
    }
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    pipeline = [
        {"$match": query},
        {"$group": {
            "_id": "$date",
            "present": {"$sum": {"$cond": [{"$eq": ["$status", "present"]}, 1, 0]}},
            "absent": {"$sum": {"$cond": [{"$eq": ["$status", "absent"]}, 1, 0]}},
            "on_leave": {"$sum": {"$cond": [{"$eq": ["$status", "on_leave"]}, 1, 0]}}
        }},
        {"$sort": {"_id": 1}}
    ]
    
    trend = await db.attendance.aggregate(pipeline).to_list(days)
    return [{"date": t["_id"], "present": t["present"], "absent": t["absent"], "on_leave": t["on_leave"]} for t in trend]

@router.get("/dashboard/compliance-status")
async def get_compliance_status(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {"is_active": True}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    
    employees = await db.employees.find(query, {"_id": 0}).to_list(1000)
    
    total = len(employees)
    ugc_approved = sum(1 for e in employees if e.get("ugc_approval_status") == "approved")
    aicte_approved = sum(1 for e in employees if e.get("aicte_approval_status") == "approved")
    qualified = sum(1 for e in employees if e.get("highest_qualification") in ["PhD", "M.Tech", "M.Phil"])
    
    return {
        "total_staff": total,
        "ugc_approved": ugc_approved,
        "aicte_approved": aicte_approved,
        "qualified_staff": qualified,
        "ugc_compliance_rate": round((ugc_approved / total * 100) if total > 0 else 0, 2),
        "aicte_compliance_rate": round((aicte_approved / total * 100) if total > 0 else 0, 2),
        "qualification_rate": round((qualified / total * 100) if total > 0 else 0, 2)
    }



@router.get("/dashboard/login-status")
async def get_login_status(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get employee login/password change status for admin dashboards"""
    user_role = current_user.get("role")
    if user_role not in ("super_admin", "admin", "hr", "principal"):
        raise HTTPException(status_code=403, detail="Access denied")

    # Build employee query based on role
    emp_query = {"is_active": True}
    if user_role == "principal":
        if current_user.get("entity_id"):
            emp_query["entity_id"] = current_user["entity_id"]
    elif user_role == "hr":
        if current_user.get("entity_id"):
            emp_query["entity_id"] = current_user["entity_id"]
    elif entity_id:
        emp_query["entity_id"] = entity_id

    employees = await db.employees.find(emp_query, {"_id": 0, "employee_id": 1, "email": 1, "first_name": 1, "last_name": 1, "department": 1, "entity_id": 1}).to_list(5000)
    emails = [e.get("email", "").strip() for e in employees if e.get("email")]

    # Get users matched to these employees
    users = await db.users.find(
        {"email": {"$in": emails}, "role": "employee"},
        {"_id": 0, "email": 1, "must_change_password": 1, "password_changed_at": 1, "name": 1, "created_at": 1}
    ).to_list(5000)
    user_map = {u["email"]: u for u in users}

    total = len(employees)
    has_account = 0
    changed_password = 0
    pending_change = 0
    no_account = 0
    pending_list = []

    for emp in employees:
        email = emp.get("email", "").strip()
        u = user_map.get(email)
        if not u:
            no_account += 1
            continue
        has_account += 1
        if u.get("must_change_password", False) or u.get("must_change_password") is None:
            pending_change += 1
            pending_list.append({
                "employee_id": emp["employee_id"],
                "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
                "email": email,
                "department": emp.get("department", ""),
                "entity_id": emp.get("entity_id", ""),
            })
        else:
            changed_password += 1

    return {
        "total_employees": total,
        "has_account": has_account,
        "no_account": no_account,
        "changed_password": changed_password,
        "pending_password_change": pending_change,
        "password_change_rate": round((changed_password / has_account * 100) if has_account > 0 else 0, 1),
        "pending_list": pending_list[:50]
    }
