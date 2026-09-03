from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from config import (ALL_PERMISSIONS, DOCUMENT_CATEGORIES, EMPLOYEE_CATEGORIES, ENTITY_TYPES,
                    LEAVE_APPROVAL_HIERARCHY, LEAVE_TYPES)

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== EVENTS / HIGHLIGHTS ====================

@router.post("/events")
async def create_event(
    title: str, description: str, event_date: str, event_type: str = "general",
    entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)
):
    """Create event - HR, Principal, Super Admin"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    event = {
        "event_id": f"evt_{uuid.uuid4().hex[:10]}",
        "title": title, "description": description,
        "event_date": event_date, "event_type": event_type,
        "entity_id": entity_id or current_user.get("entity_id"),
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.events.insert_one(event)
    event.pop("_id", None)
    return event

@router.get("/events")
async def get_events(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get events - filtered by entity"""
    query = {"is_active": True}
    if entity_id:
        query["$or"] = [{"entity_id": entity_id}, {"entity_id": None}, {"entity_id": ""}]
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        eid = current_user["entity_id"]
        query["$or"] = [{"entity_id": eid}, {"entity_id": None}, {"entity_id": ""}]
    events = await db.events.find(query, {"_id": 0}).sort("event_date", -1).to_list(50)
    return events

@router.get("/events/today")
async def get_today_events(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get today's and upcoming events for dashboard"""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    upcoming = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")
    query = {"is_active": True, "event_date": {"$gte": today, "$lte": upcoming}}
    if entity_id:
        query["$or"] = [{"entity_id": entity_id}, {"entity_id": None}, {"entity_id": ""}]
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        eid = current_user["entity_id"]
        query["$or"] = [{"entity_id": eid}, {"entity_id": None}, {"entity_id": ""}]
    events = await db.events.find(query, {"_id": 0}).sort("event_date", 1).to_list(20)
    return {"events": events, "today": today}

@router.delete("/events/{event_id}")
async def delete_event(event_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ["hr", "admin", "super_admin", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")
    await db.events.update_one({"event_id": event_id}, {"$set": {"is_active": False}})
    return {"message": "Event deleted"}


# ==================== BIRTHDAY NOTIFICATIONS ====================

@router.get("/birthdays/today")
async def get_today_birthdays(current_user: dict = Depends(get_current_user)):
    """Get employees with birthdays today for the user's entity"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    
    # Get today's date
    today = datetime.now(timezone.utc)
    today_month = today.month
    today_day = today.day
    
    # Build query based on role
    query = {"is_active": {"$ne": False}}
    
    # Filter by entity for non-super-admin users
    if user_role != "super_admin" and user_entity:
        query["entity_id"] = user_entity
    
    # Get all employees and filter by birthday
    employees = await db.employees.find(query, {"_id": 0}).to_list(1000)
    
    birthday_employees = []
    for emp in employees:
        dob = emp.get("date_of_birth")
        if dob:
            try:
                # Parse date - handle both string and date formats
                if isinstance(dob, str):
                    dob_date = datetime.fromisoformat(dob.replace('Z', '+00:00'))
                else:
                    dob_date = dob
                
                # Check if month and day match today
                if dob_date.month == today_month and dob_date.day == today_day:
                    # Calculate age
                    age = today.year - dob_date.year
                    
                    birthday_employees.append({
                        "employee_id": emp.get("employee_id"),
                        "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
                        "department": emp.get("department"),
                        "designation": emp.get("designation"),
                        "entity_id": emp.get("entity_id"),
                        "profile_image": emp.get("profile_image"),
                        "age": age,
                        "email": emp.get("email")
                    })
            except Exception:
                continue
    
    return {
        "date": today.strftime("%Y-%m-%d"),
        "count": len(birthday_employees),
        "birthdays": birthday_employees
    }

@router.get("/birthdays/upcoming")
async def get_upcoming_birthdays(days: int = 7, current_user: dict = Depends(get_current_user)):
    """Get employees with upcoming birthdays in the next N days"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    
    today = datetime.now(timezone.utc)
    
    # Build query
    query = {"is_active": {"$ne": False}}
    if user_role != "super_admin" and user_entity:
        query["entity_id"] = user_entity
    
    employees = await db.employees.find(query, {"_id": 0}).to_list(1000)
    
    upcoming_birthdays = []
    for emp in employees:
        dob = emp.get("date_of_birth")
        if dob:
            try:
                if isinstance(dob, str):
                    dob_date = datetime.fromisoformat(dob.replace('Z', '+00:00'))
                else:
                    dob_date = dob
                
                # Create this year's birthday date
                this_year_bday = dob_date.replace(year=today.year)
                if this_year_bday < today:
                    this_year_bday = this_year_bday.replace(year=today.year + 1)
                
                # Check if within range
                days_until = (this_year_bday - today).days
                if 0 <= days_until <= days:
                    age = this_year_bday.year - dob_date.year
                    upcoming_birthdays.append({
                        "employee_id": emp.get("employee_id"),
                        "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
                        "department": emp.get("department"),
                        "designation": emp.get("designation"),
                        "birthday_date": this_year_bday.strftime("%Y-%m-%d"),
                        "days_until": days_until,
                        "age": age
                    })
            except Exception:
                continue
    
    # Sort by days until birthday
    upcoming_birthdays.sort(key=lambda x: x["days_until"])
    
    return {
        "upcoming_count": len(upcoming_birthdays),
        "birthdays": upcoming_birthdays
    }


# ==================== UTILITY ENDPOINTS ====================

@router.get("/constants")
async def get_constants():
    return {
        "entity_types": ENTITY_TYPES,
        "employee_categories": EMPLOYEE_CATEGORIES,
        "leave_types": LEAVE_TYPES,
        "all_permissions": ALL_PERMISSIONS,
        "approval_hierarchy": LEAVE_APPROVAL_HIERARCHY,
        "document_categories": DOCUMENT_CATEGORIES
    }

@router.get("/")
async def root():
    return {"message": "HRMS API is running", "version": "2.0.0"}

@router.get("/health")
async def health_check():
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}

