from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging
import io
import pandas as pd
from helpers.pdf import generate_salary_slip_pdf

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from helpers.lookup import find_employee_by_email
from config import *
from models import *
from helpers.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()

# Leave types that count as PAID — employee gets full salary, no LOP
PAID_LEAVE_TYPES = {"CL", "Casual Leave", "SL", "Sick Leave", "EL", "Earned Leave",
                    "CompOff", "Comp Off", "Compensatory Off", "Half Day", "Maternity Leave",
                    "Paternity Leave", "Bereavement Leave"}


async def _count_approved_leave_days(employee_id: str, month: str) -> float:
    """Count approved-leave days falling within the given YYYY-MM.

    Only PAID leave types count toward payable days. LOP/Unpaid leaves are excluded.
    Handles half-days correctly (days field already accounts for 0.5).
    """
    month_start = f"{month}-01"
    # Naive end-of-month boundary — sufficient for date-string overlap
    next_month_first = f"{month[:4]}-{int(month[5:])+1:02d}-01" if int(month[5:]) < 12 else f"{int(month[:4])+1}-01-01"
    leaves = await db.leave_requests.find({
        "employee_id": employee_id,
        "status": "approved",
        # overlap: leave starts before next month and ends on/after this month's start
        "start_date": {"$lt": next_month_first},
        "end_date": {"$gte": month_start},
    }, {"_id": 0}).to_list(200)

    total_paid = 0.0
    for lv in leaves:
        if lv.get("leave_type") not in PAID_LEAVE_TYPES:
            continue
        # If leave spans into adjacent months, prorate days that fall inside `month`
        s = max(lv["start_date"], month_start)
        e = min(lv["end_date"], next_month_first)
        # Inclusive day count between s and e (strings YYYY-MM-DD)
        try:
            from datetime import date
            sd = date.fromisoformat(s)
            ed = date.fromisoformat(e[:10])
            if e == next_month_first:
                ed = date.fromisoformat(next_month_first) - timedelta(days=0)
                # End boundary is exclusive (next month) so subtract 1 day
                days_in_month = (ed - sd).days
            else:
                days_in_month = (ed - sd).days + 1
            if lv.get("half_day"):
                total_paid += 0.5
            else:
                total_paid += max(0, days_in_month)
        except Exception:
            # Fallback: trust the recorded `days` field
            total_paid += float(lv.get("days") or 0)
    return round(total_paid, 1)


def _compute_payable_breakdown(working_days: int, present_days: int, approved_leave_days: float,
                                gross: float):
    """Returns (payable_days, unapproved_absent_days, lop_amount).

    Rule: Payable Days = Present Days + Approved Leave Days
    LOP applies only to unauthorised/unapproved absences.
    """
    payable_days = present_days + approved_leave_days
    unapproved_absent = max(0.0, working_days - payable_days)
    per_day = (gross / working_days) if working_days > 0 else 0
    lop_amount = round(unapproved_absent * per_day, 2)
    return round(payable_days, 1), round(unapproved_absent, 1), lop_amount

# ==================== PAYROLL ENDPOINTS ====================

@router.post("/payroll/generate")
async def generate_payroll(payroll_data: PayrollCreate, current_user: dict = Depends(require_permission("payroll.generate"))):
    emp = await db.employees.find_one({"employee_id": payroll_data.employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Idempotency: bail out if a payroll already exists for this employee+month.
    # Without this, repeated calls (e.g. accidental double-click) create duplicates that
    # silently shadow approved records when comprehensive-report fetches them.
    existing = await db.payroll.find_one(
        {"employee_id": payroll_data.employee_id, "month": payroll_data.month}, {"_id": 0}
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Payroll for {payroll_data.month} already exists ({existing['payroll_id']}). "
                   "Delete it first or use the Edit action to modify."
        )

    month_start = f"{payroll_data.month}-01"
    month_end = f"{payroll_data.month}-31"
    
    attendance_records = await db.attendance.find({
        "employee_id": payroll_data.employee_id,
        "date": {"$gte": month_start, "$lte": month_end}
    }, {"_id": 0}).to_list(31)
    
    present_days = sum(1 for a in attendance_records if a.get("status") == "present")
    working_days = len(attendance_records) if attendance_records else 26
    attendance_percentage = (present_days / working_days * 100) if working_days > 0 else 100
    approved_leave_days = await _count_approved_leave_days(payroll_data.employee_id, payroll_data.month)

    salary_type = (emp.get("salary_type") or "breakdown").lower()
    if salary_type == "consolidated":
        # Flat consolidated salary: no statutory breakdown
        consolidated = float(emp.get("consolidated_salary") or 0)
        basic = 0
        da = hra = ta = 0
        gross = consolidated
        pf = esi_employee = professional_tax = tds = late_penalty = 0
        payable_days, unapproved_absent_days, lop_amount = _compute_payable_breakdown(
            working_days, present_days, approved_leave_days, gross
        )
        total_deductions = lop_amount
        net_salary = round(consolidated - lop_amount, 2)
    else:
        basic = emp.get("basic_salary", 0)
        da = basic * 0.17
        hra = basic * 0.27
        ta = 3000
        gross = basic + da + hra + ta
        
        pf = basic * 0.12
        esi_employee = gross * 0.0075 if gross <= 21000 else 0
        esi_employer = gross * 0.0325 if gross <= 21000 else 0
        professional_tax = 200 if gross > 15000 else 0
        tds = gross * 0.10 if gross > 50000 else 0
        
        late_marks = sum(1 for a in attendance_records if a.get("late_mark"))
        late_penalty = (late_marks // 3) * (basic / working_days / 2) if late_marks >= 3 else 0

        payable_days, unapproved_absent_days, lop_amount = _compute_payable_breakdown(
            working_days, present_days, approved_leave_days, gross
        )
        total_deductions = pf + esi_employee + professional_tax + tds + late_penalty + lop_amount
        net_salary = gross - total_deductions

    payroll = PayrollRecord(
        employee_id=payroll_data.employee_id,
        entity_id=payroll_data.entity_id,
        month=payroll_data.month,
        salary_type=salary_type,
        consolidated_salary=float(emp.get("consolidated_salary") or 0) if salary_type == "consolidated" else 0,
        basic_salary=basic,
        da=round(da, 2),
        hra=round(hra, 2),
        ta=ta,
        gross_salary=round(gross, 2),
        pf=round(pf, 2),
        esi=round(esi_employee, 2),
        professional_tax=professional_tax,
        tds=round(tds, 2),
        late_penalty=round(late_penalty, 2),
        total_deductions=round(total_deductions, 2),
        net_salary=round(net_salary, 2),
        attendance_percentage=round(attendance_percentage, 2),
        working_days=working_days,
        present_days=present_days,
        approved_leave_days=approved_leave_days,
        unapproved_absent_days=unapproved_absent_days,
        payable_days=payable_days,
        lop_amount=lop_amount,
        status="processed",
        processed_date=datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )
    
    payroll_dict = payroll.model_dump()
    payroll_dict["created_at"] = payroll_dict["created_at"].isoformat()
    await db.payroll.insert_one(payroll_dict)
    
    await log_audit(current_user, "generate", "payroll", payroll.payroll_id, f"Generated payroll for {payroll_data.employee_id}, month {payroll_data.month}, net: {net_salary:.0f}")
    return payroll

@router.get("/payroll")
async def get_payroll_records(
    employee_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    month: Optional[str] = None,
    status: Optional[str] = None,
    include_descendants: bool = False,
    current_user: dict = Depends(require_permission("payroll.view"))
):
    query = {}
    user_role = current_user.get("role")
    
    # Role-based filtering for payroll
    if user_role in ["employee", "hod", "principal", "dean"]:
        # These roles can only see their own payroll
        emp = await find_employee_by_email(current_user.get("email"))
        if emp:
            query["employee_id"] = emp["employee_id"]
        else:
            return []
    elif user_role == "branch_admin":
        # Branch admin sees payroll across their entity + descendants
        if current_user.get("entity_id"):
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(current_user["entity_id"])
            query["entity_id"] = {"$in": ids}
    elif not await check_permission(current_user, "payroll.view_all"):
        # Other roles without view_all permission see only their own
        emp = await find_employee_by_email(current_user.get("email"))
        if emp:
            query["employee_id"] = emp["employee_id"]
    
    # Additional filters (only for HR/Admin/Super Admin)
    if employee_id and "employee_id" not in query:
        query["employee_id"] = employee_id
    if entity_id:
        if include_descendants:
            from helpers.entity_tree import get_descendant_entity_ids
            ids = await get_descendant_entity_ids(entity_id)
            query["entity_id"] = {"$in": ids}
        else:
            query["entity_id"] = entity_id
    elif current_user.get("entity_id") and user_role != "super_admin" and "employee_id" not in query and "entity_id" not in query:
        query["entity_id"] = current_user["entity_id"]
    if month:
        query["month"] = month
    if status:
        query["status"] = status
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(5000)
    return payrolls

@router.put("/payroll/{payroll_id}/verify")
async def verify_payroll(payroll_id: str, current_user: dict = Depends(require_permission("payroll.process"))):
    """Mark a payroll as verified. Required step before approval. Idempotent."""
    p = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Payroll record not found")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    await db.payroll.update_one(
        {"payroll_id": payroll_id},
        {"$set": {
            "verified": True,
            "verified_by": current_user.get("email") or current_user.get("user_id"),
            "verified_date": now,
            "status": "verified" if not p.get("approved") else p.get("status", "verified"),
        }}
    )
    await log_audit(current_user, "verify", "payroll", payroll_id, f"Verified payroll {payroll_id}")
    return {"message": "Payroll verified", "payroll_id": payroll_id, "verified_at": now}


@router.put("/payroll/{payroll_id}/approve")
async def approve_payroll(payroll_id: str, current_user: dict = Depends(require_permission("payroll.approve"))):
    """Approve a verified payroll — unlocks the employee comprehensive report."""
    p = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Payroll record not found")
    if not p.get("verified"):
        raise HTTPException(status_code=400, detail="Payroll must be verified before approval")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    await db.payroll.update_one(
        {"payroll_id": payroll_id},
        {"$set": {
            "approved": True,
            "approved_by": current_user.get("email") or current_user.get("user_id"),
            "approved_date": now,
            "status": "approved",
        }}
    )
    await log_audit(current_user, "approve", "payroll", payroll_id, f"Approved payroll {payroll_id}")
    return {"message": "Payroll approved", "payroll_id": payroll_id, "approved_at": now}

@router.put("/payroll/{payroll_id}")
async def update_payroll_record(payroll_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Update/modify a payroll record. Only Super Admin and Finance can edit payroll attributes."""
    if current_user.get("role") not in ("super_admin", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only Super Admin or Finance Manager can modify payroll records")

    body = await request.json()
    body.pop("_id", None)
    body.pop("payroll_id", None)
    body["updated_at"] = datetime.now(timezone.utc).isoformat()
    body["updated_by"] = current_user.get("user_id")

    # Fetch existing record to compute merged values
    existing = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0}) or {}

    # Recalculate gross / net based on merged values whenever salary components change.
    salary_keys = {"basic_salary", "da", "hra", "ta", "other_allowances",
                   "pf", "esi", "professional_tax", "tds", "late_penalty",
                   "other_deductions", "consolidated_salary", "salary_type"}
    if any(k in body for k in salary_keys):
        merged = {**existing, **body}
        salary_type = (merged.get("salary_type") or "breakdown").lower()
        if salary_type == "consolidated":
            cs = float(merged.get("consolidated_salary") or 0)
            other_deductions = float(merged.get("other_deductions") or 0)
            tds = float(merged.get("tds") or 0)
            body["gross_salary"] = cs
            body["basic_salary"] = 0
            body["da"] = 0
            body["hra"] = 0
            body["ta"] = 0
            body["pf"] = 0
            body["esi"] = 0
            body["professional_tax"] = 0
            body["late_penalty"] = 0
            body["total_deductions"] = round(tds + other_deductions, 2)
            body["net_salary"] = round(cs - body["total_deductions"], 2)
        else:
            basic = float(merged.get("basic_salary") or 0)
            da = float(merged.get("da") or 0)
            hra = float(merged.get("hra") or 0)
            ta = float(merged.get("ta") or 0)
            other_allowances = float(merged.get("other_allowances") or 0)
            gross = basic + da + hra + ta + other_allowances
            # Recompute PF / ESI / Prof.Tax from new gross/basic UNLESS the caller
            # explicitly provided them in the request body (manual override).
            pf = float(body["pf"]) if "pf" in body else round(basic * 0.12, 2)
            esi = float(body["esi"]) if "esi" in body else round(gross * 0.0075, 2) if gross <= 21000 else 0
            prof_tax = float(body["professional_tax"]) if "professional_tax" in body else (200 if gross > 15000 else 0)
            tds = float(merged.get("tds") or 0)
            late_penalty = float(merged.get("late_penalty") or 0)
            other_deductions = float(merged.get("other_deductions") or 0)
            total_deductions = pf + esi + prof_tax + tds + late_penalty + other_deductions
            body["gross_salary"] = round(gross, 2)
            body["pf"] = round(pf, 2)
            body["esi"] = round(esi, 2)
            body["professional_tax"] = round(prof_tax, 2)
            body["total_deductions"] = round(total_deductions, 2)
            body["net_salary"] = round(gross - total_deductions, 2)

    result = await db.payroll.update_one({"payroll_id": payroll_id}, {"$set": body})
    if result.matched_count == 0:
        result = await db.salary_slips.update_one({"payroll_id": payroll_id}, {"$set": body})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Payroll record not found")

    await log_audit(current_user, "update", "payroll", payroll_id, f"Modified payroll record {payroll_id}: {list(body.keys())}")
    updated = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    return updated or {"message": "Payroll record updated"}



@router.post("/payroll/generate-bulk")
async def generate_bulk_payroll(entity_id: str, month: str, current_user: dict = Depends(require_permission("payroll.generate"))):
    """Generate payroll for all active employees in an entity"""
    employees = await db.employees.find({"entity_id": entity_id, "is_active": {"$ne": False}}, {"_id": 0}).to_list(1000)
    if not employees:
        raise HTTPException(status_code=404, detail="No employees found for this entity")
    
    generated = 0
    skipped = 0
    errors = []
    
    for emp in employees:
        existing = await db.payroll.find_one({"employee_id": emp["employee_id"], "month": month})
        if existing:
            skipped += 1
            continue
        
        try:
            month_start = f"{month}-01"
            month_end = f"{month}-31"
            attendance_records = await db.attendance.find({
                "employee_id": emp["employee_id"],
                "date": {"$gte": month_start, "$lte": month_end}
            }, {"_id": 0}).to_list(31)
            
            present_days = sum(1 for a in attendance_records if a.get("status") == "present")
            working_days = len(attendance_records) if attendance_records else 26
            attendance_percentage = (present_days / working_days * 100) if working_days > 0 else 100
            approved_leave_days = await _count_approved_leave_days(emp["employee_id"], month)
            
            salary_type = (emp.get("salary_type") or "breakdown").lower()
            if salary_type == "consolidated":
                consolidated = float(emp.get("consolidated_salary") or 0)
                if consolidated <= 0:
                    skipped += 1
                    continue
                basic = 0
                da = hra = ta = 0
                gross = consolidated
                pf = esi_employee = professional_tax = tds = late_penalty = 0
                payable_days, unapproved_absent_days, lop_amount = _compute_payable_breakdown(
                    working_days, present_days, approved_leave_days, gross
                )
                total_deductions = lop_amount
                net_salary = round(consolidated - lop_amount, 2)
            else:
                basic = emp.get("basic_salary", 0)
                if basic <= 0:
                    skipped += 1
                    continue
                da = basic * 0.17
                hra = basic * 0.27
                ta = 3000
                gross = basic + da + hra + ta
                pf = basic * 0.12
                esi_employee = gross * 0.0075 if gross <= 21000 else 0
                professional_tax = 200 if gross > 15000 else 0
                tds = gross * 0.10 if gross > 50000 else 0
                late_marks = sum(1 for a in attendance_records if a.get("late_mark"))
                late_penalty = (late_marks // 3) * (basic / working_days / 2) if late_marks >= 3 else 0
                payable_days, unapproved_absent_days, lop_amount = _compute_payable_breakdown(
                    working_days, present_days, approved_leave_days, gross
                )
                total_deductions = pf + esi_employee + professional_tax + tds + late_penalty + lop_amount
                net_salary = gross - total_deductions
            
            payroll = PayrollRecord(
                employee_id=emp["employee_id"], entity_id=entity_id, month=month,
                salary_type=salary_type,
                consolidated_salary=float(emp.get("consolidated_salary") or 0) if salary_type == "consolidated" else 0,
                basic_salary=basic, da=round(da, 2), hra=round(hra, 2), ta=ta,
                gross_salary=round(gross, 2), pf=round(pf, 2), esi=round(esi_employee, 2),
                professional_tax=professional_tax, tds=round(tds, 2),
                late_penalty=round(late_penalty, 2), total_deductions=round(total_deductions, 2),
                net_salary=round(net_salary, 2), attendance_percentage=round(attendance_percentage, 2),
                working_days=working_days, present_days=present_days,
                approved_leave_days=approved_leave_days,
                unapproved_absent_days=unapproved_absent_days,
                payable_days=payable_days, lop_amount=lop_amount,
                status="processed", processed_date=datetime.now(timezone.utc).strftime("%Y-%m-%d")
            )
            payroll_dict = payroll.model_dump()
            payroll_dict["created_at"] = payroll_dict["created_at"].isoformat()
            await db.payroll.insert_one(payroll_dict)
            generated += 1
        except Exception as e:
            errors.append(f"{emp['employee_id']}: {str(e)}")
    
    return {"generated": generated, "skipped": skipped, "errors": errors, "total_employees": len(employees)}


@router.get("/payroll/{payroll_id}/slip")
async def download_salary_slip(payroll_id: str, current_user: dict = Depends(require_permission("payroll.view"))):
    """Download salary slip as PDF"""
    payroll = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not payroll:
        raise HTTPException(status_code=404, detail="Payroll record not found")
    
    # Check permission - employees can only download their own slips
    if current_user.get("role") == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != payroll["employee_id"]:
            raise HTTPException(status_code=403, detail="Cannot access this salary slip")
    
    employee = await db.employees.find_one({"employee_id": payroll["employee_id"]}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    entity = await db.entities.find_one({"entity_id": payroll["entity_id"]}, {"_id": 0}) or {}
    
    pdf_buffer = generate_salary_slip_pdf(employee, payroll, entity)
    
    filename = f"salary_slip_{employee['first_name']}_{employee['last_name']}_{payroll['month']}.pdf"
    
    return StreamingResponse(
        pdf_buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# ==================== PAYROLL REPORTS & STATEMENTS ====================

@router.get("/payroll/dashboard")
async def get_payroll_dashboard(current_user: dict = Depends(get_current_user)):
    """Get payroll dashboard data for HR and Super Admin"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    
    if user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    # Get current month and last 6 months
    today = datetime.now(timezone.utc)
    months = []
    for i in range(6):
        month_date = today - timedelta(days=30 * i)
        months.append(month_date.strftime("%Y-%m"))
    
    # Build query based on role
    base_query = {}
    if user_role != "super_admin" and user_entity:
        base_query["entity_id"] = user_entity
    
    # Get entities for breakdown
    entities_query = {} if user_role == "super_admin" else {"entity_id": user_entity}
    entities = await db.entities.find(entities_query, {"_id": 0}).to_list(100)
    
    # Institute-wise summary
    institute_summary = []
    for entity in entities:
        entity_payrolls = await db.payroll.find(
            {"entity_id": entity["entity_id"], "month": months[0]}, {"_id": 0}
        ).to_list(1000)
        
        total_gross = sum(p.get("gross_salary", 0) for p in entity_payrolls)
        total_net = sum(p.get("net_salary", 0) for p in entity_payrolls)
        total_deductions = sum(p.get("total_deductions", 0) for p in entity_payrolls)
        processed_count = len([p for p in entity_payrolls if p.get("status") == "processed"])
        approved_count = len([p for p in entity_payrolls if p.get("status") == "approved"])
        
        # Get total employees in entity
        total_employees = await db.employees.count_documents({"entity_id": entity["entity_id"], "is_active": {"$ne": False}})
        
        institute_summary.append({
            "entity_id": entity["entity_id"],
            "entity_name": entity["name"],
            "entity_code": entity.get("code", ""),
            "total_employees": total_employees,
            "payroll_processed": processed_count + approved_count,
            "pending": total_employees - (processed_count + approved_count),
            "total_gross": round(total_gross, 2),
            "total_net": round(total_net, 2),
            "total_deductions": round(total_deductions, 2),
            "status": "complete" if processed_count + approved_count >= total_employees else "pending"
        })
    
    # Month-wise breakdown (last 6 months)
    month_breakdown = []
    for month in months:
        month_query = {**base_query, "month": month}
        month_payrolls = await db.payroll.find(month_query, {"_id": 0}).to_list(1000)
        
        month_breakdown.append({
            "month": month,
            "total_records": len(month_payrolls),
            "total_gross": round(sum(p.get("gross_salary", 0) for p in month_payrolls), 2),
            "total_net": round(sum(p.get("net_salary", 0) for p in month_payrolls), 2),
            "total_pf": round(sum(p.get("pf", 0) for p in month_payrolls), 2),
            "total_tds": round(sum(p.get("tds", 0) for p in month_payrolls), 2),
            "approved": len([p for p in month_payrolls if p.get("status") == "approved"]),
            "processed": len([p for p in month_payrolls if p.get("status") == "processed"])
        })
    
    # Overall summary
    current_month_payrolls = await db.payroll.find({**base_query, "month": months[0]}, {"_id": 0}).to_list(1000)
    total_employees = await db.employees.count_documents({**base_query, "is_active": {"$ne": False}}) if base_query else await db.employees.count_documents({"is_active": {"$ne": False}})
    
    return {
        "current_month": months[0],
        "total_employees": total_employees,
        "payroll_processed": len(current_month_payrolls),
        "pending_payroll": total_employees - len(current_month_payrolls),
        "total_gross": round(sum(p.get("gross_salary", 0) for p in current_month_payrolls), 2),
        "total_net": round(sum(p.get("net_salary", 0) for p in current_month_payrolls), 2),
        "total_deductions": round(sum(p.get("total_deductions", 0) for p in current_month_payrolls), 2),
        "institute_summary": institute_summary,
        "month_breakdown": month_breakdown
    }

@router.get("/payroll/history/{employee_id}")
async def get_salary_history(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Get salary slip history for an employee"""
    user_role = current_user.get("role")
    
    # Check access
    if user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    payrolls = await db.payroll.find(
        {"employee_id": employee_id}, {"_id": 0}
    ).sort("month", -1).to_list(100)
    
    # Calculate yearly totals
    yearly_totals = {}
    for p in payrolls:
        year = p["month"][:4]
        if year not in yearly_totals:
            yearly_totals[year] = {
                "gross": 0, "net": 0, "pf": 0, "tds": 0, 
                "professional_tax": 0, "deductions": 0, "months": 0
            }
        yearly_totals[year]["gross"] += p.get("gross_salary", 0)
        yearly_totals[year]["net"] += p.get("net_salary", 0)
        yearly_totals[year]["pf"] += p.get("pf", 0)
        yearly_totals[year]["tds"] += p.get("tds", 0)
        yearly_totals[year]["professional_tax"] += p.get("professional_tax", 0)
        yearly_totals[year]["deductions"] += p.get("total_deductions", 0)
        yearly_totals[year]["months"] += 1
    
    return {
        "employee_id": employee_id,
        "history": payrolls,
        "yearly_totals": yearly_totals
    }

@router.get("/payroll/form16/{employee_id}/{financial_year}")
async def generate_form16(employee_id: str, financial_year: str, current_user: dict = Depends(get_current_user)):
    """Generate Form 16 (Tax Certificate) for an employee"""
    user_role = current_user.get("role")
    
    # Check access
    if user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    entity = await db.entities.find_one({"entity_id": employee.get("entity_id")}, {"_id": 0}) or {}
    
    # Parse financial year (e.g., "2025-26" -> April 2025 to March 2026)
    start_year = int(financial_year[:4])
    months = [f"{start_year}-{m:02d}" for m in range(4, 13)] + [f"{start_year + 1}-{m:02d}" for m in range(1, 4)]
    
    payrolls = await db.payroll.find({
        "employee_id": employee_id,
        "month": {"$in": months}
    }, {"_id": 0}).to_list(12)
    
    # Calculate totals
    total_gross = sum(p.get("gross_salary", 0) for p in payrolls)
    total_tds = sum(p.get("tds", 0) for p in payrolls)
    total_pf = sum(p.get("pf", 0) for p in payrolls)
    total_professional_tax = sum(p.get("professional_tax", 0) for p in payrolls)
    
    # Generate PDF
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=30, bottomMargin=30)
    elements = []
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], alignment=1, fontSize=16, spaceAfter=10)
    subtitle_style = ParagraphStyle('Subtitle', parent=styles['Normal'], alignment=1, fontSize=12, spaceAfter=20)
    
    elements.append(Paragraph("FORM 16", title_style))
    elements.append(Paragraph("Certificate under section 203 of the Income-tax Act, 1961", subtitle_style))
    elements.append(Paragraph(f"For Tax Deducted at Source on Salary", subtitle_style))
    elements.append(Paragraph(f"Financial Year: {financial_year}", subtitle_style))
    elements.append(Spacer(1, 20))
    
    # Employer Details
    elements.append(Paragraph("<b>Part A - Details of Employer</b>", styles['Heading3']))
    employer_data = [
        ['Name of Employer', entity.get('name', 'SGI Campus')],
        ['TAN of Employer', 'PNEA00001A'],
        ['Address', entity.get('address', 'Kolhapur, Maharashtra')],
    ]
    employer_table = Table(employer_data, colWidths=[200, 300])
    employer_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('PADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(employer_table)
    elements.append(Spacer(1, 20))
    
    # Employee Details
    elements.append(Paragraph("<b>Part B - Details of Employee</b>", styles['Heading3']))
    employee_data = [
        ['Name of Employee', f"{employee.get('first_name', '')} {employee.get('last_name', '')}"],
        ['PAN of Employee', employee.get('pan_number', 'XXXXX0000X')],
        ['Employee ID', employee.get('employee_id', '')],
        ['Designation', employee.get('designation', '')],
    ]
    employee_table = Table(employee_data, colWidths=[200, 300])
    employee_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('PADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(employee_table)
    elements.append(Spacer(1, 20))
    
    # Salary Details
    elements.append(Paragraph("<b>Part C - Details of Salary Paid and Tax Deducted</b>", styles['Heading3']))
    salary_data = [
        ['Particulars', 'Amount (₹)'],
        ['Gross Salary', f"{total_gross:,.2f}"],
        ['Deduction u/s 80C (PF)', f"{total_pf:,.2f}"],
        ['Professional Tax', f"{total_professional_tax:,.2f}"],
        ['Total Income', f"{total_gross - total_pf - total_professional_tax:,.2f}"],
        ['Tax Deducted at Source (TDS)', f"{total_tds:,.2f}"],
    ]
    salary_table = Table(salary_data, colWidths=[350, 150])
    salary_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('BACKGROUND', (0, 0), (-1, 0), colors.Color(0.2, 0.2, 0.6)),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('PADDING', (0, 0), (-1, -1), 8),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
    ]))
    elements.append(salary_table)
    elements.append(Spacer(1, 30))
    
    # Declaration
    elements.append(Paragraph(
        "I certify that a sum of Rs. " + f"{total_tds:,.2f}" + " has been deducted and deposited to the credit of the Central Government.",
        styles['Normal']
    ))
    elements.append(Spacer(1, 40))
    elements.append(Paragraph("_____________________", styles['Normal']))
    elements.append(Paragraph("Authorized Signatory", styles['Normal']))
    
    doc.build(elements)
    buffer.seek(0)
    
    filename = f"Form16_{employee['first_name']}_{employee['last_name']}_{financial_year}.pdf"
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.get("/payroll/pf-statement/{employee_id}")
async def get_pf_statement(employee_id: str, financial_year: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get PF (Provident Fund) statement for an employee"""
    user_role = current_user.get("role")
    
    # Check access
    if user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    # Get payroll records
    query = {"employee_id": employee_id}
    if financial_year:
        start_year = int(financial_year[:4])
        months = [f"{start_year}-{m:02d}" for m in range(4, 13)] + [f"{start_year + 1}-{m:02d}" for m in range(1, 4)]
        query["month"] = {"$in": months}
    
    payrolls = await db.payroll.find(query, {"_id": 0}).sort("month", 1).to_list(100)
    
    # Calculate PF breakdown
    pf_records = []
    total_employee_pf = 0
    total_employer_pf = 0
    
    for p in payrolls:
        employee_pf = p.get("pf", 0)
        employer_pf = employee_pf  # Employer matches employee contribution
        total_employee_pf += employee_pf
        total_employer_pf += employer_pf
        
        pf_records.append({
            "month": p["month"],
            "basic_salary": p.get("basic_salary", 0),
            "employee_contribution": round(employee_pf, 2),
            "employer_contribution": round(employer_pf, 2),
            "total": round(employee_pf + employer_pf, 2)
        })
    
    return {
        "employee_id": employee_id,
        "employee_name": f"{employee.get('first_name', '')} {employee.get('last_name', '')}",
        "pf_account_number": employee.get("pf_account_number", "MH/KOL/00000000"),
        "uan": employee.get("uan_number", "100000000000"),
        "financial_year": financial_year or "All Time",
        "records": pf_records,
        "summary": {
            "total_employee_contribution": round(total_employee_pf, 2),
            "total_employer_contribution": round(total_employer_pf, 2),
            "total_pf": round(total_employee_pf + total_employer_pf, 2),
            "interest_rate": "8.25%",
            "months_contributed": len(pf_records)
        }
    }

@router.get("/payroll/esi-statement/{employee_id}")
async def get_esi_statement(employee_id: str, financial_year: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get ESI (Employee State Insurance) statement for an employee"""
    user_role = current_user.get("role")
    
    # Check access
    if user_role == "employee":
        emp = await find_employee_by_email(current_user.get("email"))
        if not emp or emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    # Get payroll records
    query = {"employee_id": employee_id}
    if financial_year:
        start_year = int(financial_year[:4])
        months = [f"{start_year}-{m:02d}" for m in range(4, 13)] + [f"{start_year + 1}-{m:02d}" for m in range(1, 4)]
        query["month"] = {"$in": months}
    
    payrolls = await db.payroll.find(query, {"_id": 0}).sort("month", 1).to_list(100)
    
    # Calculate ESI breakdown (0.75% employee, 3.25% employer for gross <= 21000)
    esi_records = []
    total_employee_esi = 0
    total_employer_esi = 0
    
    for p in payrolls:
        gross = p.get("gross_salary", 0)
        if gross <= 21000:  # ESI applicable only if gross <= 21000
            employee_esi = gross * 0.0075
            employer_esi = gross * 0.0325
        else:
            employee_esi = 0
            employer_esi = 0
        
        total_employee_esi += employee_esi
        total_employer_esi += employer_esi
        
        esi_records.append({
            "month": p["month"],
            "gross_salary": gross,
            "employee_contribution": round(employee_esi, 2),
            "employer_contribution": round(employer_esi, 2),
            "total": round(employee_esi + employer_esi, 2),
            "applicable": gross <= 21000
        })
    
    return {
        "employee_id": employee_id,
        "employee_name": f"{employee.get('first_name', '')} {employee.get('last_name', '')}",
        "esi_number": employee.get("esi_number", "00-00-000000-000-0000"),
        "financial_year": financial_year or "All Time",
        "records": esi_records,
        "summary": {
            "total_employee_contribution": round(total_employee_esi, 2),
            "total_employer_contribution": round(total_employer_esi, 2),
            "total_esi": round(total_employee_esi + total_employer_esi, 2),
            "contribution_period": len([r for r in esi_records if r["applicable"]])
        }
    }

@router.get("/payroll/reports")
async def get_payroll_reports(
    entity_id: Optional[str] = None,
    month: Optional[str] = None,
    report_type: str = "summary",
    current_user: dict = Depends(get_current_user)
):
    """Get payroll reports - summary, deductions, or full"""
    user_role = current_user.get("role")
    
    if user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    # Build query
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif user_role != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    if month:
        query["month"] = month
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(1000)
    
    # Get employee names
    employee_ids = list(set(p["employee_id"] for p in payrolls))
    employees = await db.employees.find({"employee_id": {"$in": employee_ids}}, {"_id": 0}).to_list(1000)
    emp_map = {e["employee_id"]: f"{e.get('first_name', '')} {e.get('last_name', '')}" for e in employees}
    
    if report_type == "summary":
        return {
            "report_type": "summary",
            "total_records": len(payrolls),
            "total_gross": round(sum(p.get("gross_salary", 0) for p in payrolls), 2),
            "total_net": round(sum(p.get("net_salary", 0) for p in payrolls), 2),
            "total_deductions": round(sum(p.get("total_deductions", 0) for p in payrolls), 2),
            "total_pf": round(sum(p.get("pf", 0) for p in payrolls), 2),
            "total_tds": round(sum(p.get("tds", 0) for p in payrolls), 2),
            "total_professional_tax": round(sum(p.get("professional_tax", 0) for p in payrolls), 2),
            "average_salary": round(sum(p.get("net_salary", 0) for p in payrolls) / len(payrolls), 2) if payrolls else 0
        }
    elif report_type == "deductions":
        return {
            "report_type": "deductions",
            "records": [{
                "employee_id": p["employee_id"],
                "employee_name": emp_map.get(p["employee_id"], "Unknown"),
                "month": p["month"],
                "pf": p.get("pf", 0),
                "tds": p.get("tds", 0),
                "professional_tax": p.get("professional_tax", 0),
                "late_penalty": p.get("late_penalty", 0),
                "other_deductions": p.get("other_deductions", 0),
                "total_deductions": p.get("total_deductions", 0)
            } for p in payrolls],
            "totals": {
                "pf": round(sum(p.get("pf", 0) for p in payrolls), 2),
                "tds": round(sum(p.get("tds", 0) for p in payrolls), 2),
                "professional_tax": round(sum(p.get("professional_tax", 0) for p in payrolls), 2),
                "total": round(sum(p.get("total_deductions", 0) for p in payrolls), 2)
            }
        }
    else:
        return {
            "report_type": "full",
            "records": [{
                **p,
                "employee_name": emp_map.get(p["employee_id"], "Unknown")
            } for p in payrolls]
        }

@router.get("/payroll/reports/download")
async def download_payroll_report(
    entity_id: Optional[str] = None,
    month: Optional[str] = None,
    report_type: str = "summary",
    current_user: dict = Depends(get_current_user)
):
    """Download payroll report as PDF"""
    user_role = current_user.get("role")
    
    if user_role not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    # Get report data
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif user_role != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    if month:
        query["month"] = month
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(1000)
    
    # Get employee and entity info
    employee_ids = list(set(p["employee_id"] for p in payrolls))
    employees = await db.employees.find({"employee_id": {"$in": employee_ids}}, {"_id": 0}).to_list(1000)
    emp_map = {e["employee_id"]: f"{e.get('first_name', '')} {e.get('last_name', '')}" for e in employees}
    
    entity = None
    if entity_id:
        entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})
    
    # Generate PDF
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=30, bottomMargin=30, leftMargin=30, rightMargin=30)
    elements = []
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], alignment=1, fontSize=16, spaceAfter=10)
    
    elements.append(Paragraph("PAYROLL REPORT", title_style))
    if entity:
        elements.append(Paragraph(entity.get("name", "All Institutes"), ParagraphStyle('Subtitle', alignment=1, fontSize=12)))
    elements.append(Paragraph(f"Month: {month or 'All'}", ParagraphStyle('Subtitle', alignment=1, fontSize=10)))
    elements.append(Spacer(1, 20))
    
    # Summary
    total_gross = sum(p.get("gross_salary", 0) for p in payrolls)
    total_net = sum(p.get("net_salary", 0) for p in payrolls)
    total_deductions = sum(p.get("total_deductions", 0) for p in payrolls)
    
    summary_data = [
        ['Total Employees', str(len(payrolls))],
        ['Total Gross Salary', f"₹{total_gross:,.2f}"],
        ['Total Deductions', f"₹{total_deductions:,.2f}"],
        ['Total Net Salary', f"₹{total_net:,.2f}"],
    ]
    summary_table = Table(summary_data, colWidths=[200, 200])
    summary_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('PADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 20))
    
    # Detail table
    if payrolls:
        elements.append(Paragraph("<b>Employee-wise Details</b>", styles['Heading3']))
        detail_data = [['Employee', 'Gross', 'Deductions', 'Net', 'Status']]
        for p in payrolls[:50]:  # Limit to 50 records
            detail_data.append([
                emp_map.get(p["employee_id"], "Unknown")[:20],
                f"₹{p.get('gross_salary', 0):,.0f}",
                f"₹{p.get('total_deductions', 0):,.0f}",
                f"₹{p.get('net_salary', 0):,.0f}",
                p.get("status", "N/A")
            ])
        
        detail_table = Table(detail_data, colWidths=[150, 80, 80, 80, 70])
        detail_table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('BACKGROUND', (0, 0), (-1, 0), colors.Color(0.2, 0.2, 0.6)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('PADDING', (0, 0), (-1, -1), 5),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        elements.append(detail_table)
    
    doc.build(elements)
    buffer.seek(0)
    
    filename = f"Payroll_Report_{month or 'All'}_{datetime.now().strftime('%Y%m%d')}.pdf"
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )



# ==================== PAYROLL FINANCE WORKFLOW ====================

@router.put("/payroll/{payroll_id}/finance-review")
async def finance_review_payroll(payroll_id: str, action: str, comment: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Finance manager verifies/rejects payroll - action: verify, reject"""
    if current_user.get("role") not in ["finance", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only Finance Manager can review payroll")
    
    payroll = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not payroll:
        raise HTTPException(status_code=404, detail="Payroll not found")
    
    if action == "verify":
        await db.payroll.update_one({"payroll_id": payroll_id}, {"$set": {
            "status": "finalized", "finance_verified_by": current_user.get("user_id"),
            "finance_verified_at": datetime.now(timezone.utc).isoformat(),
            "finance_comment": comment
        }})
        await log_audit(current_user, "finance_verify", "payroll", payroll_id, f"Finalized payroll {payroll_id}")
        return {"message": "Payroll finalized by finance"}
    elif action == "reject":
        await db.payroll.update_one({"payroll_id": payroll_id}, {"$set": {
            "status": "corrections_needed", "finance_comment": comment,
            "finance_rejected_by": current_user.get("user_id"),
            "finance_rejected_at": datetime.now(timezone.utc).isoformat()
        }})
        await log_audit(current_user, "finance_reject", "payroll", payroll_id, f"Rejected payroll {payroll_id}: {comment}")
        return {"message": "Payroll sent back to HR for corrections"}
    raise HTTPException(status_code=400, detail="Invalid action")

@router.put("/payroll/{payroll_id}/mark-paid")
async def mark_payroll_paid(payroll_id: str, current_user: dict = Depends(get_current_user)):
    """Mark payroll as paid - Finance Manager"""
    if current_user.get("role") not in ["finance", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only Finance Manager can mark as paid")
    payroll = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not payroll:
        raise HTTPException(status_code=404, detail="Payroll not found")
    if payroll.get("status") != "finalized":
        raise HTTPException(status_code=400, detail="Payroll must be finalized before marking as paid")
    await db.payroll.update_one({"payroll_id": payroll_id}, {"$set": {
        "status": "paid", "paid_by": current_user.get("user_id"),
        "paid_at": datetime.now(timezone.utc).isoformat()
    }})
    await log_audit(current_user, "mark_paid", "payroll", payroll_id, f"Marked payroll {payroll_id} as paid")
    return {"message": "Payroll marked as paid"}

@router.get("/payroll/bank-export")
async def export_bank_details(entity_id: Optional[str] = None, month: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Export bank details CSV for salary payment - Finance Manager"""
    if current_user.get("role") not in ["finance", "hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    query = {"status": {"$in": ["finalized", "approved", "processed"]}}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") not in ["super_admin"]:
        query["entity_id"] = current_user["entity_id"]
    if month:
        query["month"] = month
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(1000)
    emp_ids = list(set(p["employee_id"] for p in payrolls))
    employees = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(1000)
    emp_map = {e["employee_id"]: e for e in employees}
    
    output = io.StringIO()
    import csv
    writer = csv.writer(output)
    writer.writerow(["Employee ID", "Employee Name", "Bank Name", "Account Number", "IFSC Code", "Net Salary", "Month", "Status"])
    for p in payrolls:
        emp = emp_map.get(p["employee_id"], {})
        writer.writerow([
            p["employee_id"],
            f"{emp.get('first_name', '')} {emp.get('last_name', '')}",
            emp.get("bank_name", "N/A"),
            emp.get("bank_account", "N/A"),
            emp.get("ifsc_code", "N/A"),
            p.get("net_salary", 0),
            p.get("month", ""),
            p.get("status", "")
        ])
    
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=bank_payment_{month or 'all'}.csv"}
    )

# ==================== CUSTOM REPORTS ====================

@router.get("/reports/custom")
async def generate_custom_report(
    report_type: str,
    entity_id: Optional[str] = None,
    department: Optional[str] = None,
    month: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Generate custom reports - HR and Finance"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    emp_query = {"is_active": {"$ne": False}}
    if entity_id:
        emp_query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") not in ["super_admin"]:
        emp_query["entity_id"] = current_user["entity_id"]
    if department:
        emp_query["department"] = department
    
    employees = await db.employees.find(emp_query, {"_id": 0}).to_list(1000)
    
    if report_type == "employee_details":
        return {"report_type": "employee_details", "data": [{
            "employee_id": e["employee_id"], "name": f"{e.get('first_name','')} {e.get('last_name','')}",
            "email": e.get("email", ""), "phone": e.get("phone", ""),
            "department": e.get("department", ""), "designation": e.get("designation", ""),
            "date_of_joining": e.get("date_of_joining", ""), "category": e.get("category", ""),
            "qualification": e.get("highest_qualification", ""), "experience": e.get("experience_years", 0)
        } for e in employees]}
    
    elif report_type == "bank_details":
        return {"report_type": "bank_details", "data": [{
            "employee_id": e["employee_id"], "name": f"{e.get('first_name','')} {e.get('last_name','')}",
            "bank_name": e.get("bank_name", "N/A"), "account_number": e.get("bank_account", "N/A"),
            "ifsc_code": e.get("ifsc_code", "N/A"), "pan_number": e.get("pan_number", "N/A"),
            "basic_salary": e.get("basic_salary", 0)
        } for e in employees]}
    
    elif report_type == "monthly_salary":
        if not month:
            month = datetime.now(timezone.utc).strftime("%Y-%m")
        pay_query = {"month": month}
        if entity_id:
            pay_query["entity_id"] = entity_id
        elif current_user.get("entity_id") and current_user.get("role") not in ["super_admin"]:
            pay_query["entity_id"] = current_user["entity_id"]
        payrolls = await db.payroll.find(pay_query, {"_id": 0}).to_list(1000)
        emp_map = {e["employee_id"]: f"{e.get('first_name','')} {e.get('last_name','')}" for e in employees}
        return {"report_type": "monthly_salary", "month": month, "data": [{
            "employee_id": p["employee_id"], "name": emp_map.get(p["employee_id"], "Unknown"),
            "basic": p.get("basic_salary", 0), "gross": p.get("gross_salary", 0),
            "pf": p.get("pf", 0), "tds": p.get("tds", 0),
            "deductions": p.get("total_deductions", 0), "net": p.get("net_salary", 0),
            "status": p.get("status", "")
        } for p in payrolls]}
    
    raise HTTPException(status_code=400, detail="Invalid report type")

@router.get("/reports/custom/download")
async def download_custom_report(
    report_type: str, entity_id: Optional[str] = None, department: Optional[str] = None,
    month: Optional[str] = None, format: str = "csv",
    current_user: dict = Depends(get_current_user)
):
    """Download custom report as CSV"""
    if current_user.get("role") not in ["hr", "admin", "super_admin", "finance"]:
        raise HTTPException(status_code=403, detail="Access denied")
    
    emp_query = {"is_active": {"$ne": False}}
    if entity_id:
        emp_query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") not in ["super_admin"]:
        emp_query["entity_id"] = current_user["entity_id"]
    if department:
        emp_query["department"] = department
    
    employees = await db.employees.find(emp_query, {"_id": 0}).to_list(1000)
    
    import csv
    output = io.StringIO()
    writer = csv.writer(output)
    
    if report_type == "employee_details":
        writer.writerow(["ID", "Name", "Email", "Phone", "Department", "Designation", "DOJ", "Category", "Qualification", "Experience"])
        for e in employees:
            writer.writerow([e["employee_id"], f"{e.get('first_name','')} {e.get('last_name','')}", e.get("email",""), e.get("phone",""), e.get("department",""), e.get("designation",""), e.get("date_of_joining",""), e.get("category",""), e.get("highest_qualification",""), e.get("experience_years",0)])
    elif report_type == "bank_details":
        writer.writerow(["ID", "Name", "Bank", "Account", "IFSC", "PAN", "Basic Salary"])
        for e in employees:
            writer.writerow([e["employee_id"], f"{e.get('first_name','')} {e.get('last_name','')}", e.get("bank_name","N/A"), e.get("bank_account","N/A"), e.get("ifsc_code","N/A"), e.get("pan_number","N/A"), e.get("basic_salary",0)])
    elif report_type == "monthly_salary":
        if not month:
            month = datetime.now(timezone.utc).strftime("%Y-%m")
        pay_query = {"month": month}
        if entity_id:
            pay_query["entity_id"] = entity_id
        payrolls = await db.payroll.find(pay_query, {"_id": 0}).to_list(1000)
        emp_map = {e["employee_id"]: f"{e.get('first_name','')} {e.get('last_name','')}" for e in employees}
        writer.writerow(["ID", "Name", "Basic", "Gross", "PF", "TDS", "Total Deductions", "Net Salary", "Status"])
        for p in payrolls:
            writer.writerow([p["employee_id"], emp_map.get(p["employee_id"],"Unknown"), p.get("basic_salary",0), p.get("gross_salary",0), p.get("pf",0), p.get("tds",0), p.get("total_deductions",0), p.get("net_salary",0), p.get("status","")])
    
    output.seek(0)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={report_type}_{month or 'all'}.csv"})


@router.delete("/payroll/{payroll_id}")
async def delete_payroll_record(payroll_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a payroll/salary slip record (HR/Admin/Finance only)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only HR/Admin/Finance can delete payroll records")
    # Primary collection used by generate/get/update is db.payroll
    result = await db.payroll.delete_one({"payroll_id": payroll_id})
    # Legacy fallback for any older records stored in db.salary_slips
    if result.deleted_count == 0:
        result = await db.salary_slips.delete_one({"payroll_id": payroll_id})
    if result.deleted_count == 0:
        result = await db.salary_slips.delete_one({"slip_id": payroll_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Payroll record not found")
    await log_audit(current_user, "delete", "payroll", payroll_id, f"Deleted payroll record {payroll_id}")
    return {"message": "Payroll record deleted"}


@router.delete("/payroll/structure/{structure_id}")
async def delete_salary_structure(structure_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a salary structure (HR/Admin only)."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can delete salary structures")
    result = await db.payroll_structures.delete_one({"structure_id": structure_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Salary structure not found")
    await log_audit(current_user, "delete", "payroll", structure_id, f"Deleted salary structure {structure_id}")
    return {"message": "Salary structure deleted"}



# ==================== EMPLOYEE COMPREHENSIVE REPORT ====================
# Employee-facing endpoint — returns the consolidated payroll + leave + attendance report.
# Visibility rule: only payrolls that are BOTH verified AND approved are returned. This
# enforces the HR-controlled release of payslips. Self-access OR HR/admin lookup allowed.

@router.get("/payroll/employee/{employee_id}/comprehensive-report")
async def employee_comprehensive_report(
    employee_id: str,
    month: str,
    current_user: dict = Depends(get_current_user)
):
    role = current_user.get("role")
    # Authorisation — employee can only see their own report; HR/Admin can see anyone's
    if role not in ("super_admin", "admin", "hr"):
        own_emp = await find_employee_by_email(current_user.get("email"))
        if not own_emp or own_emp.get("employee_id") != employee_id:
            raise HTTPException(status_code=403, detail="You can only view your own report")

    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    # If multiple payrolls exist for the same month (legacy data), prefer the verified+approved
    # one, otherwise the most-recently created. This protects against historical duplicates.
    candidates = await db.payroll.find(
        {"employee_id": employee_id, "month": month}, {"_id": 0}
    ).sort("created_at", -1).to_list(20)
    if not candidates:
        raise HTTPException(status_code=404, detail=f"No payroll generated for {month}")
    payroll = next((c for c in candidates if c.get("verified") and c.get("approved")), candidates[0])
    if not (payroll.get("verified") and payroll.get("approved")):
        raise HTTPException(
            status_code=403,
            detail="This payroll is pending HR verification & approval. You'll be notified once released."
        )

    # Attendance summary for the month
    month_start = f"{month}-01"
    next_month_first = f"{month[:4]}-{int(month[5:])+1:02d}-01" if int(month[5:]) < 12 else f"{int(month[:4])+1}-01-01"
    attendance = await db.attendance.find(
        {"employee_id": employee_id, "date": {"$gte": month_start, "$lt": next_month_first}},
        {"_id": 0}
    ).to_list(40)
    att_summary = {
        "working_days": len(attendance) if attendance else payroll.get("working_days", 26),
        "present_days": sum(1 for a in attendance if a.get("status") == "present"),
        "late_marks": sum(1 for a in attendance if a.get("late_mark")),
        "half_days": sum(1 for a in attendance if a.get("status") == "half-day"),
    }

    # Leave summary for the month
    leaves_in_month = await db.leave_requests.find({
        "employee_id": employee_id,
        "status": "approved",
        "start_date": {"$lt": next_month_first},
        "end_date": {"$gte": month_start},
    }, {"_id": 0}).to_list(100)
    leave_by_type: Dict[str, float] = {}
    for lv in leaves_in_month:
        leave_by_type[lv["leave_type"]] = leave_by_type.get(lv["leave_type"], 0) + float(lv.get("days") or 0)

    # Current leave balances
    leave_balances = await db.leave_balances.find({"employee_id": employee_id}, {"_id": 0}).to_list(20)

    # YTD totals (financial year April → March)
    year = int(month[:4])
    fy_start = f"{year if int(month[5:]) >= 4 else year-1}-04"
    fy_end = f"{year+1 if int(month[5:]) >= 4 else year}-03"
    ytd_payrolls = await db.payroll.find({
        "employee_id": employee_id,
        "month": {"$gte": fy_start, "$lte": fy_end},
        "approved": True,
    }, {"_id": 0}).to_list(12)
    ytd = {
        "gross": round(sum(p.get("gross_salary", 0) for p in ytd_payrolls), 2),
        "net": round(sum(p.get("net_salary", 0) for p in ytd_payrolls), 2),
        "tds": round(sum(p.get("tds", 0) for p in ytd_payrolls), 2),
        "pf": round(sum(p.get("pf", 0) for p in ytd_payrolls), 2),
        "months_paid": len(ytd_payrolls),
    }

    return {
        "employee": {
            "employee_id": emp.get("employee_id"),
            "name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip() or emp.get("name"),
            "email": emp.get("email"),
            "designation": emp.get("designation"),
            "department": emp.get("department"),
            "entity_id": emp.get("entity_id"),
        },
        "month": month,
        "payslip": payroll,
        "attendance": att_summary,
        "leave_taken_in_month": leave_by_type,
        "leave_balances": leave_balances,
        "ytd": ytd,
    }
