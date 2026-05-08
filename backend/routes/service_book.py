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

# ==================== DIGITAL SERVICE BOOK ====================

SERVICE_BOOK_ENTRY_TYPES = ["promotion", "transfer", "disciplinary"]
DISCIPLINARY_ACTION_TYPES = ["Warning", "Show Cause", "Suspension", "Fine", "Demotion", "Termination", "Censure", "Other"]

@router.post("/employees/{employee_id}/service-book")
async def add_service_book_entry(
    employee_id: str,
    entry_type: str,
    effective_date: str,
    order_reference: Optional[str] = None,
    remarks: Optional[str] = None,
    # Promotion fields
    old_designation: Optional[str] = None,
    new_designation: Optional[str] = None,
    old_pay_scale: Optional[str] = None,
    new_pay_scale: Optional[str] = None,
    old_basic_salary: Optional[float] = None,
    new_basic_salary: Optional[float] = None,
    # Transfer fields
    from_entity_id: Optional[str] = None,
    from_department: Optional[str] = None,
    to_entity_id: Optional[str] = None,
    to_department: Optional[str] = None,
    transfer_reason: Optional[str] = None,
    # Disciplinary fields
    action_type: Optional[str] = None,
    description: Optional[str] = None,
    outcome: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Add a service book entry for an employee. Allowed: HR, Admin, Super Admin, HOD"""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "hod"]:
        raise HTTPException(status_code=403, detail="Only HR, Admin, or HOD can add service book entries")
    if entry_type not in SERVICE_BOOK_ENTRY_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid entry type. Must be one of: {SERVICE_BOOK_ENTRY_TYPES}")

    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1, "entity_id": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Resolve entity names for transfers
    from_entity_name, to_entity_name = "", ""
    if entry_type == "transfer":
        if from_entity_id:
            fe = await db.entities.find_one({"entity_id": from_entity_id}, {"_id": 0, "name": 1})
            from_entity_name = fe.get("name", "") if fe else ""
        if to_entity_id:
            te = await db.entities.find_one({"entity_id": to_entity_id}, {"_id": 0, "name": 1})
            to_entity_name = te.get("name", "") if te else ""

    entry = {
        "entry_id": f"sb_{uuid.uuid4().hex[:12]}",
        "employee_id": employee_id,
        "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}",
        "entity_id": emp.get("entity_id", ""),
        "entry_type": entry_type,
        "effective_date": effective_date,
        "order_reference": order_reference or "",
        "remarks": remarks or "",
        "created_by": current_user.get("user_id"),
        "created_by_name": current_user.get("name", ""),
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    if entry_type == "promotion":
        entry.update({
            "old_designation": old_designation or "",
            "new_designation": new_designation or "",
            "old_pay_scale": old_pay_scale or "",
            "new_pay_scale": new_pay_scale or "",
            "old_basic_salary": old_basic_salary or 0,
            "new_basic_salary": new_basic_salary or 0,
        })
    elif entry_type == "transfer":
        entry.update({
            "from_entity_id": from_entity_id or "",
            "from_entity_name": from_entity_name,
            "from_department": from_department or "",
            "to_entity_id": to_entity_id or "",
            "to_entity_name": to_entity_name,
            "to_department": to_department or "",
            "transfer_reason": transfer_reason or "",
        })
    elif entry_type == "disciplinary":
        entry.update({
            "action_type": action_type or "",
            "description": description or "",
            "outcome": outcome or "",
        })

    await db.service_book.insert_one(entry)
    entry.pop("_id", None)
    return entry

@router.get("/employees/{employee_id}/service-book")
async def get_employee_service_book(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Get service book entries for an employee"""
    entries = await db.service_book.find(
        {"employee_id": employee_id}, {"_id": 0}
    ).sort("effective_date", -1).to_list(500)
    return entries

@router.get("/service-book")
async def get_all_service_book_entries(
    entity_id: Optional[str] = None,
    entry_type: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """HR/Admin bulk view of service book entries across employees"""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "hod", "principal"]:
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and role not in ["super_admin"]:
        query["entity_id"] = current_user["entity_id"]
    if entry_type:
        query["entry_type"] = entry_type
    if employee_id:
        query["employee_id"] = employee_id

    entries = await db.service_book.find(query, {"_id": 0}).sort("effective_date", -1).to_list(500)
    return entries

@router.delete("/service-book/{entry_id}")
async def delete_service_book_entry(entry_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a service book entry. Only HR/Admin/Super Admin"""
    if current_user.get("role") not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can delete entries")
    result = await db.service_book.delete_one({"entry_id": entry_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Entry not found")
    return {"message": "Entry deleted"}


