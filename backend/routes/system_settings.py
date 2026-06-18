"""System-wide settings — Academic Year, etc.

Only super_admin can modify. All authenticated users can read.
Stored in `system_settings` collection keyed by `key` field.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime, timezone

from database import db
from auth import get_current_user
from helpers.audit import log_audit

router = APIRouter()


class AcademicYear(BaseModel):
    label: str = Field(..., min_length=4, description="e.g. '2025-26'")
    start_date: str = Field(..., description="YYYY-MM-DD")
    end_date: str = Field(..., description="YYYY-MM-DD")
    is_current: bool = True
    reset_leave_balances_on_start: bool = False


@router.get("/system-settings/academic-year")
async def list_academic_years(current_user: dict = Depends(get_current_user)):
    """Read-accessible by all authenticated users — needed for AY-aware UI."""
    doc = await db.system_settings.find_one({"key": "academic_years"}, {"_id": 0})
    years = (doc or {}).get("value", []) if doc else []
    current = next((y for y in years if y.get("is_current")), years[0] if years else None)
    return {"years": years, "current": current}


@router.get("/system-settings/academic-year/current")
async def get_current_academic_year(current_user: dict = Depends(get_current_user)):
    """Returns the currently active academic year — used by Dashboard / reports."""
    doc = await db.system_settings.find_one({"key": "academic_years"}, {"_id": 0})
    years = (doc or {}).get("value", []) if doc else []
    current = next((y for y in years if y.get("is_current")), None)
    if not current:
        # Fall back to a sensible default based on today's date
        today = datetime.now(timezone.utc)
        # Indian academic year typically June-May or April-March; default to April-March
        year = today.year if today.month >= 4 else today.year - 1
        current = {
            "label": f"{year}-{(year+1) % 100:02d}",
            "start_date": f"{year}-04-01",
            "end_date": f"{year+1}-03-31",
            "is_current": True,
            "reset_leave_balances_on_start": False,
        }
    return current


def _require_super_admin(current_user: dict):
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only Super Admin can modify academic year settings")


@router.post("/system-settings/academic-year")
async def add_academic_year(
    ay: AcademicYear,
    current_user: dict = Depends(get_current_user),
):
    _require_super_admin(current_user)
    if ay.start_date >= ay.end_date:
        raise HTTPException(status_code=400, detail="start_date must be before end_date")

    doc = await db.system_settings.find_one({"key": "academic_years"}, {"_id": 0}) or {"key": "academic_years", "value": []}
    years: List[dict] = doc.get("value", [])

    # If the new entry is marked current, demote everyone else
    if ay.is_current:
        for y in years:
            y["is_current"] = False

    # Replace if same label exists, else append
    label_set = False
    for i, y in enumerate(years):
        if y.get("label") == ay.label:
            years[i] = ay.model_dump()
            label_set = True
            break
    if not label_set:
        years.append(ay.model_dump())

    await db.system_settings.update_one(
        {"key": "academic_years"},
        {"$set": {"value": years, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    await log_audit(current_user, "create", "system_settings", "academic_years",
                    f"Added/updated academic year {ay.label}")
    return {"message": "Academic year saved", "academic_year": ay.model_dump()}


@router.put("/system-settings/academic-year/{label}/set-current")
async def set_current_academic_year(label: str, current_user: dict = Depends(get_current_user)):
    _require_super_admin(current_user)
    doc = await db.system_settings.find_one({"key": "academic_years"}, {"_id": 0})
    if not doc or not doc.get("value"):
        raise HTTPException(status_code=404, detail="No academic years configured")
    years = doc["value"]
    found = False
    for y in years:
        if y.get("label") == label:
            y["is_current"] = True
            found = True
        else:
            y["is_current"] = False
    if not found:
        raise HTTPException(status_code=404, detail=f"Academic year '{label}' not found")
    await db.system_settings.update_one(
        {"key": "academic_years"},
        {"$set": {"value": years, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    await log_audit(current_user, "update", "system_settings", "academic_years",
                    f"Set current academic year to {label}")
    return {"message": f"Academic year '{label}' is now active"}


@router.delete("/system-settings/academic-year/{label}")
async def delete_academic_year(label: str, current_user: dict = Depends(get_current_user)):
    _require_super_admin(current_user)
    doc = await db.system_settings.find_one({"key": "academic_years"}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="No academic years configured")
    years = [y for y in doc.get("value", []) if y.get("label") != label]
    await db.system_settings.update_one(
        {"key": "academic_years"},
        {"$set": {"value": years, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    await log_audit(current_user, "delete", "system_settings", "academic_years",
                    f"Deleted academic year {label}")
    return {"message": f"Academic year '{label}' removed"}
