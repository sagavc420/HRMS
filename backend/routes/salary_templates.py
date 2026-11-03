"""Salary-sheet templates: define per-appointment-type column layouts (heads) and
per-employee amounts for fixed/manual heads. Generation lives in routes/salary_reports.py.
"""
import uuid
import logging
import calendar
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.names import full_name
from helpers.entity_tree import get_descendant_entity_ids
from helpers.salary_templates import FIELD_CATALOG, FORMULA_BASES, FIELD_KEYS, head_value, visible_heads, field_values

logger = logging.getLogger(__name__)
router = APIRouter()

MANAGE_ROLES = ("super_admin", "admin", "hr", "institute_admin", "branch_admin", "finance", "finance_head")


def _require_manage(current_user: dict):
    if (current_user.get("role") or "").lower() not in MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Finance can manage salary templates")


class SalaryHead(BaseModel):
    head_id: Optional[str] = None
    label: str
    bucket: str = "earning"          # earning | deduction | info
    source_type: str = "fixed"       # field | formula | fixed | manual | none
    field_key: Optional[str] = None
    formula_base: Optional[str] = None
    formula_percent: Optional[float] = None
    default_amount: float = 0
    prorate: bool = False
    order: int = 0


class SalaryTemplateIn(BaseModel):
    name: str
    description: Optional[str] = ""
    entity_ids: List[str] = []        # institutes/branches this template applies to ([] = all)
    appointment_types: List[str] = []
    heads: List[SalaryHead] = []
    is_active: bool = True
    locked: bool = False              # finalised → drives payroll generation


class EmployeeHeadValues(BaseModel):
    # { employee_id: { head_id: amount } }
    values: dict


class PreviewIn(BaseModel):
    heads: List[SalaryHead] = []
    employee_ids: List[str] = []       # preview against these REAL staff (their master salary)
    template_id: Optional[str] = None  # pull saved per-employee amounts when previewing a saved sheet
    month: Optional[str] = None        # YYYY-MM — drives month days (default 31)


def _month_days(month: Optional[str]) -> float:
    try:
        if month and len(month) >= 7:
            return float(calendar.monthrange(int(month[:4]), int(month[5:7]))[1])
    except (ValueError, TypeError):
        pass
    return 31.0


def _synth_payroll(emp: dict, month: Optional[str], cla_cfg: Optional[dict] = None):
    """A full-month (un-prorated) payroll-like record from an employee's master salary,
    so a template preview shows that staff member's REAL figures flowing through each column."""
    from routes.payroll import _ctc_components
    from helpers.salary_master import compute_master_salary
    ms = compute_master_salary(emp, month, cla_cfg)
    ctc = _ctc_components(emp, cla_cfg)
    md = _month_days(month)
    p = {
        "payable_days": md, "present_days": md, "month_days": md,
        "basic_salary": float(emp.get("basic_salary") or 0),
        "agp": float(emp.get("agp") or 0),
        "da": ms["da_amount"], "hra": ms["hra_amount"], "cla": ms["cla_amount"],
        "hod_allowance": float(emp.get("hod_allowance") or 0),
        "special_allowance": ctc.get("special", 0), "arrears": 0.0,
        "gross_salary": ms["gross_salary"],
        "pf": ms["pf_amount"], "professional_tax": ms["profession_tax_amount"], "esi": ms["esic_amount"],
        "bus_charges": float(emp.get("bus") or 0), "tds": float(emp.get("tds") or 0),
        "advance": float(emp.get("advance") or 0),
        "staff_quarters": float(emp.get("accommodation") or emp.get("staff_quarters") or 0),
        "electricity": float(emp.get("electricity") or 0),
        "local_mart_deduction": float(emp.get("localmart") or 0),
        "total_deductions": ms["total_deductions"], "net_salary": ms["net_salary"],
    }
    return p, ctc, md


async def _scope_employee_query(current_user: dict, extra: Optional[dict] = None) -> dict:
    q = dict(extra or {})
    role = (current_user.get("role") or "").lower()
    if role != "super_admin" and current_user.get("entity_id"):
        q["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    return q


_DEMO_PROFILES = [
    {"_name": "Ramesh S. Kulkarni", "_desig": "Assistant Professor", "present_days": 31,
     "basic": 42000, "agp": 7000, "da": 38000, "hra": 4000, "cla": 800, "hod_allowance": 0,
     "special_allowance": 2000, "arrears": 0, "pf": 1800, "professional_tax": 200, "esic": 0,
     "tds": 2500, "advance": 0, "electricity": 150, "local_mart": 100, "bus_charges": 500, "staff_quarters": 0},
    {"_name": "Sunita A. Patil", "_desig": "Lab Assistant", "present_days": 29,
     "basic": 18000, "agp": 0, "da": 14000, "hra": 2000, "cla": 0, "hod_allowance": 0,
     "special_allowance": 1000, "arrears": 0, "pf": 1800, "professional_tax": 200, "esic": 455,
     "tds": 0, "advance": 1000, "electricity": 100, "local_mart": 50, "bus_charges": 300, "staff_quarters": 0},
    {"_name": "Imran K. Shaikh", "_desig": "Clerk", "present_days": 31,
     "basic": 10000, "agp": 0, "da": 0, "hra": 2000, "cla": 0, "hod_allowance": 0,
     "special_allowance": 2000, "arrears": 0, "pf": 0, "professional_tax": 200, "esic": 325,
     "tds": 0, "advance": 0, "electricity": 0, "local_mart": 0, "bus_charges": 150, "staff_quarters": 0},
]


@router.post("/salary-templates/preview")
async def preview_template(body: PreviewIn, current_user: dict = Depends(get_current_user)):
    """Render a template so HR can see the sheet before saving/locking. Accepts the heads
    directly, so it previews the in-progress (unsaved) builder too. When employee_ids are
    given, the rows use those REAL staff members' master salary; otherwise 3 demo staff."""
    _require_manage(current_user)
    heads = [h for h in _clean_heads(body.heads) if h["source_type"] != "none"]
    columns = [{"head_id": h["head_id"], "label": h["label"], "bucket": h["bucket"]} for h in heads]

    if body.employee_ids:
        q = await _scope_employee_query(current_user, {"employee_id": {"$in": body.employee_ids[:25]}})
        emps = await db.employees.find(q, {"_id": 0}).to_list(30)
        emp_map = {e["employee_id"]: e for e in emps}
        rows = []
        from routes.payroll import get_cla_cfg
        for eid in body.employee_ids[:25]:
            emp = emp_map.get(eid)
            if not emp:
                continue
            p, ctc, md2 = _synth_payroll(emp, body.month, await get_cla_cfg(emp.get("entity_id")))
            fv = field_values(emp, p, ctc, md2)
            overrides = {}
            if body.template_id:
                overrides = (emp.get("salary_head_values") or {}).get(body.template_id, {})
            values = {h["head_id"]: head_value(h, fv, overrides, md2) for h in heads}
            rows.append({"name": full_name(emp), "designation": emp.get("designation", ""), "values": values})
        return {"columns": columns, "rows": rows, "source": "employees"}

    md = 31.0
    rows = []
    for i, d in enumerate(_DEMO_PROFILES):
        fv = {k: 0.0 for k in FIELD_KEYS}
        fv.update({k: float(v) for k, v in d.items() if not k.startswith("_")})
        fv["monthly_days"] = md
        fv["basic_da"] = fv["basic"] + fv["da"]
        fv["ctc_basic"] = fv["basic"]
        fv["ctc_da"] = fv["da"]
        fv["ctc_hra"] = fv["hra"]
        fv["ctc_gross_basic"] = fv["basic"] + fv["agp"]
        fv["gross_earned"] = (fv["basic"] + fv["agp"] + fv["da"] + fv["hra"] + fv["cla"]
                              + fv["hod_allowance"] + fv["special_allowance"] + fv["arrears"])
        fv["ctc_gross"] = fv["gross_earned"]
        overrides = {}
        for h in heads:
            if h["source_type"] in ("fixed", "manual") and not float(h.get("default_amount") or 0):
                overrides[h["head_id"]] = ([1500, 1200, 900][i] if h["bucket"] == "earning"
                                           else [300, 250, 200][i])
        values = {h["head_id"]: head_value(h, fv, overrides, md) for h in heads}
        rows.append({"name": d["_name"], "designation": d["_desig"], "values": values})
    return {"columns": columns, "rows": rows, "source": "demo"}


@router.get("/salary-templates/sample-employees")
async def sample_employees(q: Optional[str] = None, entity_id: Optional[str] = None,
                           appointment_type: Optional[str] = None,
                           current_user: dict = Depends(get_current_user)):
    """Searchable, scoped staff list used by the builder/preview 'use a real employee' picker."""
    _require_manage(current_user)
    role = (current_user.get("role") or "").lower()
    target = entity_id if role == "super_admin" else (entity_id or current_user.get("entity_id"))
    query = {"is_active": True}
    if target:
        query["entity_id"] = {"$in": await get_descendant_entity_ids(target)}
    if appointment_type and appointment_type.strip():
        query["appointment_type"] = appointment_type.strip()
    emps = await db.employees.find(query, {
        "_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1, "last_name": 1,
        "designation": 1, "department": 1, "appointment_type": 1, "entity_id": 1, "display_order": 1,
    }).to_list(5000)
    if q and q.strip():
        ql = q.strip().lower()
        emps = [e for e in emps if ql in (full_name(e) or "").lower()
                or ql in (e.get("designation") or "").lower()
                or ql in (e.get("employee_id") or "").lower()]
    emps.sort(key=lambda e: (e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 1e9,
                             (e.get("first_name") or "").lower()))
    return [{"employee_id": e["employee_id"], "name": full_name(e),
             "designation": e.get("designation", ""), "department": e.get("department", ""),
             "appointment_type": e.get("appointment_type", "")} for e in emps[:50]]


@router.get("/salary-templates/employee-fv")
async def employee_field_values(employee_id: str, month: Optional[str] = None,
                                current_user: dict = Depends(get_current_user)):
    """One employee's real, full-month field values — drives the builder's LIVE per-column
    figures so HR sees how the template reads that staff member's salary while editing."""
    _require_manage(current_user)
    q = await _scope_employee_query(current_user, {"employee_id": employee_id})
    emp = await db.employees.find_one(q, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found or outside your scope")
    from routes.payroll import get_cla_cfg
    p, ctc, md = _synth_payroll(emp, month, await get_cla_cfg(emp.get("entity_id")))
    return {"employee_id": employee_id, "name": full_name(emp),
            "designation": emp.get("designation", ""),
            "appointment_type": emp.get("appointment_type", ""),
            "fv": field_values(emp, p, ctc, md)}


def _clean_heads(heads: List[SalaryHead]) -> list:
    out = []
    for i, h in enumerate(heads):
        d = h.dict()
        d["head_id"] = d.get("head_id") or f"head_{uuid.uuid4().hex[:8]}"
        d["order"] = i
        if d["bucket"] not in ("earning", "deduction", "info"):
            d["bucket"] = "earning"
        if d["source_type"] not in ("field", "formula", "fixed", "manual", "none"):
            d["source_type"] = "fixed"
        if d["source_type"] == "field" and d.get("field_key") not in FIELD_KEYS:
            raise HTTPException(status_code=400, detail=f"Unknown field '{d.get('field_key')}' in head '{d['label']}'")
        out.append(d)
    return out


@router.get("/salary-templates/meta")
async def template_meta(current_user: dict = Depends(get_current_user)):
    """Catalog for the builder: available fields, formula bases, appointment types, institutes."""
    _require_manage(current_user)
    raw = await db.employees.distinct("appointment_type")
    seen = {}
    for a in raw:
        if a and str(a).strip():
            k = str(a).strip().lower()
            seen.setdefault(k, str(a).strip())
    appts = sorted(seen.values(), key=lambda s: s.lower())
    role = (current_user.get("role") or "").lower()
    eq = {}
    if role != "super_admin" and current_user.get("entity_id"):
        eq["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    ents = await db.entities.find(eq, {"_id": 0, "entity_id": 1, "name": 1}).sort("name", 1).to_list(2000)
    return {"fields": FIELD_CATALOG, "formula_bases": FORMULA_BASES, "appointment_types": appts,
            "entities": [{"entity_id": e["entity_id"], "name": e.get("name") or e["entity_id"]} for e in ents]}


@router.get("/salary-templates")
async def list_templates(current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    rows = await db.salary_templates.find({}, {"_id": 0}).sort("name", 1).to_list(500)
    return rows


@router.post("/salary-templates")
async def create_template(body: SalaryTemplateIn, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    doc = {
        "template_id": f"tmpl_{uuid.uuid4().hex[:8]}",
        "name": body.name.strip(),
        "description": (body.description or "").strip(),
        "entity_ids": [e for e in (body.entity_ids or []) if e and e.strip()],
        "appointment_types": [a.strip() for a in body.appointment_types if a and a.strip()],
        "heads": _clean_heads(body.heads),
        "is_active": body.is_active,
        "locked": bool(body.locked),
        "created_by": current_user.get("name"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.salary_templates.insert_one(doc)
    await log_audit(current_user, "create", "salary_template", doc["template_id"],
                    f"Created salary template '{doc['name']}' ({len(doc['heads'])} heads)")
    doc.pop("_id", None)
    return doc


@router.put("/salary-templates/{template_id}")
async def update_template(template_id: str, body: SalaryTemplateIn,
                          current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    existing = await db.salary_templates.find_one({"template_id": template_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Template not found")
    update = {
        "name": body.name.strip(),
        "description": (body.description or "").strip(),
        "entity_ids": [e for e in (body.entity_ids or []) if e and e.strip()],
        "appointment_types": [a.strip() for a in body.appointment_types if a and a.strip()],
        "heads": _clean_heads(body.heads),
        "is_active": body.is_active,
        "locked": bool(body.locked),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.salary_templates.update_one({"template_id": template_id}, {"$set": update})
    await log_audit(current_user, "update", "salary_template", template_id,
                    f"Updated salary template '{update['name']}'")
    doc = await db.salary_templates.find_one({"template_id": template_id}, {"_id": 0})
    return doc


@router.post("/salary-templates/{template_id}/lock")
async def lock_template(template_id: str, current_user: dict = Depends(get_current_user)):
    """Finalise & lock — the template becomes the official structure payroll generates from."""
    _require_manage(current_user)
    res = await db.salary_templates.update_one(
        {"template_id": template_id},
        {"$set": {"locked": True, "updated_at": datetime.now(timezone.utc).isoformat()}})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Template not found")
    await log_audit(current_user, "lock", "salary_template", template_id, "Finalised & locked salary template")
    return {"message": "Template finalised & locked — it now drives payroll generation"}


@router.post("/salary-templates/{template_id}/unlock")
async def unlock_template(template_id: str, current_user: dict = Depends(get_current_user)):
    """Unlock to edit again. While unlocked (draft) it is NOT used for payroll generation."""
    _require_manage(current_user)
    res = await db.salary_templates.update_one(
        {"template_id": template_id},
        {"$set": {"locked": False, "updated_at": datetime.now(timezone.utc).isoformat()}})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Template not found")
    await log_audit(current_user, "unlock", "salary_template", template_id, "Unlocked salary template for editing")
    return {"message": "Template unlocked — edit freely, then Finalize & Lock again"}


@router.delete("/salary-templates/{template_id}")
async def delete_template(template_id: str, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    res = await db.salary_templates.delete_one({"template_id": template_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Template not found")
    # Drop any per-employee amounts saved under this template so no orphans remain.
    await db.employees.update_many(
        {f"salary_head_values.{template_id}": {"$exists": True}},
        {"$unset": {f"salary_head_values.{template_id}": ""}})
    await log_audit(current_user, "delete", "salary_template", template_id, "Deleted salary template")
    return {"message": "Template deleted"}


@router.get("/salary-templates/{template_id}/employees")
async def template_employees(template_id: str, entity_id: Optional[str] = None,
                             include_descendants: bool = True,
                             current_user: dict = Depends(get_current_user)):
    """Staff whose appointment type maps to this template, with their saved per-head
    amounts — used by the 'Per-employee amounts' grid for fixed/manual heads."""
    _require_manage(current_user)
    tmpl = await db.salary_templates.find_one({"template_id": template_id}, {"_id": 0})
    if not tmpl:
        raise HTTPException(status_code=404, detail="Template not found")
    appts = {a.strip().lower() for a in (tmpl.get("appointment_types") or [])}
    tmpl_ents = [e for e in (tmpl.get("entity_ids") or []) if e]
    q = {"is_active": True}
    role = (current_user.get("role") or "").lower()
    target = entity_id if role == "super_admin" else (entity_id or current_user.get("entity_id"))
    if target:
        q["entity_id"] = {"$in": await get_descendant_entity_ids(target)} if include_descendants else target
    emps = await db.employees.find(q, {"_id": 0}).to_list(5000)
    if tmpl_ents:
        allowed_ents = set()
        for e in tmpl_ents:
            allowed_ents |= set(await get_descendant_entity_ids(e))
        emps = [e for e in emps if e.get("entity_id") in allowed_ents]
    if appts:
        emps = [e for e in emps if (e.get("appointment_type") or "").strip().lower() in appts]
    emps.sort(key=lambda e: (e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 1e9,
                             (e.get("first_name") or "").lower()))
    manual_heads = [h for h in tmpl.get("heads", []) if h.get("source_type") in ("fixed", "manual")]
    return {
        "template": {"template_id": template_id, "name": tmpl.get("name")},
        "heads": [{"head_id": h["head_id"], "label": h["label"], "bucket": h["bucket"],
                   "default_amount": h.get("default_amount", 0)} for h in manual_heads],
        "employees": [{
            "employee_id": e["employee_id"], "name": full_name(e), "designation": e.get("designation", ""),
            "department": e.get("department", ""),
            "values": (e.get("salary_head_values") or {}).get(template_id, {}),
        } for e in emps],
    }


@router.put("/salary-templates/{template_id}/employee-values")
async def save_employee_values(template_id: str, body: EmployeeHeadValues,
                               current_user: dict = Depends(get_current_user)):
    """Bulk-save per-employee amounts for this template's fixed/manual heads.
    Stored under employee.salary_head_values[template_id] = {head_id: amount}."""
    _require_manage(current_user)
    tmpl = await db.salary_templates.find_one({"template_id": template_id}, {"_id": 0})
    if not tmpl:
        raise HTTPException(status_code=404, detail="Template not found")
    valid_heads = {h["head_id"] for h in tmpl.get("heads", []) if h.get("source_type") in ("fixed", "manual")}
    # Only accept employees that actually exist, match the template's institute(s)
    # and appointment type(s), and sit within the caller's entity scope — a crafted
    # request can't write amounts onto unrelated staff.
    appts = {a.strip().lower() for a in (tmpl.get("appointment_types") or [])}
    tmpl_ents = [e for e in (tmpl.get("entity_ids") or []) if e]
    allowed_ents = None
    if tmpl_ents:
        allowed_ents = set()
        for e in tmpl_ents:
            allowed_ents |= set(await get_descendant_entity_ids(e))
    role = (current_user.get("role") or "").lower()
    scope_q = {}
    if role != "super_admin" and current_user.get("entity_id"):
        scope_q["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    req_ids = list((body.values or {}).keys())
    allowed = set()
    if req_ids:
        rows = await db.employees.find({**scope_q, "employee_id": {"$in": req_ids}},
                                       {"_id": 0, "employee_id": 1, "appointment_type": 1, "entity_id": 1}).to_list(len(req_ids) + 5)
        for r in rows:
            if appts and (r.get("appointment_type") or "").strip().lower() not in appts:
                continue
            if allowed_ents is not None and r.get("entity_id") not in allowed_ents:
                continue
            allowed.add(r["employee_id"])
    saved = 0
    for emp_id, head_vals in (body.values or {}).items():
        if emp_id not in allowed:
            continue
        clean = {}
        for hid, amt in (head_vals or {}).items():
            if hid not in valid_heads:
                continue
            try:
                clean[hid] = float(amt)
            except (TypeError, ValueError):
                continue
        await db.employees.update_one(
            {"employee_id": emp_id},
            {"$set": {f"salary_head_values.{template_id}": clean}})
        saved += 1
    await log_audit(current_user, "update", "salary_template", template_id,
                    f"Saved per-employee amounts for {saved} staff on template '{tmpl.get('name')}'")
    return {"message": f"Saved amounts for {saved} staff member(s)"}
