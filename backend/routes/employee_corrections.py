"""
Employee Correction Requests
============================
Employees can flag issues with their own profile data (wrong department/designation/name/etc.)
HR / Super Admin reviews and applies the change (or rejects).

Workflow:
  1. Employee submits correction request → status=pending
  2. HR or Super Admin reviews → approve (applies change to employee record + notifies) OR reject
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional, List
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.email import send_email_notification

logger = logging.getLogger(__name__)
router = APIRouter()


# Whitelist of fields an employee can request a correction for
ALLOWED_CORRECTION_FIELDS = {
    "first_name", "middle_name", "last_name",
    "phone", "emergency_contact",
    "department", "designation", "category",
    "date_of_joining", "date_of_birth", "gender",
    "qualification", "experience_years",
    "current_address", "permanent_address",
    "blood_group", "marital_status",
}


@router.post("/employee-corrections")
async def submit_correction_request(request: Request, current_user: dict = Depends(get_current_user)):
    """Employee submits a correction request for their own profile."""
    body = await request.json()
    field_name = (body.get("field_name") or "").strip()
    proposed_value = body.get("proposed_value")
    reason = (body.get("reason") or "").strip()

    if not field_name or proposed_value is None:
        raise HTTPException(status_code=400, detail="field_name and proposed_value are required")
    if field_name not in ALLOWED_CORRECTION_FIELDS:
        raise HTTPException(status_code=400, detail=f"Field '{field_name}' is not editable via correction. Allowed: {sorted(ALLOWED_CORRECTION_FIELDS)}")
    if not reason or len(reason) < 5:
        raise HTTPException(status_code=400, detail="Please provide a brief reason (at least 5 characters)")

    emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee profile not found for current user")

    # Idempotency: prevent duplicate pending request for the same field
    existing = await db.employee_corrections.find_one({
        "employee_id": emp["employee_id"],
        "field_name": field_name,
        "status": "pending"
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=409, detail=f"A pending correction request already exists for '{field_name}'. Please wait for HR to review.")

    current_value = emp.get(field_name)
    correction = {
        "correction_id": f"corr_{uuid.uuid4().hex[:12]}",
        "employee_id": emp["employee_id"],
        "employee_name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
        "employee_email": current_user["email"],
        "entity_id": emp.get("entity_id"),
        "department": emp.get("department"),
        "field_name": field_name,
        "current_value": current_value,
        "proposed_value": proposed_value,
        "reason": reason,
        "status": "pending",  # pending / approved / rejected
        "submitted_by": current_user["user_id"],
        "submitted_at": datetime.now(timezone.utc).isoformat(),
        "reviewed_by": None,
        "reviewed_at": None,
        "reviewer_notes": None,
    }
    await db.employee_corrections.insert_one(correction)
    await log_audit(current_user, "correction_submit", "employee_correction", correction["correction_id"],
                    f"Correction request for {field_name} on employee {emp['employee_id']}")
    correction.pop("_id", None)
    return {"message": "Correction request submitted. HR will review shortly.", "correction_id": correction["correction_id"], "correction": correction}


@router.get("/employee-corrections")
async def list_correction_requests(
    status: Optional[str] = None,
    entity_id: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """HR / Super Admin lists all correction requests; employees list their own."""
    role = current_user.get("role")
    query = {}
    if status:
        query["status"] = status

    if role in ("super_admin", "admin"):
        if entity_id:
            query["entity_id"] = entity_id
    elif role == "hr":
        query["entity_id"] = current_user.get("entity_id")
    else:
        # Employee — only own
        emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
        if not emp:
            return []
        query["employee_id"] = emp["employee_id"]

    items = await db.employee_corrections.find(query, {"_id": 0}).sort("submitted_at", -1).to_list(1000)
    return items


@router.get("/me/corrections")
async def my_corrections(current_user: dict = Depends(get_current_user)):
    """Employee — list own correction requests."""
    emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
    if not emp:
        return []
    items = await db.employee_corrections.find(
        {"employee_id": emp["employee_id"]}, {"_id": 0}
    ).sort("submitted_at", -1).to_list(500)
    return items


@router.post("/employee-corrections/{correction_id}/approve")
async def approve_correction(correction_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR / Super Admin approves a correction → applies change to employee record + notifies employee."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can approve corrections")

    body = await request.json() if (await request.body()) else {}
    notes = (body.get("notes") or "").strip() if isinstance(body, dict) else ""

    correction = await db.employee_corrections.find_one({"correction_id": correction_id}, {"_id": 0})
    if not correction:
        raise HTTPException(status_code=404, detail="Correction request not found")
    if correction["status"] != "pending":
        raise HTTPException(status_code=400, detail=f"Cannot approve a request that is already {correction['status']}")

    # HR can only act on their own entity
    if current_user.get("role") == "hr" and correction.get("entity_id") != current_user.get("entity_id"):
        raise HTTPException(status_code=403, detail="HR can only approve corrections for their own institute")

    # Apply the change to employee record
    field = correction["field_name"]
    new_value = correction["proposed_value"]
    update = {field: new_value, "updated_at": datetime.now(timezone.utc).isoformat()}

    # Special case: if field is first/middle/last name, also update user's `name`
    await db.employees.update_one({"employee_id": correction["employee_id"]}, {"$set": update})
    if field in ("first_name", "middle_name", "last_name"):
        emp_after = await db.employees.find_one({"employee_id": correction["employee_id"]}, {"_id": 0})
        full = " ".join(filter(None, [emp_after.get("first_name"), emp_after.get("middle_name"), emp_after.get("last_name")])).strip()
        await db.users.update_one({"email": correction["employee_email"]}, {"$set": {"name": full}})
    if field == "department":
        await db.users.update_one({"email": correction["employee_email"]}, {"$set": {"department": new_value}})

    await db.employee_corrections.update_one(
        {"correction_id": correction_id},
        {"$set": {
            "status": "approved",
            "reviewed_by": current_user["user_id"],
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reviewer_notes": notes or None,
        }}
    )

    # Notify employee via email
    try:
        subject = "SGI HRMS — Your Profile Correction Request Was Approved"
        html_content = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
          <div style="background:#DC2626; padding:18px; text-align:center;">
            <h2 style="color:white; margin:0;">SGI HRMS</h2>
            <p style="color:#FCA5A5; margin:0;">Profile Update Confirmation</p>
          </div>
          <div style="padding:24px; background:#f9fafb;">
            <p>Hi {correction.get('employee_name','')},</p>
            <p>Your request to correct your <strong>{field.replace('_',' ').title()}</strong> has been approved by HR.</p>
            <div style="background:white; border:1px solid #e5e7eb; border-radius:8px; padding:14px; margin:14px 0;">
              <p style="margin:4px 0;"><strong>Field:</strong> {field.replace('_',' ').title()}</p>
              <p style="margin:4px 0;"><strong>Previous value:</strong> {correction.get('current_value') or '(empty)'}</p>
              <p style="margin:4px 0;"><strong>Updated value:</strong> {new_value}</p>
            </div>
            {f'<p><strong>HR notes:</strong> {notes}</p>' if notes else ''}
            <p style="color:#6b7280; font-size:12px;">This change is now reflected across your profile.</p>
          </div>
        </div>
        """
        await send_email_notification(
            recipient_email=correction["employee_email"],
            recipient_name=correction.get("employee_name", ""),
            subject=subject,
            html_content=html_content,
            notification_type="correction_approved"
        )
    except Exception as e:
        logger.warning(f"Email dispatch failed for correction approval: {e}")

    await log_audit(current_user, "correction_approve", "employee_correction", correction_id,
                    f"Applied correction for {correction['employee_id']}: {field} = {new_value}")
    return {"message": "Correction approved and applied"}


@router.post("/employee-corrections/{correction_id}/reject")
async def reject_correction(correction_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """HR / Super Admin rejects a correction with optional notes."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR / Super Admin can reject corrections")

    body = await request.json() if (await request.body()) else {}
    notes = (body.get("notes") or "").strip() if isinstance(body, dict) else ""

    correction = await db.employee_corrections.find_one({"correction_id": correction_id}, {"_id": 0})
    if not correction:
        raise HTTPException(status_code=404, detail="Correction request not found")
    if correction["status"] != "pending":
        raise HTTPException(status_code=400, detail=f"Cannot reject a request that is already {correction['status']}")

    if current_user.get("role") == "hr" and correction.get("entity_id") != current_user.get("entity_id"):
        raise HTTPException(status_code=403, detail="HR can only reject corrections for their own institute")

    await db.employee_corrections.update_one(
        {"correction_id": correction_id},
        {"$set": {
            "status": "rejected",
            "reviewed_by": current_user["user_id"],
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reviewer_notes": notes or None,
        }}
    )

    # Notify employee
    try:
        subject = "SGI HRMS — Your Profile Correction Request Was Not Approved"
        html_content = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
          <div style="background:#6b7280; padding:18px; text-align:center;">
            <h2 style="color:white; margin:0;">SGI HRMS</h2>
            <p style="color:#d1d5db; margin:0;">Profile Correction Update</p>
          </div>
          <div style="padding:24px; background:#f9fafb;">
            <p>Hi {correction.get('employee_name','')},</p>
            <p>Your request to update <strong>{correction['field_name'].replace('_',' ').title()}</strong> was not approved by HR.</p>
            {f'<p><strong>HR notes:</strong> {notes}</p>' if notes else '<p>Please contact HR for clarification.</p>'}
          </div>
        </div>
        """
        await send_email_notification(
            recipient_email=correction["employee_email"],
            recipient_name=correction.get("employee_name", ""),
            subject=subject,
            html_content=html_content,
            notification_type="correction_rejected"
        )
    except Exception as e:
        logger.warning(f"Email dispatch failed for correction rejection: {e}")

    await log_audit(current_user, "correction_reject", "employee_correction", correction_id,
                    f"Rejected correction for {correction['employee_id']}: {correction['field_name']}")
    return {"message": "Correction rejected"}


@router.delete("/employee-corrections/{correction_id}")
async def delete_correction(correction_id: str, current_user: dict = Depends(get_current_user)):
    """Super Admin can delete any correction record. Employee can withdraw their own pending request."""
    correction = await db.employee_corrections.find_one({"correction_id": correction_id}, {"_id": 0})
    if not correction:
        raise HTTPException(status_code=404, detail="Correction request not found")

    role = current_user.get("role")
    if role not in ("super_admin", "admin"):
        # Allow employee to withdraw own pending
        emp = await db.employees.find_one({"email": current_user["email"]}, {"_id": 0})
        if not emp or emp["employee_id"] != correction["employee_id"]:
            raise HTTPException(status_code=403, detail="You cannot delete this correction request")
        if correction["status"] != "pending":
            raise HTTPException(status_code=400, detail="You can only withdraw a pending request")

    await db.employee_corrections.delete_one({"correction_id": correction_id})
    await log_audit(current_user, "correction_delete", "employee_correction", correction_id,
                    f"Deleted correction for {correction['employee_id']}: {correction['field_name']}")
    return {"message": "Correction request deleted"}
