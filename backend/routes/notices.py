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

# ==================== NOTICE/ANNOUNCEMENT ENDPOINTS ====================

@router.post("/notices")
async def create_notice(notice_data: NoticeCreate, current_user: dict = Depends(get_current_user)):
    """Create a new notice - role-based access control"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    
    # Check if user can create notices
    allowed_roles = ["super_admin", "admin", "hr", "principal", "dean", "hod"]
    if user_role not in allowed_roles:
        raise HTTPException(status_code=403, detail="You don't have permission to create notices")
    
    # Validate target based on role hierarchy
    if user_role == "hod":
        # HOD can only send to employees in their department
        if notice_data.target_type not in ["employees", "departments"]:
            raise HTTPException(status_code=403, detail="HOD can only send notices to department employees")
        notice_data.target_departments = [user_department] if user_department else []
        notice_data.target_entities = [user_entity] if user_entity else []
    elif user_role in ["principal", "dean"]:
        # Principal can only send to their entity
        if notice_data.target_type not in ["employees", "departments", "roles"]:
            raise HTTPException(status_code=403, detail="Principal can only send notices within their institute")
        notice_data.target_entities = [user_entity] if user_entity else []
    elif user_role == "hr":
        # HR can send to their entity
        if notice_data.target_type == "entities" and user_entity not in notice_data.target_entities:
            notice_data.target_entities = [user_entity] if user_entity else []
    
    # Get sender name
    sender_name = current_user.get("name") or current_user.get("email")
    
    # Create notice
    notice = Notice(
        title=notice_data.title,
        content=notice_data.content,
        priority=notice_data.priority,
        sender_id=current_user.get("user_id"),
        sender_name=sender_name,
        sender_role=user_role,
        sender_entity_id=user_entity,
        sender_department=user_department,
        target_type=notice_data.target_type,
        target_entities=notice_data.target_entities,
        target_departments=notice_data.target_departments,
        target_roles=notice_data.target_roles,
        target_employees=notice_data.target_employees,
        has_attachment=bool(notice_data.attachment_data),
        attachment_name=notice_data.attachment_name,
        attachment_data=notice_data.attachment_data,
        attachment_type=notice_data.attachment_type,
        attachment_size=len(notice_data.attachment_data) if notice_data.attachment_data else 0,
        expires_at=notice_data.expires_at
    )
    
    notice_dict = notice.model_dump()
    await db.notices.insert_one(notice_dict)

    # Fan out to the private notification bell of each targeted employee/user
    try:
        from routes.notifications import push_notifications_bulk
        emp_q = {"is_active": {"$ne": False}}
        target_user_ids = []
        tt = notice_data.target_type
        if tt == "employees" and notice_data.target_employees:
            emp_q["employee_id"] = {"$in": notice_data.target_employees}
        elif tt == "departments" and notice_data.target_departments:
            emp_q["department"] = {"$in": notice_data.target_departments}
            if notice_data.target_entities:
                emp_q["entity_id"] = {"$in": notice_data.target_entities}
        elif tt == "entities" and notice_data.target_entities:
            emp_q["entity_id"] = {"$in": notice_data.target_entities}
        elif tt == "roles" and notice_data.target_roles:
            _users = await db.users.find({"role": {"$in": notice_data.target_roles}, "is_active": {"$ne": False}},
                                         {"_id": 0, "user_id": 1}).to_list(2000)
            target_user_ids = [u["user_id"] for u in _users]
            emp_q = None
        elif tt == "all":
            if user_role != "super_admin" and user_entity:
                emp_q["entity_id"] = user_entity
        else:
            emp_q = None
        preview = (notice_data.content or "")[:160]
        docs = []
        if emp_q is not None:
            _emps = await db.employees.find(emp_q, {"_id": 0, "employee_id": 1}).to_list(3000)
            docs = [{"employee_id": em["employee_id"], "title": f"📢 {notice_data.title}",
                     "message": preview, "type": "notice", "sender_name": sender_name} for em in _emps]
        docs += [{"user_id": uid, "title": f"📢 {notice_data.title}", "message": preview,
                  "type": "notice", "sender_name": sender_name} for uid in target_user_ids]
        await push_notifications_bulk(docs)
    except Exception:
        pass
    
    # Return without attachment data
    notice_dict.pop("attachment_data", None)
    notice_dict.pop("_id", None)
    return {"message": "Notice created successfully", "notice": notice_dict}

@router.get("/notices")
async def get_notices(current_user: dict = Depends(get_current_user)):
    """Get notices visible to current user based on targeting"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    user_id = current_user.get("user_id")
    
    # Find employee_id for the user
    employee = await db.employees.find_one({"email": current_user.get("email")}, {"_id": 0})
    employee_id = employee.get("employee_id") if employee else None
    
    # Build query for notices visible to this user
    query = {"is_active": True}
    
    # Super admin sees all notices
    if user_role == "super_admin":
        pass  # No additional filter
    else:
        # Build OR conditions for targeting
        or_conditions = [
            {"target_type": "all"},  # Notices sent to all
        ]
        
        # Check entity targeting
        if user_entity:
            or_conditions.append({"target_entities": user_entity})
        
        # Check department targeting
        if user_department:
            or_conditions.append({"target_departments": user_department})
        
        # Check role targeting
        if user_role:
            or_conditions.append({"target_roles": user_role})
        
        # Check direct employee targeting
        if employee_id:
            or_conditions.append({"target_employees": employee_id})
        
        # Also include notices sent by this user
        or_conditions.append({"sender_id": user_id})
        
        query["$or"] = or_conditions
    
    notices = await db.notices.find(query, {"_id": 0, "attachment_data": 0}).sort("created_at", -1).to_list(100)
    
    # Add read status
    for notice in notices:
        notice["is_read"] = user_id in notice.get("read_by", [])
    
    return notices

@router.get("/notices/sent")
async def get_sent_notices(current_user: dict = Depends(get_current_user)):
    """Get notices sent by current user"""
    user_id = current_user.get("user_id")
    notices = await db.notices.find(
        {"sender_id": user_id, "is_active": True}, 
        {"_id": 0, "attachment_data": 0}
    ).sort("created_at", -1).to_list(100)
    return notices

@router.get("/notices/{notice_id}")
async def get_notice(notice_id: str, current_user: dict = Depends(get_current_user)):
    """Get a specific notice with attachment"""
    notice = await db.notices.find_one({"notice_id": notice_id}, {"_id": 0})
    if not notice:
        raise HTTPException(status_code=404, detail="Notice not found")
    
    # Mark as read
    user_id = current_user.get("user_id")
    if user_id not in notice.get("read_by", []):
        await db.notices.update_one(
            {"notice_id": notice_id},
            {"$addToSet": {"read_by": user_id}}
        )
    
    return notice

@router.put("/notices/{notice_id}/read")
async def mark_notice_read(notice_id: str, current_user: dict = Depends(get_current_user)):
    """Mark a notice as read"""
    user_id = current_user.get("user_id")
    result = await db.notices.update_one(
        {"notice_id": notice_id},
        {"$addToSet": {"read_by": user_id}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Notice not found")
    return {"message": "Notice marked as read"}

@router.delete("/notices/{notice_id}")
async def delete_notice(notice_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a notice - only sender or admin can delete"""
    notice = await db.notices.find_one({"notice_id": notice_id}, {"_id": 0})
    if not notice:
        raise HTTPException(status_code=404, detail="Notice not found")
    
    user_id = current_user.get("user_id")
    user_role = current_user.get("role")
    
    # Check permission
    if notice["sender_id"] != user_id and user_role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only the sender or admin can delete this notice")
    
    await db.notices.update_one(
        {"notice_id": notice_id},
        {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    return {"message": "Notice deleted successfully"}

@router.get("/notices/unread-count")
async def get_unread_notice_count(current_user: dict = Depends(get_current_user)):
    """Get count of unread notices for current user"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    user_id = current_user.get("user_id")
    
    employee = await db.employees.find_one({"email": current_user.get("email")}, {"_id": 0})
    employee_id = employee.get("employee_id") if employee else None
    
    query = {"is_active": True, "read_by": {"$ne": user_id}}
    
    if user_role != "super_admin":
        or_conditions = [{"target_type": "all"}]
        if user_entity:
            or_conditions.append({"target_entities": user_entity})
        if user_department:
            or_conditions.append({"target_departments": user_department})
        if user_role:
            or_conditions.append({"target_roles": user_role})
        if employee_id:
            or_conditions.append({"target_employees": employee_id})
        query["$or"] = or_conditions
    
    count = await db.notices.count_documents(query)
    return {"unread_count": count}


