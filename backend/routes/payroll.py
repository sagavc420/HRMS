from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from pydantic import BaseModel
from datetime import datetime, timezone, timedelta
import uuid
import logging
import io
import math
import pandas as pd
from helpers.pdf import generate_salary_slip_pdf

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from helpers.lookup import find_employee_by_email
from helpers.leave_pay import is_unpaid_leave
from helpers.salary_master import round_half, compute_pf_slab, compute_profession_tax_slab, cla_amount as _cla_amount, DEFAULT_CLA as _DEFAULT_CLA
from models import PayrollCreate, PayrollRecord
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from helpers.audit import log_audit
from helpers.names import full_name

logger = logging.getLogger(__name__)
router = APIRouter()

# Leave types that count as PAID — employee gets full salary, no LOP
# Kept for reference only — paid/unpaid is now decided by helpers.leave_pay (every approved
# leave is paid unless HR marked it without pay or the type name says so).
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
        # Every approved leave type is paid (Medical, On-Duty, Academic, Study, Vacation …);
        # only an LWP-marked approval or a without-pay type is excluded.
        if is_unpaid_leave(lv):
            continue
        if lv.get("paid_days") is not None and float(lv["paid_days"]) == 0:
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
            # Half-day must be detected the same way everywhere (flag OR days == 0.5),
            # otherwise the Monthly Report and Monthly Approval tabs disagree by 0.5.
            if lv.get("half_day") or float(lv.get("days") or 1) == 0.5:
                counted = 0.5
            else:
                counted = max(0, days_in_month)
            # A partially-paid approval (HR marked some days without pay) only
            # contributes its PAID portion.
            if lv.get("paid_days") is not None:
                counted = min(counted, float(lv["paid_days"]))
            total_paid += counted
        except Exception:
            # Fallback: trust the recorded `days` field
            total_paid += float(lv.get("paid_days") if lv.get("paid_days") is not None else lv.get("days") or 0)
    return round(total_paid, 1)


async def _count_lwp_days(employee_id: str, month: str) -> float:
    """Approved leave days in this month that were marked LEAVE WITHOUT PAY.
    Shown on the attendance/payroll sheet; already excluded from payable days."""
    month_start = f"{month}-01"
    next_month_first = (f"{month[:4]}-{int(month[5:]) + 1:02d}-01" if int(month[5:]) < 12
                        else f"{int(month[:4]) + 1}-01-01")
    leaves = await db.leave_requests.find({
        "employee_id": employee_id, "status": "approved",
        "start_date": {"$lt": next_month_first}, "end_date": {"$gte": month_start},
    }, {"_id": 0, "days": 1, "paid_days": 1, "unpaid_days": 1, "lwp": 1}).to_list(200)
    total = 0.0
    for lv in leaves:
        if lv.get("lwp"):
            total += float(lv.get("unpaid_days") if lv.get("unpaid_days") is not None else lv.get("days") or 0)
        elif lv.get("unpaid_days"):
            total += float(lv["unpaid_days"])
    return round(total, 1)


def _prorate(amount: float, payable_days: float, working_days: int) -> float:
    """Pro-rate a monthly amount by attendance. Defensive against zero working_days."""
    if working_days <= 0:
        return round(float(amount or 0), 2)
    return round((float(amount or 0) * float(payable_days or 0)) / float(working_days), 2)


def _calendar_days_in_month(month: str) -> int:
    """Return total days in a YYYY-MM month (e.g. '2026-02' -> 28)."""
    import calendar
    y, m = int(month[:4]), int(month[5:7])
    return calendar.monthrange(y, m)[1]


async def _resolve_default_cla(entity_id: str, designation: str) -> float:
    """Look up the default CLA for an entity+designation. Returns 0 if not configured."""
    if not entity_id or not designation:
        return 0
    cfg = await db.designation_cla.find_one(
        {"entity_id": entity_id, "designation": designation}, {"_id": 0}
    )
    return float(cfg.get("cla", 0)) if cfg else 0


async def get_cla_cfg(entity_id: str) -> dict:
    """Per-institute CLA config {enabled, teaching, non_teaching}. Missing → default (ON 800/400)."""
    if entity_id:
        cfg = await db.payroll_cla_settings.find_one({"entity_id": entity_id}, {"_id": 0})
        if cfg:
            return cfg
    return dict(_DEFAULT_CLA)


async def cla_cfg_map(entity_ids) -> dict:
    """Map of entity_id → CLA config for a set of entities (for report/batch loops)."""
    ids = [e for e in set(entity_ids or []) if e]
    if not ids:
        return {}
    rows = await db.payroll_cla_settings.find({"entity_id": {"$in": ids}}, {"_id": 0}).to_list(5000)
    return {r["entity_id"]: r for r in rows}


class ClaSettingIn(BaseModel):
    enabled: bool = True
    teaching: float = 800.0
    non_teaching: float = 400.0


def _cla_manage_roles(current_user: dict):
    if (current_user.get("role") or "").lower() not in (
            "super_admin", "admin", "hr", "institute_admin", "branch_admin", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only HR / Admin / Finance can manage CLA settings")


@router.get("/payroll/cla-settings")
async def list_cla_settings(current_user: dict = Depends(get_current_user)):
    """One row per institute in scope with its CLA config (defaults applied where unset)."""
    _cla_manage_roles(current_user)
    role = (current_user.get("role") or "").lower()
    q = {}
    if role != "super_admin" and current_user.get("entity_id"):
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    ents = await db.entities.find(q, {"_id": 0, "entity_id": 1, "name": 1, "type": 1}).sort("name", 1).to_list(3000)
    saved = {r["entity_id"]: r for r in await db.payroll_cla_settings.find({}, {"_id": 0}).to_list(5000)}
    out = []
    for e in ents:
        cfg = saved.get(e["entity_id"])
        out.append({
            "entity_id": e["entity_id"], "name": e.get("name") or e["entity_id"], "type": e.get("type"),
            "enabled": bool(cfg.get("enabled", True)) if cfg else True,
            "teaching": float(cfg.get("teaching", 800.0)) if cfg else 800.0,
            "non_teaching": float(cfg.get("non_teaching", 400.0)) if cfg else 400.0,
            "configured": bool(cfg),
        })
    return out


@router.put("/payroll/cla-settings/{entity_id}")
async def upsert_cla_settings(entity_id: str, body: ClaSettingIn,
                              current_user: dict = Depends(get_current_user)):
    _cla_manage_roles(current_user)
    ent = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0, "name": 1})
    if not ent:
        raise HTTPException(status_code=404, detail="Institute not found")
    doc = {"entity_id": entity_id, "enabled": bool(body.enabled),
           "teaching": float(body.teaching or 0), "non_teaching": float(body.non_teaching or 0),
           "updated_at": datetime.now(timezone.utc).isoformat(),
           "updated_by": current_user.get("name")}
    await db.payroll_cla_settings.update_one({"entity_id": entity_id}, {"$set": doc}, upsert=True)
    await log_audit(current_user, "update", "payroll_cla_settings", entity_id,
                    f"CLA for '{ent.get('name')}' → {'ON' if body.enabled else 'OFF'} "
                    f"(T ₹{body.teaching:g} / NT ₹{body.non_teaching:g})")
    return {"message": "CLA settings saved", **doc}


@router.delete("/payroll/cla-settings/{entity_id}")
async def reset_cla_settings(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Remove an institute's CLA override → it falls back to the default (ON, ₹800 / ₹400)."""
    _cla_manage_roles(current_user)
    await db.payroll_cla_settings.delete_one({"entity_id": entity_id})
    await log_audit(current_user, "delete", "payroll_cla_settings", entity_id,
                    "Reset CLA to default (ON ₹800 / ₹400)")
    return {"message": "CLA reset to default", "enabled": True,
            "teaching": 800.0, "non_teaching": 400.0, "configured": False}


# Single definition of these rules lives in helpers/salary_master.py so the editable
# Employee Master grid and payroll can never drift apart.
_round_half = round_half
_compute_pf_slab = compute_pf_slab
_compute_profession_tax_slab = compute_profession_tax_slab


async def _compute_payroll_for_employee(
    emp: dict, working_days: int, present_days: int, approved_leave_days: float,
    late_marks: int = 0, manual_overrides: Optional[Dict[str, float]] = None,
    payable_days: Optional[float] = None, month: Optional[str] = None,
) -> Dict[str, Any]:
    """Pure salary calculator — used by both /generate and /generate-bulk.

    Implements the rules confirmed by HR:
      - DA / HRA / CLA / Special Allowance amounts are stored per employee (already in Employee model).
      - PF / Profession Tax / Bus / Staff Quarters stored per employee.
      - Monthly manual overrides (TDS, Arrears, Advance, Electricity, Local Mart) flow in via
        `manual_overrides` (defaults to 0 if not passed in).
      - Consolidated employees skip ALL the breakdown components — PAY is the only earning.
    """
    overrides = manual_overrides or {}
    salary_type = (emp.get("salary_type") or "breakdown").lower()

    # Payable-days basis: Payable Days = Month Days − unapproved absences.
    # Week-offs, paid holidays and approved paid leaves all count as payable.
    month_days = _calendar_days_in_month(month) if month else int(working_days or 30)
    if payable_days is None:
        unapproved = max(0.0, float(working_days or 0) - float(present_days or 0) - float(approved_leave_days or 0))
        payable_days = max(0.0, month_days - unapproved)
    payable_days = round(min(float(payable_days), float(month_days)), 1)
    unapproved_absent_days = round(max(0.0, month_days - payable_days), 1)

    if salary_type == "consolidated":
        consolidated = float(emp.get("consolidated_salary") or 0)
        basic_earned = _prorate(consolidated, payable_days, month_days)
        gross = basic_earned
        # Profession Tax: NIL for handicapped/senior citizens; gender-based slabs; Feb ₹300
        pt_stored = float(emp.get("profession_tax") or 0)
        if emp.get("is_handicapped") or emp.get("is_senior_citizen"):
            professional_tax = 0
        elif pt_stored > 0:
            professional_tax = pt_stored
        elif emp.get("pt_applicable", True):
            professional_tax = _compute_profession_tax_slab(gross, emp.get("gender"), month)
        else:
            professional_tax = 0
        advance = float(overrides.get("advance", 0))
        # Local Mart: MANUAL entry only (payroll override or master value) — no auto-slab
        lm_override = overrides.get("local_mart_deduction")
        local_mart = float(lm_override) if lm_override is not None else float(emp.get("localmart") or 0)
        other_deductions = float(overrides.get("other_deductions", emp.get("other_deduction") or 0))
        # All master deduction categories apply to consolidated staff too
        bus_charges = float(overrides.get("bus_charges", emp.get("bus") or 0))
        staff_quarters = float(overrides.get("staff_quarters", emp.get("accommodation") or 0))
        tds = float(overrides.get("tds", emp.get("tds") or 0))
        electricity = float(overrides.get("electricity", 0))
        # ESIC: manual value wins; else auto 0.75% of gross (rounded UP) when applicable & gross ≤ ₹21,000
        esi_override = overrides.get("esi")
        esi_stored = float(emp.get("esic") or 0)
        esi_employer = 0.0
        if esi_override is not None:
            esi = float(esi_override)
        elif esi_stored > 0:
            esi = esi_stored
        elif emp.get("esic_applicable") and gross <= 21000:
            esi = float(math.ceil(gross * 0.0075))
            esi_employer = float(math.ceil(gross * 0.0325))
        else:
            esi = 0
        # PF for consolidated staff (e.g. office boys): fixed amount from the master's
        # Provident Fund field / payroll override — no auto-slab for consolidated.
        pf = float(overrides.get("pf", emp.get("provident_fund") or 0))
        total_ded = round(pf + professional_tax + esi + tds + bus_charges + advance
                          + staff_quarters + electricity + local_mart + other_deductions, 2)
        net_salary = round(gross - total_ded, 2)

        return {
            "salary_type": "consolidated",
            "consolidated_salary": consolidated,
            "pay": consolidated, "agp": 0, "gross_basic": consolidated,
            "basic_salary": basic_earned,
            "grade_pay": 0, "da": 0, "hra": 0, "cla": 0, "ta": 0,
            "hod_allowance": 0,
            "allowance": 0, "special_allowance": 0, "research_allowance": 0,
            "other_allowances": 0, "arrears": 0,
            "gross_salary": gross,
            "pf": pf, "esi": esi,
            "pf_employer": 0, "esi_employer": esi_employer,
            "professional_tax": professional_tax,
            "tds": tds, "leave_deduction": 0, "late_penalty": 0,
            "bus_charges": bus_charges, "advance": advance,
            "staff_quarters": staff_quarters, "electricity": electricity,
            "local_mart_deduction": local_mart,
            "other_deductions": other_deductions,
            "total_deductions": total_ded,
            "net_salary": net_salary,
            "working_days": working_days, "present_days": present_days,
            "month_days": month_days,
            "approved_leave_days": approved_leave_days,
            "unapproved_absent_days": unapproved_absent_days,
            "payable_days": payable_days,
            "lop_amount": 0,
            "attendance_percentage": round((payable_days / month_days * 100) if month_days else 100, 2),
        }

    # ---------- Breakdown (Permanent) ----------
    pay = float(emp.get("basic_salary") or 0)
    agp = float(emp.get("agp") or 0)
    gross_basic = pay + agp

    # DA % regime: when DA Percentage is set, DA = Gross Basic × DA% and HRA = 10% of
    # Gross Basic. Otherwise fall back to the stored fixed amounts (legacy employees).
    da_pct = float(emp.get("da_percentage") or 0)
    if da_pct > 0:
        da_amt = round(gross_basic * da_pct / 100.0, 2)
        hra_amt = round(gross_basic * 0.10, 2)
    else:
        da_amt = float(emp.get("da") or 0)
        hra_amt = float(emp.get("hra") or 0)
    # CLA: per-institute config (default Teaching ₹800 / Non-Teaching ₹400; can be off or edited)
    cla_amt = _cla_amount(emp, await get_cla_cfg(emp.get("entity_id")))
    hod_allowance_amt = float(emp.get("hod_allowance") or 0)
    special_allowance_amt = float(overrides.get("special_allowance", emp.get("special_allowance") or 0))
    allowance_amt = float(emp.get("other_allowance") or 0)
    # Legacy fallback: many older employees stored their Special Allowance under `other_allowance`
    if special_allowance_amt <= 0 and allowance_amt > 0:
        special_allowance_amt = allowance_amt
        allowance_amt = 0

    # Prorate every monthly earning by payable_days / month_days (calendar days)
    basic_earned = _prorate(gross_basic, payable_days, month_days)
    da = _prorate(da_amt, payable_days, month_days)
    hra = _prorate(hra_amt, payable_days, month_days)
    cla = _prorate(cla_amt, payable_days, month_days)
    hod_allowance = _prorate(hod_allowance_amt, payable_days, month_days)
    allowance = _prorate(allowance_amt, payable_days, month_days)
    special_allowance = _prorate(special_allowance_amt, payable_days, month_days)
    arrears = float(overrides.get("arrears", 0))

    gross = round(basic_earned + da + hra + cla + hod_allowance + allowance + special_allowance + arrears, 2)

    # ---------- Deductions ----------
    # PF: If stored amount > 0 → use it verbatim. Otherwise, if flag says PF applies, compute
    # via SGI slab (12% of BASIC+DA capped at ₹1800). Both use the FULL basic+da (not prorated).
    pf_stored = float(emp.get("provident_fund") or 0)
    pf_applicable = emp.get("pf_applicable", True)
    earned_basic_da = round(basic_earned + da, 2)   # prorated by payable days
    if pf_stored > 0:
        # Fixed PF holds only while EARNED basic+DA ≥ ₹15,000; below that (fewer paid
        # days) → 12% of earned basic+DA.
        pf = _round_half(0.12 * earned_basic_da) if 0 < earned_basic_da < 15000 else pf_stored
    elif pf_applicable:
        pf = _compute_pf_slab(gross_basic + da_amt)  # slab uses UN-prorated basic+da
    else:
        pf = 0
    # Employer PF share 13% of the same ceiling-capped base (stored but hidden from slips)
    pf_employer = _round_half(min(gross_basic + da_amt, 15000.0) * 0.13) if pf > 0 else 0

    # Profession Tax: NIL for handicapped/senior citizens; else fixed override or
    # gender-based slab on gross salary (February → ₹300 for the ₹200 slab)
    pt_stored = float(emp.get("profession_tax") or 0)
    pt_applicable = emp.get("pt_applicable", True)
    if emp.get("is_handicapped") or emp.get("is_senior_citizen"):
        profession_tax = 0
    elif pt_stored > 0:
        profession_tax = pt_stored
    elif pt_applicable:
        profession_tax = _compute_profession_tax_slab(gross, emp.get("gender"), month)
    else:
        profession_tax = 0

    bus_charges = float(overrides.get("bus_charges", emp.get("bus") or 0))
    staff_quarters = float(overrides.get("staff_quarters", emp.get("accommodation") or 0))
    tds = float(overrides.get("tds", emp.get("tds") or 0))
    advance = float(overrides.get("advance", 0))
    electricity = float(overrides.get("electricity", 0))

    # Local Mart: MANUAL entry only (payroll override or master value) — no auto-slab
    lm_override = overrides.get("local_mart_deduction")
    local_mart = float(lm_override) if lm_override is not None else float(emp.get("localmart") or 0)

    other_deductions = float(overrides.get("other_deductions", emp.get("other_deduction") or 0))
    # ESIC: manual value wins; else auto 0.75% of gross (rounded UP to next rupee)
    # when ESIC applicable is ticked and gross salary ≤ ₹21,000
    esi_override = overrides.get("esi")
    esi_stored = float(emp.get("esic") or 0)
    esi_employer = 0.0
    if esi_override is not None:
        esi = float(esi_override)
    elif esi_stored > 0:
        esi = esi_stored
    elif emp.get("esic_applicable") and gross <= 21000:
        esi = float(math.ceil(gross * 0.0075))
        esi_employer = float(math.ceil(gross * 0.0325))
    else:
        esi = 0

    # Late penalty is manual-only now — the locked monthly snapshot already deducts
    # late-mark days from payable_days, so auto-computing here would double-deduct.
    late_penalty = float(overrides.get("late_penalty", 0))

    # LOP is fully handled by prorating earnings on payable days — no separate deduction
    # (a separate LOP line on top of proration double-deducted absences).
    lop_amount = 0

    total_ded = round(
        pf + esi + profession_tax + tds + bus_charges + advance + staff_quarters
        + electricity + local_mart + other_deductions + late_penalty, 2
    )
    net_salary = round(gross - total_ded, 2)

    return {
        "salary_type": "breakdown",
        "consolidated_salary": 0,
        "pay": pay, "agp": agp, "gross_basic": gross_basic,
        "basic_salary": basic_earned,
        "grade_pay": agp,  # back-compat
        "da": da, "hra": hra, "cla": cla, "ta": 0,
        "hod_allowance": hod_allowance,
        "allowance": allowance, "special_allowance": special_allowance,
        "research_allowance": 0,
        "other_allowances": 0,
        "arrears": arrears,
        "gross_salary": gross,
        "pf": pf, "esi": esi,
        "pf_employer": pf_employer, "esi_employer": esi_employer,
        "professional_tax": profession_tax,
        "tds": tds, "leave_deduction": 0,
        "late_penalty": round(late_penalty, 2),
        "bus_charges": bus_charges, "advance": advance,
        "staff_quarters": staff_quarters, "electricity": electricity,
        "local_mart_deduction": local_mart,
        "other_deductions": other_deductions,
        "total_deductions": total_ded,
        "net_salary": net_salary,
        "working_days": working_days, "present_days": present_days,
        "month_days": month_days,
        "approved_leave_days": approved_leave_days,
        "unapproved_absent_days": unapproved_absent_days,
        "payable_days": payable_days,
        "lop_amount": lop_amount,
        "attendance_percentage": round((payable_days / month_days * 100) if month_days else 100, 2),
    }


async def _get_locked_attendance(employee_id: str, entity_id: str, month: str):
    """Return (working_days, present_days, approved_leave_days, late_marks, approval_id) from the
    HR-approved monthly snapshot, or None if the month is NOT yet approved.
    """
    approval = await db.monthly_attendance_approvals.find_one(
        {"entity_id": entity_id, "month": month, "locked": True}, {"_id": 0}
    )
    if not approval:
        return None
    snap = next(
        (e for e in approval.get("employees_snapshot", []) if e.get("employee_id") == employee_id),
        None,
    )
    if not snap:
        # Employee was not part of the approved snapshot — treat as not approved
        return None
    return {
        "working_days": int(snap.get("working_days") or approval.get("working_days") or 0),
        "present_days": float(snap.get("present_days") or 0),
        "approved_leave_days": float(snap.get("approved_leave_days") or 0),
        "late_marks": int(snap.get("late_marks") or 0),
        "payable_days": float(snap["payable_days"]) if snap.get("payable_days") is not None else None,
        "approval_id": approval.get("approval_id"),
    }

# ==================== PAYROLL ENDPOINTS ====================

@router.post("/payroll/generate")
async def generate_payroll(payroll_data: PayrollCreate, current_user: dict = Depends(require_permission("payroll.generate"))):
    from routes.salary_revision import apply_due_revisions
    await apply_due_revisions(payroll_data.month)
    emp = await db.employees.find_one({"employee_id": payroll_data.employee_id}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    # Idempotency
    existing = await db.payroll.find_one(
        {"employee_id": payroll_data.employee_id, "month": payroll_data.month}, {"_id": 0}
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Payroll for {payroll_data.month} already exists ({existing['payroll_id']}). "
                   "Delete it first or use the Edit action to modify."
        )

    # Gate: HR must have locked the month's attendance before payroll can be generated
    locked = await _get_locked_attendance(
        payroll_data.employee_id, payroll_data.entity_id or emp.get("entity_id"), payroll_data.month
    )
    if not locked:
        raise HTTPException(
            status_code=412,
            detail=(
                f"Monthly attendance for {payroll_data.month} has not been approved by HR yet. "
                "Please go to Attendance → Monthly Approval and lock the month before generating payroll."
            ),
        )

    computed = await _compute_payroll_for_employee(
        emp,
        working_days=locked["working_days"],
        present_days=locked["present_days"],
        approved_leave_days=locked["approved_leave_days"],
        late_marks=locked["late_marks"],
        payable_days=locked["payable_days"],
        month=payroll_data.month,
    )

    payroll = PayrollRecord(
        employee_id=payroll_data.employee_id,
        entity_id=payroll_data.entity_id or emp.get("entity_id"),
        month=payroll_data.month,
        status="processed",
        processed_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        attendance_approval_id=locked["approval_id"],
        **computed,
    )
    payroll_dict = payroll.model_dump()
    payroll_dict["created_at"] = payroll_dict["created_at"].isoformat()
    await db.payroll.insert_one(payroll_dict)

    await log_audit(
        current_user, "generate", "payroll", payroll.payroll_id,
        f"Generated payroll for {payroll_data.employee_id}, month {payroll_data.month}, net: {computed['net_salary']:.0f}"
    )
    return payroll

async def _refresh_stale_payrolls(payrolls: list) -> list:
    """Auto-refresh un-verified, never-manually-edited payroll records from the CURRENT
    employee master + locked attendance snapshot. This makes salary corrections done in
    the Employee Master reflect immediately in already-generated months (e.g. June)
    without HR having to delete/regenerate.

    Skips records that are finalized / paid or were manually edited (updated_by set).
    Processed / verified / approved records DO refresh (status & approval flags are kept) —
    HR corrections in the master must reflect until the money actually goes out.
    Per-month one-off values (arrears, advance, electricity) are preserved; ESIC/TDS/Bus/
    Staff Quarters re-read from the employee master.
    """
    approvals_cache: Dict[tuple, Optional[dict]] = {}
    emp_ids = list({p["employee_id"] for p in payrolls})
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(len(emp_ids) + 10)
    emp_map = {e["employee_id"]: e for e in emps}

    compare_keys = ["basic_salary", "da", "hra", "cla", "hod_allowance", "allowance",
                    "special_allowance", "gross_salary", "pf", "esi", "professional_tax",
                    "tds", "bus_charges", "staff_quarters", "local_mart_deduction",
                    "other_deductions", "total_deductions", "net_salary", "payable_days"]

    for p in payrolls:
        if (p.get("status") or "").lower() in ("finalized", "paid") or p.get("updated_by"):
            continue
        emp = emp_map.get(p["employee_id"])
        if not emp:
            continue
        key = (p.get("entity_id"), p.get("month"))
        if key not in approvals_cache:
            approvals_cache[key] = await db.monthly_attendance_approvals.find_one(
                {"entity_id": key[0], "month": key[1], "locked": True}, {"_id": 0}
            )
        approval = approvals_cache[key]
        snap = None
        if approval:
            snap = next((e for e in approval.get("employees_snapshot", [])
                         if e.get("employee_id") == p["employee_id"]), None)
        working = int((snap or {}).get("working_days") or (approval or {}).get("working_days")
                      or p.get("working_days") or 0)
        present = float((snap or {}).get("present_days") or p.get("present_days") or 0)
        leaves = float((snap or {}).get("approved_leave_days") or p.get("approved_leave_days") or 0)
        payable = None
        if snap and snap.get("payable_days") is not None:
            payable = float(snap["payable_days"])
        elif p.get("payable_days") is not None:
            # No locked snapshot for this record — keep the payable days already computed
            # at generation instead of letting it reset to the full month.
            payable = float(p["payable_days"])
        # Preserve per-month manual one-offs; ESIC/TDS/Bus/Quarters re-read from master.
        # Auto late-penalty is dropped (payable days from the snapshot already account
        # for late-mark deductions)
        overrides = {k: float(p.get(k) or 0) for k in ("arrears", "advance", "electricity")}
        try:
            computed = await _compute_payroll_for_employee(
                emp, working_days=working, present_days=present, approved_leave_days=leaves,
                manual_overrides=overrides, payable_days=payable, month=p.get("month"),
            )
        except Exception as e:
            logger.warning(f"payroll refresh failed for {p.get('payroll_id')}: {e}")
            continue
        changed = any(abs(float(p.get(k) or 0) - float(computed.get(k) or 0)) > 0.01 for k in compare_keys)
        if changed or p.get("late_penalty") != computed.get("late_penalty") or p.get("lop_amount") != computed.get("lop_amount"):
            update = {**computed, "refreshed_at": datetime.now(timezone.utc).isoformat()}
            await db.payroll.update_one({"payroll_id": p["payroll_id"]}, {"$set": update})
            p.update(update)
    return payrolls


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
            if not emp.get("payroll_visible"):
                return []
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

    # Auto-refresh stale records from the employee master when HR/Admin views a month
    if month and payrolls and (user_role or "").lower() in ("super_admin", "admin", "hr", "finance", "finance_head", "institute_admin", "branch_admin"):
        payrolls = await _refresh_stale_payrolls(payrolls)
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
    """Update / modify a payroll record. Super Admin, HR, and Finance can edit.

    Recomputes `gross_salary`, `total_deductions`, `net_salary` whenever ANY earning or deduction
    field is touched, so HR can edit a single field (e.g. Local Mart Deduction) without
    having to redo the math.
    """
    if (current_user.get("role") or "").lower() not in ("super_admin", "admin", "hr", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only Admin / HR / Finance can modify payroll records")

    body = await request.json()
    body.pop("_id", None)
    body.pop("payroll_id", None)
    persist_to_master = bool(body.pop("persist_to_master", False))
    body["updated_at"] = datetime.now(timezone.utc).isoformat()
    body["updated_by"] = current_user.get("user_id")

    existing = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0}) or {}

    # All fields that can mutate gross/total/net
    earning_keys = {"basic_salary", "da", "hra", "cla", "ta", "allowance", "special_allowance",
                    "research_allowance", "other_allowances", "arrears",
                    "consolidated_salary", "salary_type", "pay", "agp", "gross_basic"}
    deduction_keys = {"pf", "esi", "professional_tax", "tds", "leave_deduction", "late_penalty",
                       "bus_charges", "advance", "staff_quarters", "electricity",
                       "local_mart_deduction", "other_deductions", "lop_amount"}

    if any(k in body for k in earning_keys | deduction_keys):
        merged = {**existing, **body}
        salary_type = (merged.get("salary_type") or "breakdown").lower()

        if salary_type == "consolidated":
            # For consolidated, gross_salary tracks `basic_salary` (the prorated PAY)
            basic = float(merged.get("basic_salary") or merged.get("consolidated_salary") or 0)
            gross = basic
            body["gross_salary"] = round(gross, 2)
            body["basic_salary"] = round(basic, 2)
            # Force unused breakdown fields to 0 (PF is allowed for consolidated staff)
            for k in ("da", "hra", "cla", "ta", "allowance", "special_allowance",
                      "research_allowance", "other_allowances", "arrears"):
                body[k] = 0
            pf = float(merged.get("pf") or 0)
            prof_tax = float(merged.get("professional_tax") or 0)
            esi = float(merged.get("esi") or 0)
            tds = float(merged.get("tds") or 0)
            advance = float(merged.get("advance") or 0)
            bus = float(merged.get("bus_charges") or 0)
            sq = float(merged.get("staff_quarters") or 0)
            elec = float(merged.get("electricity") or 0)
            local_mart = float(merged.get("local_mart_deduction") or 0)
            other_ded = float(merged.get("other_deductions") or 0)
            late_pen = float(merged.get("late_penalty") or 0)
            total_ded = pf + prof_tax + esi + tds + advance + bus + sq + elec + local_mart + other_ded + late_pen
            body["professional_tax"] = round(prof_tax, 2)
            body["total_deductions"] = round(total_ded, 2)
            body["net_salary"] = round(gross - total_ded, 2)
        else:
            # Breakdown — sum every monthly earning
            keys = ["basic_salary", "da", "hra", "cla", "ta", "allowance", "special_allowance",
                    "research_allowance", "other_allowances", "arrears"]
            gross = sum(float(merged.get(k) or 0) for k in keys)
            body["gross_salary"] = round(gross, 2)

            # LOP is excluded — absences are already reflected in the prorated earnings
            ded_keys = ["pf", "esi", "professional_tax", "tds", "leave_deduction", "late_penalty",
                        "bus_charges", "advance", "staff_quarters", "electricity",
                        "local_mart_deduction", "other_deductions"]
            total_ded = sum(float(merged.get(k) or 0) for k in ded_keys)
            body["total_deductions"] = round(total_ded, 2)
            body["net_salary"] = round(gross - total_ded, 2)

    result = await db.payroll.update_one({"payroll_id": payroll_id}, {"$set": body})
    if result.matched_count == 0:
        result = await db.salary_slips.update_one({"payroll_id": payroll_id}, {"$set": body})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Payroll record not found")

    # Optionally persist the CTC-structure earnings + permanent deductions back to the
    # employee master record so next month's payroll auto-applies these values without
    # HR having to re-enter them.
    persisted_fields = []
    if persist_to_master and existing.get("employee_id"):
        # Map payroll-field → employee-field. Only CTC-structure earnings + permanent
        # deductions are propagated — per-month one-offs (arrears, advance, tds override,
        # electricity, late_penalty, lop_amount) intentionally stay per-month.
        payroll_to_emp = {
            "pay": "basic_salary",
            "agp": "agp",
            "da": "da",
            "hra": "hra",
            "cla": "cla",
            "hod_allowance": "hod_allowance",
            "special_allowance": "special_allowance",
            "allowance": "other_allowance",
            "consolidated_salary": "consolidated_salary",
            "salary_type": "salary_type",
            "pf": "provident_fund",
            "esi": "esic",
            "professional_tax": "profession_tax",
            "bus_charges": "bus",
            "staff_quarters": "accommodation",
            "tds": "tds",
            "local_mart_deduction": "localmart",
            "other_deductions": "other_deduction",
        }
        emp_update = {}
        for pay_key, emp_key in payroll_to_emp.items():
            if pay_key in body:
                emp_update[emp_key] = body[pay_key]
        if emp_update:
            emp_update["updated_at"] = datetime.now(timezone.utc).isoformat()
            emp_update["salary_updated_by"] = current_user.get("user_id")
            await db.employees.update_one(
                {"employee_id": existing["employee_id"]},
                {"$set": emp_update}
            )
            persisted_fields = list(emp_update.keys())
            await log_audit(
                current_user, "salary_master_update", "employee", existing["employee_id"],
                f"Payroll {payroll_id}: persisted {persisted_fields} to employee master (auto-apply next month)"
            )

    await log_audit(current_user, "update", "payroll", payroll_id,
                    f"Modified payroll record {payroll_id}: {list(body.keys())}"
                    + (f" | persisted-to-master: {persisted_fields}" if persisted_fields else ""))
    updated = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if updated is None:
        return {"message": "Payroll record updated", "persisted_to_master": persisted_fields}
    updated["_persisted_to_master"] = persisted_fields
    return updated



@router.post("/payroll/persist-to-master")
async def bulk_persist_to_master(entity_id: str, month: str, request: Request = None,
                                 current_user: dict = Depends(require_permission("payroll.edit"))):
    """Bulk version of the payroll edit dialog's "Also save to employee master" toggle.
    Takes the given month's payroll values for all (or selected) employees and writes them
    to the Employee Master so they auto-apply from next month onward.
    Prorated earnings (DA/HRA/CLA/allowances) are converted back to full-month values."""
    selected_ids = None
    if request is not None:
        try:
            body = await request.json()
            ids = body.get("employee_ids")
            if isinstance(ids, list) and ids:
                selected_ids = set(ids)
        except Exception:
            pass

    records = await db.payroll.find({"entity_id": entity_id, "month": month}, {"_id": 0}).to_list(2000)
    if selected_ids is not None:
        records = [p for p in records if p["employee_id"] in selected_ids]
    if not records:
        raise HTTPException(status_code=404, detail="No payroll records found for this selection.")

    updated = 0
    now_iso = datetime.now(timezone.utc).isoformat()
    for p in records:
        month_days = float(p.get("month_days") or _calendar_days_in_month(month))
        payable = float(p.get("payable_days") or 0)
        f = (month_days / payable) if payable > 0 else 1.0  # de-prorate factor

        emp_update = {
            "salary_type": p.get("salary_type") or "breakdown",
            # Deductions are stored un-prorated on the record — copy as-is
            "provident_fund": float(p.get("pf") or 0),
            "esic": float(p.get("esi") or 0),
            "profession_tax": float(p.get("professional_tax") or 0),
            "bus": float(p.get("bus_charges") or 0),
            "accommodation": float(p.get("staff_quarters") or 0),
            "tds": float(p.get("tds") or 0),
            "localmart": float(p.get("local_mart_deduction") or 0),
            "other_deduction": float(p.get("other_deductions") or 0),
        }
        if (p.get("salary_type") or "breakdown") == "consolidated":
            emp_update["consolidated_salary"] = float(p.get("consolidated_salary") or p.get("pay") or 0)
        else:
            emp_update.update({
                "basic_salary": float(p.get("pay") or 0),
                "agp": float(p.get("agp") or 0),
                "da": round(float(p.get("da") or 0) * f, 2),
                "hra": round(float(p.get("hra") or 0) * f, 2),
                "cla": round(float(p.get("cla") or 0) * f, 2),
                "hod_allowance": round(float(p.get("hod_allowance") or 0) * f, 2),
                "special_allowance": round(float(p.get("special_allowance") or 0) * f, 2),
                "other_allowance": round(float(p.get("allowance") or 0) * f, 2),
            })
        emp_update["updated_at"] = now_iso
        emp_update["salary_updated_by"] = current_user.get("user_id")
        r = await db.employees.update_one({"employee_id": p["employee_id"]}, {"$set": emp_update})
        updated += 1 if r.matched_count else 0

    await log_audit(current_user, "salary_master_update", "payroll", f"{entity_id}:{month}",
                    f"Bulk persisted {updated} employees' {month} payroll values to employee master")
    return {"updated": updated, "total_records": len(records),
            "message": f"Applied {month} payroll values to the employee master for {updated} employees. They will auto-apply from next month."}


@router.post("/payroll/generate-bulk")
async def generate_bulk_payroll(entity_id: str, month: str, category: Optional[str] = None,
                                include_descendants: bool = False,
                                request: Request = None,
                                current_user: dict = Depends(require_permission("payroll.generate"))):
    """Generate payroll for all active employees (and mid-month leavers) in an entity — and, when
    include_descendants is set, its sub-wings (e.g. CSE Diploma) too. Requires HR to have locked
    the month's attendance first. Optional JSON body { employee_ids: [...] } restricts to a selection."""
    from helpers.entity_tree import get_descendant_entity_ids
    from routes.monthly_approval import _build_snapshot, fetch_month_employees
    scope_ids = await get_descendant_entity_ids(entity_id) if include_descendants else [entity_id]

    approvals = await db.monthly_attendance_approvals.find(
        {"entity_id": {"$in": scope_ids}, "month": month, "locked": True}, {"_id": 0}
    ).to_list(200)
    if not approvals:
        raise HTTPException(
            status_code=412,
            detail=(
                f"Monthly attendance for {month} has not been approved by HR yet. "
                "Please go to Attendance → Monthly Approval and lock the month before generating payroll."
            ),
        )

    from routes.salary_revision import apply_due_revisions
    for ap in approvals:
        await apply_due_revisions(month, ap["entity_id"])

    snapshot_by_emp, approval_by_emp = {}, {}
    for ap in approvals:
        for e in ap.get("employees_snapshot", []):
            snapshot_by_emp[e.get("employee_id")] = e
            approval_by_emp[e.get("employee_id")] = ap

    # Include mid-month leavers (now inactive) who still earned part of this month.
    # Robust, format-tolerant fetch (handles DD-MM-YYYY / DD/MM/YYYY / datetime leaving dates).
    employees = await fetch_month_employees(scope_ids, month)

    # Belt-and-suspenders: anyone HR already approved in the locked Monthly Approval snapshot
    # MUST be paid, even if their live employee record can no longer be matched by the scope
    # query (e.g. an unparseable leaving date, or they were exited after the month was locked).
    present_ids = {e["employee_id"] for e in employees}
    missing_from_live = [eid for eid in snapshot_by_emp if eid and eid not in present_ids]
    if missing_from_live:
        extra = await db.employees.find(
            {"employee_id": {"$in": missing_from_live}}, {"_id": 0}
        ).to_list(5000)
        employees.extend(extra)
    if category:
        employees = [e for e in employees if (e.get("category") or "").strip().lower() == category.strip().lower()]
    # Optional explicit employee selection from JSON body
    selected_ids = None
    if request is not None:
        try:
            body = await request.json()
            ids = body.get("employee_ids")
            if isinstance(ids, list) and ids:
                selected_ids = set(ids)
        except Exception:
            pass
    if selected_ids is not None:
        employees = [e for e in employees if e["employee_id"] in selected_ids]
    if not employees:
        raise HTTPException(status_code=404, detail=f"No {category or ''} employees found for this selection".replace("  ", " "))

    generated = 0
    skipped = 0
    errors = []
    auto_added = []
    fresh_by_entity: dict = {}  # per-entity fresh attendance for staff missing from a locked lock

    for emp in employees:
        emp_id = emp["employee_id"]
        if await db.payroll.find_one({"employee_id": emp_id, "month": month}):
            skipped += 1
            continue

        snap = snapshot_by_emp.get(emp_id)
        ap = approval_by_emp.get(emp_id)
        if not snap:
            # Added / exit-dated / in a wing that wasn't locked — compute a fresh row for the
            # employee's OWN entity so they are still paid for their served days.
            eent = emp.get("entity_id")
            if eent not in fresh_by_entity:
                rows = await _build_snapshot(eent, month, 0)
                fresh_by_entity[eent] = {r["employee_id"]: r for r in rows}
            snap = fresh_by_entity[eent].get(emp_id)
            if not snap:
                errors.append(f"{full_name(emp) or emp_id}: no attendance data for {month}")
                continue
            auto_added.append(snap.get("employee_name") or full_name(emp) or emp_id)
            ap = None

        try:
            computed = await _compute_payroll_for_employee(
                emp,
                working_days=int(snap.get("working_days") or (ap or {}).get("working_days") or 0),
                present_days=float(snap.get("present_days") or 0),
                approved_leave_days=float(snap.get("approved_leave_days") or 0),
                late_marks=int(snap.get("late_marks") or 0),
                payable_days=float(snap["payable_days"]) if snap.get("payable_days") is not None else None,
                month=month,
            )

            # Skip employees with zero salary configured to avoid junk records
            if computed["gross_salary"] <= 0:
                skipped += 1
                continue

            payroll = PayrollRecord(
                employee_id=emp_id,
                entity_id=emp.get("entity_id") or entity_id,
                month=month,
                status="processed",
                processed_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                attendance_approval_id=(ap or {}).get("approval_id"),
                **computed,
            )
            payroll_dict = payroll.model_dump()
            payroll_dict["created_at"] = payroll_dict["created_at"].isoformat()
            await db.payroll.insert_one(payroll_dict)
            generated += 1
        except Exception as e:
            errors.append(f"{full_name(emp) or emp_id}: {str(e)}")

    return {"generated": generated, "skipped": skipped, "errors": errors,
            "auto_added": auto_added, "total_employees": len(employees)}


@router.get("/payroll/coverage")
async def payroll_coverage(entity_id: str, month: str, include_descendants: bool = True,
                           q: Optional[str] = None,
                           current_user: dict = Depends(get_current_user)):
    """Diagnostic: for the selected institute (and its wings) + month, show every employee the
    payroll run considers and WHY each will or won't generate. `q` also searches that name across
    the WHOLE organisation to locate staff sitting in a different wing/entity."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "finance", "finance_head",
                                        "institute_admin", "branch_admin", "principal"):
        raise HTTPException(status_code=403, detail="Not allowed")
    from helpers.entity_tree import get_descendant_entity_ids
    from routes.monthly_approval import _build_snapshot, fetch_month_employees
    ent_ids = await get_descendant_entity_ids(entity_id) if include_descendants else [entity_id]
    ent_docs = await db.entities.find({"entity_id": {"$in": ent_ids}},
                                      {"_id": 0, "entity_id": 1, "name": 1}).to_list(300)
    ent_name = {e["entity_id"]: e.get("name") for e in ent_docs}

    emps = await fetch_month_employees(ent_ids, month)

    snap_cache: dict = {}
    async def _snap(eid):
        if eid not in snap_cache:
            try:
                rows = await _build_snapshot(eid, month, 0)
                snap_cache[eid] = {r["employee_id"]: r for r in rows}
            except Exception:
                snap_cache[eid] = {}
        return snap_cache[eid]

    rows = []
    summary = {"will_generate": 0, "already_in_payroll": 0, "no_attendance": 0, "zero_salary": 0}
    for emp in emps:
        eid = emp.get("entity_id")
        srow = (await _snap(eid)).get(emp["employee_id"])
        has_pay = await db.payroll.find_one({"employee_id": emp["employee_id"], "month": month}, {"_id": 1}) is not None
        gross = None
        if has_pay:
            reason = "already in payroll"; summary["already_in_payroll"] += 1
        elif not srow:
            reason = "not in this month's attendance (0 days — check wing / leaving date)"; summary["no_attendance"] += 1
        else:
            try:
                computed = await _compute_payroll_for_employee(
                    emp, working_days=int(srow.get("working_days") or 0),
                    present_days=float(srow.get("present_days") or 0),
                    approved_leave_days=float(srow.get("approved_leave_days") or 0),
                    late_marks=int(srow.get("late_marks") or 0),
                    payable_days=float(srow["payable_days"]) if srow.get("payable_days") is not None else None,
                    month=month)
                gross = round(computed["gross_salary"], 2)
                if gross > 0:
                    reason = "ready — will generate"; summary["will_generate"] += 1
                else:
                    reason = "skipped — salary is 0 (no salary structure set)"; summary["zero_salary"] += 1
            except Exception as e:
                reason = f"error: {e}"
        rows.append({
            "employee_id": emp["employee_id"], "name": full_name(emp),
            "entity_id": eid, "entity_name": ent_name.get(eid, eid),
            "is_active": emp.get("is_active", True),
            "leaving_date": emp.get("date_of_leaving") or emp.get("exit_date"),
            "served_days": (srow or {}).get("served_days"),
            "gross": gross, "has_payroll": has_pay, "reason": reason,
        })
    rows.sort(key=lambda r: (r["has_payroll"], r["name"].lower()))

    name_hits = []
    if q:
        found = await db.employees.find(
            {"$or": [{"first_name": {"$regex": q, "$options": "i"}},
                     {"last_name": {"$regex": q, "$options": "i"}},
                     {"middle_name": {"$regex": q, "$options": "i"}}]},
            {"_id": 0}).to_list(50)
        for f in found:
            feid = f.get("entity_id")
            fname = ent_name.get(feid)
            if not fname:
                fdoc = await db.entities.find_one({"entity_id": feid}, {"_id": 0, "name": 1})
                fname = (fdoc or {}).get("name", feid)
            name_hits.append({
                "name": full_name(f), "employee_id": f.get("employee_id"),
                "entity_id": feid, "entity_name": fname,
                "is_active": f.get("is_active", True),
                "leaving_date": f.get("date_of_leaving") or f.get("exit_date"),
                "in_selected_scope": feid in ent_ids,
            })

    return {"entity_id": entity_id, "month": month, "scope_entities": ent_ids,
            "count": len(rows), "summary": summary, "employees": rows, "name_search": name_hits}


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
    
    filename = f"salary_slip_{full_name(employee).replace(' ', '_')}_{payroll['month']}.pdf"
    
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
        if not emp.get("payroll_visible"):
            return {"employee_id": employee_id, "history": [], "yearly_totals": {},
                    "message": "Salary not released yet by HR"}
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
        ['Name of Employee', full_name(employee)],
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
    
    filename = f"Form16_{full_name(employee).replace(' ', '_')}_{financial_year}.pdf"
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
        "employee_name": full_name(employee),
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
        "employee_name": full_name(employee),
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
    employee_ids: Optional[str] = None,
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
    _ids = [x for x in (employee_ids or "").split(",") if x.strip()]
    if _ids:
        query["employee_id"] = {"$in": _ids}
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(1000)
    
    # Get employee names
    employee_ids = list(set(p["employee_id"] for p in payrolls))
    employees = await db.employees.find({"employee_id": {"$in": employee_ids}}, {"_id": 0}).to_list(1000)
    emp_map = {e["employee_id"]: full_name(e) for e in employees}
    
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

@router.get("/payroll/statement/download")
async def download_sgi_salary_statement(
    entity_id: str,
    month: str,
    category: Optional[str] = None,  # e.g., "Teaching" / "Non-Teaching"
    departments: Optional[str] = None,  # comma-separated department names; omit for all
    employee_ids: Optional[str] = None,  # comma-separated selection; omit for all
    current_user: dict = Depends(get_current_user),
):
    """Download SGI monthly salary statement matching the manual Excel template exactly.

    30-column format + ESIC:
      Cols A-L: SR.NO, NAME, DESIG, PAY, AGP, GROSS_BASIC, DA, HRA, CLA, HOD_ALLOW, SPECIAL_ALLOW, GROSS_SALARY (monthly CTC)
      Cols M-U: PAYABLE_DAYS, BASIC, DA, HRA, CLA, HOD_ALLOW, SPECIAL_ALLOW, ARREARS, GROSS_SALARY (current-month earnings)
      Cols V-AH: PF, PT, ESIC, BUS, TDS, ADVANCE, STAFF_QTRS, ELECTRICITY, LOCAL_MART, TOTAL_DED, NET_PAY, SIGNATURE (deductions + summary)
    """
    role = (current_user.get("role") or "").lower()
    if role not in ("super_admin", "admin", "hr", "institute_admin", "branch_admin", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only HR / Admin / Finance can download the salary statement")

    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    payrolls = await db.payroll.find({"entity_id": entity_id, "month": month}, {"_id": 0}).sort("employee_id", 1).to_list(2000)
    if not payrolls:
        raise HTTPException(status_code=404, detail=f"No payroll records found for {month} in this institute.")

    emp_ids = [p["employee_id"] for p in payrolls]
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(len(emp_ids) + 10)
    emp_map = {e["employee_id"]: e for e in emps}

    # Category filter (Teaching / Non-Teaching)
    if category:
        payrolls = [p for p in payrolls if (emp_map.get(p["employee_id"], {}).get("category") or "").lower() == category.lower()]
        if not payrolls:
            raise HTTPException(status_code=404, detail=f"No {category} employees found for {month}.")

    # Department filter (one or many, e.g. after finalising payroll)
    if departments:
        wanted = {d.strip().lower() for d in departments.split(",") if d.strip()}
        if wanted:
            payrolls = [p for p in payrolls
                        if (emp_map.get(p["employee_id"], {}).get("department") or "").strip().lower() in wanted]
            if not payrolls:
                raise HTTPException(status_code=404,
                                    detail=f"No payroll records for {month} in the selected department(s).")

    # Explicit employee selection (checkboxes in the download dialog)
    if employee_ids:
        selected = {e.strip() for e in employee_ids.split(",") if e.strip()}
        if selected:
            payrolls = [p for p in payrolls if p["employee_id"] in selected]
            if not payrolls:
                raise HTTPException(status_code=404, detail="None of the selected employees have payroll records for this month.")

    # Order rows by the custom employee sequence (same order as the attendance view)
    payrolls.sort(key=lambda p: (
        emp_map.get(p["employee_id"], {}).get("display_order")
        if isinstance(emp_map.get(p["employee_id"], {}).get("display_order"), (int, float)) else 999999,
        (emp_map.get(p["employee_id"], {}).get("first_name") or "").lower(),
    ))

    # Build workbook manually via openpyxl so we get merged cells + styling exactly like the SGI template
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Salary Statement"

    # Style shortcuts
    thin = Side(border_style="thin", color="000000")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    bold = Font(name="Arial", size=10, bold=True)
    hdr_font = Font(name="Arial", size=11, bold=True)
    grey_fill = PatternFill(start_color="E8E8E8", end_color="E8E8E8", fill_type="solid")

    total_cols = 33
    last_col_letter = get_column_letter(total_cols)

    # === Header ===
    trust_name = "Sou. Sushila Danchand Ghodawat Charitable Trust's"
    institute_name = entity.get("name") or "Sanjay Ghodawat Institute"
    try:
        month_dt = datetime.strptime(month, "%Y-%m")
        month_label = month_dt.strftime("%B %Y").upper()
    except Exception:
        month_label = month
    cat_prefix = (category or "").upper() + " STAFF" if category else "STAFF"
    title = f"{cat_prefix} SALARY STATEMENT - {month_label}"

    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = trust_name
    ws["A1"].font = Font(name="Arial", size=12, bold=True)
    ws["A1"].alignment = center

    ws.merge_cells(f"A2:{last_col_letter}2")
    ws["A2"] = institute_name
    ws["A2"].font = Font(name="Arial", size=12, bold=True)
    ws["A2"].alignment = center

    ws.merge_cells(f"A3:{last_col_letter}3")
    ws["A3"] = title
    ws["A3"].font = Font(name="Arial", size=11, bold=True)
    ws["A3"].alignment = center

    # Determine monthly days from first payroll (all should match; use for the "MONTHLY DAYS" note)
    monthly_days = int(payrolls[0].get("month_days") or payrolls[0].get("working_days") or 30)
    ws["Q5"] = f"MONTHLY DAYS: {monthly_days}"
    ws["Q5"].font = bold
    ws["Q5"].alignment = center

    # === Header rows 6-7 (2-tier: super header + column header) ===
    # Row 6: super-headers
    ws.merge_cells("A6:C6"); ws["A6"] = ""
    ws.merge_cells("D6:L6"); ws["D6"] = "MONTHLY CTC"
    ws.merge_cells("M6:U6"); ws["M6"] = "EARNED THIS MONTH"
    ws.merge_cells("V6:AE6"); ws["V6"] = "DEDUCTIONS"
    ws.merge_cells("AF6:AH6"); ws["AF6"] = ""
    for cell_ref in ["D6", "M6", "V6"]:
        c = ws[cell_ref]
        c.font = hdr_font; c.alignment = center; c.fill = grey_fill; c.border = box

    # Row 7: exact column labels matching the manual template
    headers_row7 = [
        # A-L (12 cols)
        "SR. NO.", "NAME OF THE EMPLOYEE", "DESIGNATION",
        "PAY", "AGP", "GROSS BASIC",
        "D.A.", "H.R.A.", "C.L.A.", "H.O.D. ALLOWANCE", "SPECIAL ALLOWANCE", "GROSS SALARY",
        # M-U (9 cols)
        "PRESENT DAYS", "BASIC", "D.A.", "H.R.A.", "C.L.A.", "H.O.D. ALLOWANCE", "SPECIAL ALLOWANCE", "ARREARS", "GROSS SALARY",
        # V-AE (10 cols) — deductions
        "PROVIDENT FUND", "PROFESSION TAX", "ESIC", "BUS CHARGES", "TDS", "ADVANCE", "STAFF QUARTERS", "ELECTRICITY", "LOCAL MART DEDUCTION", "TOTAL DEDUCTION",
        # AF-AH (3 cols)
        "NET PAYABLE", "SIGNATURE", "",
    ]
    for idx, h in enumerate(headers_row7, start=1):
        c = ws.cell(row=7, column=idx, value=h)
        c.font = bold; c.alignment = center; c.fill = grey_fill; c.border = box

    # === Data rows ===
    data_start = 8
    _cla_cfg = await get_cla_cfg(entity_id)
    totals = {k: 0.0 for k in ["pay","agp","gross_basic","da","hra","cla","hod","special","gross_sal_ctc","basic","da2","hra2","cla2","hod2","special2","arrears","gross_sal_earned","pf","pt","esic","bus","tds","adv","sq","elec","lm","tot_ded","net"]}

    for i, p in enumerate(payrolls, start=1):
        emp = emp_map.get(p["employee_id"], {})
        row = data_start + i - 1
        name = full_name(emp) or emp.get("employee_id", "")
        desig = emp.get("designation", "")

        _ctc = _ctc_components(emp, _cla_cfg)
        pay = _ctc["pay"]; agp = _ctc["agp"]; gross_basic = _ctc["gross_basic"]
        da_ctc = _ctc["da"]; hra_ctc = _ctc["hra"]; cla_ctc = _ctc["cla"]
        hod_ctc = _ctc["hod"]; special_ctc = _ctc["special"]; gross_sal_ctc = _ctc["gross"]

        present = float(p.get("payable_days") or p.get("present_days") or 0)
        basic_earned = float(p.get("basic_salary") or 0)
        da_e = float(p.get("da") or 0)
        hra_e = float(p.get("hra") or 0)
        cla_e = float(p.get("cla") or 0)
        hod_e = float(p.get("hod_allowance") or 0)
        special_e = float(p.get("special_allowance") or p.get("allowance") or 0)
        arrears = float(p.get("arrears") or 0)
        gross_sal_earned = float(p.get("gross_salary") or 0)

        pf = float(p.get("pf") or 0)
        pt = float(p.get("professional_tax") or 0)
        esic = float(p.get("esi") or 0)
        bus = float(p.get("bus_charges") or 0)
        tds = float(p.get("tds") or 0)
        adv = float(p.get("advance") or 0)
        sq = float(p.get("staff_quarters") or 0)
        elec = float(p.get("electricity") or 0)
        lm = float(p.get("local_mart_deduction") or 0)
        tot_ded = float(p.get("total_deductions") or 0)
        net = float(p.get("net_salary") or 0)

        vals = [
            i, name, desig,
            pay, agp, gross_basic,
            da_ctc, hra_ctc, cla_ctc, hod_ctc, special_ctc, gross_sal_ctc,
            present,
            basic_earned, da_e, hra_e, cla_e, hod_e, special_e, arrears, gross_sal_earned,
            pf, pt, esic, bus, tds, adv, sq, elec, lm, tot_ded,
            net, "", "",
        ]
        for col, v in enumerate(vals, start=1):
            c = ws.cell(row=row, column=col, value=v if not isinstance(v, float) or v != 0 else v)
            c.border = box
            if col == 2:  # Name — left align
                c.alignment = left
                c.font = Font(name="Arial", size=9)
            elif col == 3:  # Designation
                c.alignment = left
                c.font = Font(name="Arial", size=9)
            else:
                c.alignment = center
                c.font = Font(name="Arial", size=9)
                if isinstance(v, (int, float)) and col >= 4 and col != 13:
                    c.number_format = "#,##0"

        # Update totals
        totals["pay"] += pay; totals["agp"] += agp; totals["gross_basic"] += gross_basic
        totals["da"] += da_ctc; totals["hra"] += hra_ctc; totals["cla"] += cla_ctc
        totals["hod"] += hod_ctc; totals["special"] += special_ctc; totals["gross_sal_ctc"] += gross_sal_ctc
        totals["basic"] += basic_earned; totals["da2"] += da_e; totals["hra2"] += hra_e
        totals["cla2"] += cla_e; totals["hod2"] += hod_e; totals["special2"] += special_e
        totals["arrears"] += arrears; totals["gross_sal_earned"] += gross_sal_earned
        totals["pf"] += pf; totals["pt"] += pt; totals["esic"] += esic; totals["bus"] += bus; totals["tds"] += tds
        totals["adv"] += adv; totals["sq"] += sq; totals["elec"] += elec; totals["lm"] += lm
        totals["tot_ded"] += tot_ded; totals["net"] += net

    # === Totals row ===
    total_row = data_start + len(payrolls)
    ws.cell(row=total_row, column=1, value="").border = box
    tot_label = ws.cell(row=total_row, column=2, value="TOTAL")
    tot_label.font = bold; tot_label.alignment = center; tot_label.fill = grey_fill; tot_label.border = box
    ws.cell(row=total_row, column=3, value="").border = box
    tot_vals = [
        totals["pay"], totals["agp"], totals["gross_basic"],
        totals["da"], totals["hra"], totals["cla"], totals["hod"], totals["special"], totals["gross_sal_ctc"],
        "",  # present days column — no total
        totals["basic"], totals["da2"], totals["hra2"], totals["cla2"], totals["hod2"], totals["special2"], totals["arrears"], totals["gross_sal_earned"],
        totals["pf"], totals["pt"], totals["esic"], totals["bus"], totals["tds"], totals["adv"], totals["sq"], totals["elec"], totals["lm"], totals["tot_ded"],
        totals["net"], "", "",
    ]
    for col, v in enumerate(tot_vals, start=4):
        c = ws.cell(row=total_row, column=col, value=v)
        c.font = bold; c.alignment = center; c.fill = grey_fill; c.border = box
        if isinstance(v, (int, float)):
            c.number_format = "#,##0"

    # === Column widths ===
    widths = {
        1: 5, 2: 30, 3: 22,  # SR NO, Name, Desig
        4: 9, 5: 8, 6: 10,   # Pay, AGP, Gross Basic
        7: 8, 8: 8, 9: 8, 10: 10, 11: 12, 12: 12,  # DA HRA CLA HOD Special Gross Sal
        13: 9,  # Present days
        14: 9, 15: 8, 16: 8, 17: 8, 18: 10, 19: 12, 20: 8, 21: 12,  # earnings (basic to gross_sal_earned)
        22: 10, 23: 10, 24: 8, 25: 8, 26: 8, 27: 8, 28: 11, 29: 10, 30: 12, 31: 11,  # deductions incl ESIC
        32: 11, 33: 12,  # net, signature
    }
    for col_num, w in widths.items():
        ws.column_dimensions[get_column_letter(col_num)].width = w

    # Row heights
    ws.row_dimensions[6].height = 22
    ws.row_dimensions[7].height = 45

    # Freeze panes below the header
    ws.freeze_panes = "A8"

    # Landscape + fit to page
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    await log_audit(
        current_user, "download", "payroll_statement", None,
        f"Downloaded SGI salary statement — {entity_id} / {month} / {category or 'ALL'} — {len(payrolls)} employees"
    )

    safe_cat = (category or "ALL").replace(" ", "_")
    filename = f"salary_statement_{safe_cat}_{month}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/payroll/reports/download")
async def download_payroll_report(
    entity_id: Optional[str] = None,
    month: Optional[str] = None,
    report_type: str = "summary",
    employee_ids: Optional[str] = None,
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
    _ids = [x for x in (employee_ids or "").split(",") if x.strip()]
    if _ids:
        query["employee_id"] = {"$in": _ids}
    
    payrolls = await db.payroll.find(query, {"_id": 0}).to_list(1000)
    
    # Get employee and entity info
    employee_ids = list(set(p["employee_id"] for p in payrolls))
    employees = await db.employees.find({"employee_id": {"$in": employee_ids}}, {"_id": 0}).to_list(1000)
    emp_map = {e["employee_id"]: full_name(e) for e in employees}
    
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
            full_name(emp),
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
            "employee_id": e["employee_id"], "name": full_name(e),
            "email": e.get("email", ""), "phone": e.get("phone", ""),
            "department": e.get("department", ""), "designation": e.get("designation", ""),
            "date_of_joining": e.get("date_of_joining", ""), "category": e.get("category", ""),
            "qualification": e.get("highest_qualification", ""), "experience": e.get("experience_years", 0)
        } for e in employees]}
    
    elif report_type == "bank_details":
        return {"report_type": "bank_details", "data": [{
            "employee_id": e["employee_id"], "name": full_name(e),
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
        emp_map = {e["employee_id"]: full_name(e) for e in employees}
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
            writer.writerow([e["employee_id"], full_name(e), e.get("email",""), e.get("phone",""), e.get("department",""), e.get("designation",""), e.get("date_of_joining",""), e.get("category",""), e.get("highest_qualification",""), e.get("experience_years",0)])
    elif report_type == "bank_details":
        writer.writerow(["ID", "Name", "Bank", "Account", "IFSC", "PAN", "Basic Salary"])
        for e in employees:
            writer.writerow([e["employee_id"], full_name(e), e.get("bank_name","N/A"), e.get("bank_account","N/A"), e.get("ifsc_code","N/A"), e.get("pan_number","N/A"), e.get("basic_salary",0)])
    elif report_type == "monthly_salary":
        if not month:
            month = datetime.now(timezone.utc).strftime("%Y-%m")
        pay_query = {"month": month}
        if entity_id:
            pay_query["entity_id"] = entity_id
        payrolls = await db.payroll.find(pay_query, {"_id": 0}).to_list(1000)
        emp_map = {e["employee_id"]: full_name(e) for e in employees}
        writer.writerow(["ID", "Name", "Basic", "Gross", "PF", "TDS", "Total Deductions", "Net Salary", "Status"])
        for p in payrolls:
            writer.writerow([p["employee_id"], emp_map.get(p["employee_id"],"Unknown"), p.get("basic_salary",0), p.get("gross_salary",0), p.get("pf",0), p.get("tds",0), p.get("total_deductions",0), p.get("net_salary",0), p.get("status","")])
    
    output.seek(0)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={report_type}_{month or 'all'}.csv"})


@router.delete("/payroll/bulk/clear")
async def bulk_delete_payroll(entity_id: str, month: str,
                              include_descendants: bool = False,
                              current_user: dict = Depends(get_current_user)):
    """Delete ALL generated payroll for an entity + month (HR/Admin/Finance only).

    Blocked once the salary sheet is locked — HR must unlock it first. Lets HR wipe a
    month's generated payroll in one click so they can re-generate after corrections.
    """
    if current_user.get("role") not in ("super_admin", "admin", "hr", "finance", "finance_head"):
        raise HTTPException(status_code=403, detail="Only HR/Admin/Finance can delete payroll records")
    if not entity_id or not month:
        raise HTTPException(status_code=400, detail="entity_id and month are required")
    lock = await db.payroll_sheet_locks.find_one(
        {"entity_id": entity_id, "month": month, "locked": True}, {"_id": 0})
    if lock:
        raise HTTPException(
            status_code=409,
            detail=f"The {month} salary sheet is locked. Unlock it before deleting all payroll.")
    q: dict = {"month": month}
    if include_descendants:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(entity_id)}
    else:
        q["entity_id"] = entity_id
    res = await db.payroll.delete_many(q)
    await log_audit(current_user, "bulk_delete", "payroll", f"{entity_id}:{month}",
                    f"Bulk-deleted {res.deleted_count} payroll record(s) for {entity_id} {month}")
    return {"message": f"Deleted {res.deleted_count} payroll record(s) for {month}",
            "deleted": res.deleted_count}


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
    ).to_list(200)
    att_summary = {
        "working_days": len({a.get("date") for a in attendance}) if attendance else payroll.get("working_days", 26),
        "present_days": len({a.get("date") for a in attendance if a.get("status") == "present"}),
        "late_marks": len({a.get("date") for a in attendance if a.get("late_mark")}),
        "half_days": len({a.get("date") for a in attendance if a.get("status") == "half-day"}),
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
            "name": full_name(emp) or emp.get("name"),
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


# ==================== PAYROLL REVIEW SHEET (on-screen statement) & SHEET LOCK ====================

def _ctc_components(emp: dict, cla_cfg: Optional[dict] = None) -> dict:
    """Monthly CTC block from master data (DA%-aware; CLA per institute config)."""
    if (emp.get("salary_type") or "breakdown") == "consolidated":
        cons = float(emp.get("consolidated_salary") or emp.get("gross_salary") or 0)
        return {"pay": cons, "agp": 0, "gross_basic": cons, "da": 0, "hra": 0,
                "cla": 0, "hod": 0, "special": 0, "gross": cons}
    pay_v = float(emp.get("basic_salary") or 0)
    agp = float(emp.get("agp") or 0)
    gross_basic = pay_v + agp
    da_pct = float(emp.get("da_percentage") or 0)
    if da_pct > 0:
        da = round(gross_basic * da_pct / 100.0, 2)
        _entered_hra = float(emp.get("hra") or 0)
        hra = _entered_hra if _entered_hra > 0 else round(gross_basic * 0.10, 2)
    else:
        da = float(emp.get("da") or 0)
        hra = float(emp.get("hra") or 0)
    cla = _cla_amount(emp, cla_cfg)
    hod = float(emp.get("hod_allowance") or 0)
    special = float(emp.get("special_allowance") or emp.get("other_allowance") or 0)
    return {"pay": pay_v, "agp": agp, "gross_basic": gross_basic, "da": da, "hra": hra,
            "cla": cla, "hod": hod, "special": special,
            "gross": round(gross_basic + da + hra + cla + hod + special, 2)}


@router.get("/payroll/review-sheet")
async def get_payroll_review_sheet(entity_id: str, month: str,
                                   department: Optional[str] = None,
                                   designation: Optional[str] = None,
                                   current_user: dict = Depends(require_permission("payroll.view"))):
    """Full salary-statement data as JSON for on-screen review before locking/downloading."""
    if not await check_permission(current_user, "payroll.view_all"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can view the full payroll sheet")
    payrolls = await db.payroll.find({"entity_id": entity_id, "month": month}, {"_id": 0}).to_list(2000)
    emp_ids = [p["employee_id"] for p in payrolls]
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(len(emp_ids) + 5)
    emp_map = {e["employee_id"]: e for e in emps}

    # Staff claimed by a locked Excel template are shown under their template sheet, not here.
    from helpers.excel_payroll import covered_employee_ids
    _covered = await covered_employee_ids(emps)
    if _covered:
        payrolls = [p for p in payrolls if p["employee_id"] not in _covered]
    payrolls.sort(key=lambda p: (
        emp_map.get(p["employee_id"], {}).get("display_order") if emp_map.get(p["employee_id"], {}).get("display_order") is not None else 10 ** 9,
        p["employee_id"]))

    departments = sorted({emp_map.get(p["employee_id"], {}).get("department") or "" for p in payrolls} - {""})
    designations = sorted({emp_map.get(p["employee_id"], {}).get("designation") or "" for p in payrolls} - {""})

    keys = ["pay", "agp", "gross_basic", "da", "hra", "cla", "hod", "special", "gross_ctc",
            "basic_e", "da_e", "hra_e", "cla_e", "hod_e", "special_e", "arrears", "gross_e",
            "pf", "pt", "esic", "bus", "tds", "advance", "sq", "elec", "lm", "tot_ded", "net"]
    totals = {k: 0.0 for k in keys}
    rows = []
    _cla_cfg = await get_cla_cfg(entity_id)
    for p in payrolls:
        emp = emp_map.get(p["employee_id"], {})
        if department and (emp.get("department") or "") != department:
            continue
        if designation and (emp.get("designation") or "") != designation:
            continue
        ctc = _ctc_components(emp, _cla_cfg)
        name = full_name(emp) or p["employee_id"]
        row = {
            "payroll_id": p.get("payroll_id"), "employee_id": p["employee_id"],
            "name": name, "designation": emp.get("designation", ""), "department": emp.get("department", ""),
            "status": p.get("status"),
            **{f"ctc_{k}": v for k, v in ctc.items()},
            "present_days": float(p.get("payable_days") or p.get("present_days") or 0),
            "basic_e": float(p.get("basic_salary") or 0),
            "da_e": float(p.get("da") or 0), "hra_e": float(p.get("hra") or 0), "cla_e": float(p.get("cla") or 0),
            "hod_e": float(p.get("hod_allowance") or 0),
            "special_e": float(p.get("special_allowance") or p.get("allowance") or 0),
            "arrears": float(p.get("arrears") or 0),
            "gross_e": float(p.get("gross_salary") or 0),
            "pf": float(p.get("pf") or 0), "pt": float(p.get("professional_tax") or 0),
            "esic": float(p.get("esi") or 0), "bus": float(p.get("bus_charges") or 0),
            "tds": float(p.get("tds") or 0), "advance": float(p.get("advance") or 0),
            "sq": float(p.get("staff_quarters") or 0), "elec": float(p.get("electricity") or 0),
            "lm": float(p.get("local_mart_deduction") or 0),
            "tot_ded": float(p.get("total_deductions") or 0),
            "net": float(p.get("net_salary") or 0),
        }
        rows.append(row)
        totals["pay"] += ctc["pay"]; totals["agp"] += ctc["agp"]; totals["gross_basic"] += ctc["gross_basic"]
        totals["da"] += ctc["da"]; totals["hra"] += ctc["hra"]; totals["cla"] += ctc["cla"]
        totals["hod"] += ctc["hod"]; totals["special"] += ctc["special"]; totals["gross_ctc"] += ctc["gross"]
        for k in ("basic_e", "da_e", "hra_e", "cla_e", "hod_e", "special_e", "arrears", "gross_e",
                  "pf", "pt", "esic", "bus", "tds", "advance", "sq", "elec", "lm", "tot_ded", "net"):
            totals[k] += row[k]

    lock = await db.payroll_sheet_locks.find_one({"entity_id": entity_id, "month": month}, {"_id": 0})
    return {"rows": rows, "totals": {k: round(v, 2) for k, v in totals.items()},
            "departments": departments, "designations": designations,
            "count": len(rows), "lock": lock or {"locked": False}}


@router.get("/payroll/sheet-lock")
async def get_payroll_sheet_lock(entity_id: str, month: str,
                                 current_user: dict = Depends(require_permission("payroll.view"))):
    if not await check_permission(current_user, "payroll.view_all"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can view the payroll sheet lock")
    doc = await db.payroll_sheet_locks.find_one({"entity_id": entity_id, "month": month}, {"_id": 0})
    return doc or {"entity_id": entity_id, "month": month, "locked": False}


@router.post("/payroll/sheet-lock")
async def set_payroll_sheet_lock(request: Request,
                                 current_user: dict = Depends(require_permission("payroll.process"))):
    """HR locks the reviewed sheet; downloads unlock after this. action: lock|unlock."""
    body = await request.json()
    entity_id, month = body.get("entity_id"), body.get("month")
    action = (body.get("action") or "lock").lower()
    if not entity_id or not month:
        raise HTTPException(status_code=400, detail="entity_id and month are required")
    if action == "unlock" and current_user.get("role") not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR/Admin can unlock a payroll sheet")
    await db.payroll_sheet_locks.update_one(
        {"entity_id": entity_id, "month": month},
        {"$set": {"entity_id": entity_id, "month": month, "locked": action == "lock",
                  "locked_by": current_user.get("user_id"), "locked_by_name": current_user.get("name"),
                  "locked_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"message": f"Payroll sheet {'LOCKED' if action == 'lock' else 'unlocked'} for {month}",
            "locked": action == "lock"}


@router.get("/payroll/visibility")
async def get_payroll_visibility(entity_id: Optional[str] = None,
                                 current_user: dict = Depends(get_current_user)):
    """HR/Admin: list employees with their salary-visibility flag."""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "branch_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    q: dict = {"is_active": {"$ne": False}}
    scope_entity = entity_id
    if role != "super_admin" and current_user.get("entity_id"):
        scope_entity = entity_id or current_user["entity_id"]
    if scope_entity:
        from helpers.entity_tree import get_descendant_entity_ids
        q["entity_id"] = {"$in": await get_descendant_entity_ids(scope_entity)}
    employees = await db.employees.find(
        q, {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
            "department": 1, "designation": 1, "payroll_visible": 1, "display_order": 1}).to_list(5000)
    employees.sort(key=lambda e: (
        e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
        (e.get("first_name") or "").lower()))
    return [{"employee_id": e["employee_id"],
             "employee_name": full_name(e),
             "department": e.get("department"), "designation": e.get("designation"),
             "payroll_visible": bool(e.get("payroll_visible"))} for e in employees]


@router.post("/payroll/visibility")
async def set_payroll_visibility(body: dict, current_user: dict = Depends(get_current_user)):
    """HR/Admin: release (show) or hide salary in employee logins.
    Body: {"employee_ids": [...], "visible": true/false}"""
    role = current_user.get("role")
    if role not in ["hr", "admin", "super_admin", "branch_admin"]:
        raise HTTPException(status_code=403, detail="Access denied")
    employee_ids = body.get("employee_ids") or []
    visible = bool(body.get("visible"))
    if not employee_ids:
        raise HTTPException(status_code=400, detail="employee_ids is required")
    r = await db.employees.update_many(
        {"employee_id": {"$in": employee_ids}}, {"$set": {"payroll_visible": visible}})
    await log_audit(current_user, "update", "payroll_visibility", "bulk",
                    f"Salary {'RELEASED (visible)' if visible else 'HIDDEN'} in employee login for {r.modified_count}/{len(employee_ids)} employees")
    return {"updated": r.modified_count, "visible": visible,
            "message": f"Salary now {'visible' if visible else 'hidden'} for {r.modified_count} employee(s)"}

