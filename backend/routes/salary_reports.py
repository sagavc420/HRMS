"""SGI statutory salary reports — detailed salary statement, consolidated summary,
PF listing, PT listing and net-pay / bank-transfer sheet.

All figures are read from the GENERATED monthly payroll (db.payroll) so the output
matches exactly what HR finalised. Formatting lives in helpers/salary_sheets.py.
"""
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from typing import Optional, List
import io
import logging

from openpyxl import Workbook

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.names import full_name
from helpers.entity_tree import get_descendant_entity_ids
from routes.payroll import _ctc_components
from helpers import salary_sheets as S
from helpers import salary_templates as T


async def _active_templates() -> list:
    """Retired: the old builder salary templates no longer apply. The Excel-upload templates
    are the single salary-template system now, so this returns none (no builder grouping)."""
    return []


async def _entity_chains(entity_ids) -> dict:
    """entity_id -> {entity_id} ∪ its ancestors, for institute-scoped template matching."""
    ids = list({e for e in entity_ids if e})
    m = {}
    if ids:
        docs = await db.entities.find({"entity_id": {"$in": ids}},
                                      {"_id": 0, "entity_id": 1, "ancestors": 1}).to_list(len(ids) + 5)
        for d in docs:
            m[d["entity_id"]] = {d["entity_id"]} | set(d.get("ancestors") or [])
    for e in ids:
        m.setdefault(e, {e})
    return m


def _templated_rows(template: dict, grp_items: list, monthly_days: float) -> list:
    """Resolve each employee into the template's columns."""
    rows = []
    for it in grp_items:
        emp, p = it["emp"], it["p"]
        ctc = _ctc_components(emp, emp.get("_cla_cfg"))
        overrides = (emp.get("salary_head_values") or {}).get(template["template_id"], {})
        rows.append(T.resolve_row(template, emp, p, ctc, monthly_days, overrides,
                                  full_name(emp) or emp.get("employee_id", "")))
    return rows


def _split_by_template(items: list, templates: list, chain_map: dict):
    """Return (list of (template, items) in name order, leftover items with no template).
    Routing is by the employee's institute (+ appointment type)."""
    buckets, leftover = {}, []
    for it in items:
        emp = it["emp"]
        chain = chain_map.get(emp.get("entity_id"), {emp.get("entity_id")})
        tmpl = T.template_for_employee(templates, emp, chain)
        if tmpl:
            buckets.setdefault(tmpl["template_id"], {"tmpl": tmpl, "items": []})["items"].append(it)
        else:
            leftover.append(it)
    ordered = sorted(buckets.values(), key=lambda b: (b["tmpl"].get("name") or "").lower())
    return ordered, leftover

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_ROLES = ("super_admin", "admin", "hr", "institute_admin", "branch_admin",
                 "finance", "finance_head", "principal")

# Category groups, in display order
GROUP_ORDER = ["Teaching", "Non-Teaching", "Contract"]


def _require_role(current_user: dict):
    if (current_user.get("role") or "").lower() not in ALLOWED_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Finance can download salary reports")


def _category_group(emp: dict) -> str:
    appt = (emp.get("appointment_type") or "").lower()
    cat = (emp.get("category") or "").lower()
    if "contract" in appt or "contract" in cat or "chb" in appt:
        return "Contract"
    if "non" in cat and "teach" in cat:
        return "Non-Teaching"
    if "teach" in cat:
        return "Teaching"
    if "non" in cat:
        return "Non-Teaching"
    return emp.get("category") or "Staff"


async def _scope_entity_ids(current_user: dict, entity_id: Optional[str],
                            include_descendants: bool) -> List[str]:
    role = (current_user.get("role") or "").lower()
    target = entity_id
    if role != "super_admin" and current_user.get("entity_id"):
        # Non-super-admins are confined to their own entity sub-tree
        target = entity_id or current_user["entity_id"]
    if not target:
        return []  # super admin, no filter → all entities
    if include_descendants:
        return await get_descendant_entity_ids(target)
    return [target]


async def _load_rows(entity_ids: List[str], month: str, *, category: Optional[str] = None,
                     departments: Optional[str] = None, employee_ids: Optional[str] = None,
                     exclude_excel_templated: bool = False):
    """Return (sorted list of {emp, p, group}, entity_map). Reads generated payroll.

    Statutory reports (salary statement, PF, PT, ESIC, net-pay, summary) are standalone
    government/bank formats and must list EVERY employee who has generated payroll for the
    month — including staff whose salary was produced from an Excel template. So by default
    nothing is excluded. (The caller can still pass exclude_excel_templated=True if ever needed.)"""
    q = {"month": month}
    if entity_ids:
        q["entity_id"] = {"$in": entity_ids}
    payrolls = await db.payroll.find(q, {"_id": 0}).to_list(5000)
    emp_ids = [p["employee_id"] for p in payrolls]
    emps = await db.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(len(emp_ids) + 10)
    emp_map = {e["employee_id"]: e for e in emps}

    # Attach each institute's CLA config so CTC/CLA respects per-institute settings.
    from routes.payroll import cla_cfg_map
    _cmap = await cla_cfg_map([e.get("entity_id") for e in emps])
    for e in emps:
        e["_cla_cfg"] = _cmap.get(e.get("entity_id"))

    items = []
    for p in payrolls:
        emp = emp_map.get(p["employee_id"])
        if not emp:
            continue
        items.append({"emp": emp, "p": p, "group": _category_group(emp)})

    if category and category.lower() != "all":
        items = [it for it in items if it["group"].lower() == category.lower()]
    if departments:
        wanted = {d.strip().lower() for d in departments.split(",") if d.strip()}
        if wanted:
            items = [it for it in items if (it["emp"].get("department") or "").strip().lower() in wanted]
    if employee_ids:
        sel = {e.strip() for e in employee_ids.split(",") if e.strip()}
        if sel:
            items = [it for it in items if it["emp"]["employee_id"] in sel]
            exclude_excel_templated = False  # explicit template scope wins over the exclusion

    if exclude_excel_templated and items:
        from helpers.excel_payroll import covered_employee_ids
        covered = await covered_employee_ids([it["emp"] for it in items])
        if covered:
            items = [it for it in items if it["emp"]["employee_id"] not in covered]

    # When a template scope is explicitly requested (employee_ids set), make the report figures
    # match the TEMPLATE sheet: overlay each row's generated payroll with the template's mapped
    # (role-based + HR-overridden) numbers so the bank file / summary agree with what HR approved.
    if employee_ids and items:
        from helpers.excel_payroll import template_mapped_by_emp
        pay_by_emp = {it["emp"]["employee_id"]: it["p"] for it in items}
        mapped = await template_mapped_by_emp(month, [it["emp"] for it in items], pay_by_emp)
        _FIELD = {"gross": "gross_salary", "net": "net_salary", "basic": "basic_salary",
                  "da": "da", "hra": "hra", "deductions": "total_deductions"}
        for it in items:
            m = mapped.get(it["emp"]["employee_id"])
            if not m:
                continue
            p = it["p"]
            for mk, pk in _FIELD.items():
                if mk in m:
                    p[pk] = m[mk]
            if "deductions" not in m and "gross" in m and "net" in m:
                p["total_deductions"] = round(float(m["gross"]) - float(m["net"]), 2)
            if "present_days" in m:
                p["payable_days"] = m["present_days"]
                p["present_days"] = m["present_days"]

    items.sort(key=lambda it: (
        it["emp"].get("display_order") if isinstance(it["emp"].get("display_order"), (int, float)) else 999999,
        (it["emp"].get("first_name") or "").lower(),
    ))
    return items, emp_map


def _statement_row(emp: dict, p: dict) -> dict:
    ctc = _ctc_components(emp, emp.get("_cla_cfg"))
    return {
        "name": full_name(emp) or emp.get("employee_id", ""),
        "designation": emp.get("designation", ""),
        # Fixed monthly salary (CTC)
        "pay": ctc["pay"], "agp": ctc["agp"], "gross_basic": ctc["gross_basic"],
        "da_c": ctc["da"], "hra_c": ctc["hra"], "cla_c": ctc["cla"],
        "hod_c": ctc["hod"], "special_c": ctc["special"], "gross_c": ctc["gross"],
        # Earned this month
        "present": float(p.get("payable_days") or p.get("present_days") or 0),
        "basic_e": float(p.get("basic_salary") or 0),
        "da_e": float(p.get("da") or 0), "hra_e": float(p.get("hra") or 0),
        "cla_e": float(p.get("cla") or 0), "hod_e": float(p.get("hod_allowance") or 0),
        "special_e": float(p.get("special_allowance") or p.get("allowance") or 0),
        "arrears": float(p.get("arrears") or 0),
        "gross_e": float(p.get("gross_salary") or 0),
        # Deductions
        "pf": float(p.get("pf") or 0), "pt": float(p.get("professional_tax") or 0),
        "esic": float(p.get("esi") or 0), "bus": float(p.get("bus_charges") or 0),
        "tds": float(p.get("tds") or 0), "advance": float(p.get("advance") or 0),
        "sq": float(p.get("staff_quarters") or 0), "elec": float(p.get("electricity") or 0),
        "lm": float(p.get("local_mart_deduction") or 0),
        "tot_ded": float(p.get("total_deductions") or 0),
        "net": float(p.get("net_salary") or 0),
    }


def _monthly_days(items) -> int:
    for it in items:
        md = it["p"].get("month_days") or it["p"].get("working_days")
        if md:
            return int(md)
    return 30


def _stream(wb: Workbook, filename: str) -> StreamingResponse:
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _safe_sheet(name: str, used: set) -> str:
    for ch in '[]:*?/\\':
        name = name.replace(ch, " ")
    name = name.strip()[:31] or "Sheet"
    base, i = name, 1
    while name in used:
        suffix = f" {i}"
        name = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(name)
    return name


# ======================= AVAILABILITY (for the UI dialog) =======================

@router.get("/salary-reports/available")
async def report_availability(entity_id: Optional[str] = None, month: str = "",
                              include_descendants: bool = False,
                              current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    if not month:
        raise HTTPException(status_code=400, detail="month is required (YYYY-MM)")
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month)
    groups = {}
    entities = {}
    for it in items:
        groups[it["group"]] = groups.get(it["group"], 0) + 1
        eid = it["emp"].get("entity_id")
        entities[eid] = entities.get(eid, 0) + 1
    ent_docs = await db.entities.find({"entity_id": {"$in": list(entities)}},
                                      {"_id": 0, "entity_id": 1, "name": 1, "code": 1}).to_list(100)
    ent_map = {e["entity_id"]: e for e in ent_docs}
    ordered_groups = [{"key": g, "label": g, "count": groups[g]}
                      for g in GROUP_ORDER if g in groups]
    ordered_groups += [{"key": g, "label": g, "count": c}
                       for g, c in groups.items() if g not in GROUP_ORDER]
    return {
        "month": month,
        "total": len(items),
        "groups": ordered_groups,
        "entities": [{"entity_id": eid, "name": (ent_map.get(eid) or {}).get("name", eid),
                      "code": (ent_map.get(eid) or {}).get("code", ""), "count": c}
                     for eid, c in entities.items()],
    }


# ======================= DETAILED SALARY STATEMENT =======================

@router.get("/salary-reports/salary-statement")
async def detailed_salary_statement(entity_id: str, month: str,
                                    category: Optional[str] = None,
                                    departments: Optional[str] = None,
                                    employee_ids: Optional[str] = None,
                                    title: Optional[str] = None,
                                    include_descendants: bool = False,
                                    current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month, category=category,
                                departments=departments, employee_ids=employee_ids)
    if not items:
        raise HTTPException(status_code=404, detail=f"No generated payroll found for {month} with the chosen filters.")

    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    if title and title.strip():
        header_label = title.strip().upper()
    elif category and category.lower() != "all":
        header_label = (category + " STAFF").upper()
    else:
        header_label = "STAFF"
    report_title = f"{header_label} SALARY STATEMENT - {S.month_label(month)}"
    inst_name = entity.get("name") or "Sanjay Ghodawat Institute"
    mdays = _monthly_days(items)

    # Route each employee to the salary template mapped to their appointment type.
    # Employees with no matching template fall back to the standard SGI layout, so
    # nothing breaks for unmapped staff.
    templates = await _active_templates()
    chain_map = await _entity_chains({it["emp"].get("entity_id") for it in items})
    templated, leftover = _split_by_template(items, templates, chain_map)

    wb = Workbook()
    used = set()
    first_ws = wb.active

    if not templated:
        # No template applies — unchanged single standard sheet.
        first_ws.title = _safe_sheet((title or category or "Salary") + " Statement", used)
        S.build_detailed_statement(
            first_ws, institute_name=inst_name, title=report_title,
            monthly_days=mdays, rows=[_statement_row(it["emp"], it["p"]) for it in items],
            rows_per_page=12)
    else:
        made_first = False
        for grp in templated:
            tmpl = grp["tmpl"]
            ws = first_ws if not made_first else wb.create_sheet()
            ws.title = _safe_sheet(tmpl["name"], used)
            made_first = True
            S.build_templated_statement(
                ws, institute_name=inst_name,
                title=f"{tmpl['name'].upper()} SALARY STATEMENT - {S.month_label(month)}",
                monthly_days=mdays,
                heads=[{"head_id": h["head_id"], "label": h["label"], "bucket": h["bucket"]}
                       for h in T.visible_heads(tmpl)],
                rows=_templated_rows(tmpl, grp["items"], mdays),
                rows_per_page=12)
        if leftover:
            ws = first_ws if not made_first else wb.create_sheet()
            ws.title = _safe_sheet("Standard", used)
            S.build_detailed_statement(
                ws, institute_name=inst_name, title=report_title, monthly_days=mdays,
                rows=[_statement_row(it["emp"], it["p"]) for it in leftover], rows_per_page=12)

    await log_audit(current_user, "download", "salary_statement", None,
                    f"Detailed salary statement {entity_id}/{month}/{title or category or 'ALL'} — {len(items)} staff")
    safe_cat = (title or category or "ALL").replace(" ", "_")
    return _stream(wb, f"salary_statement_{safe_cat}_{month}.xlsx")


# ======================= CONSOLIDATED SUMMARY =======================

async def _build_summary_data(entity_ids, month, employee_ids=None):
    items, _ = await _load_rows(entity_ids, month, employee_ids=employee_ids)
    ent_ids = list({it["emp"].get("entity_id") for it in items})
    ent_docs = await db.entities.find({"entity_id": {"$in": ent_ids}},
                                      {"_id": 0, "entity_id": 1, "name": 1, "code": 1}).to_list(100)
    ent_map = {e["entity_id"]: e for e in ent_docs}

    buckets = {}  # (entity_id, group) -> accumulator
    for it in items:
        emp, p = it["emp"], it["p"]
        key = (emp.get("entity_id"), it["group"])
        b = buckets.setdefault(key, {"employees": 0, "fixed_gross": 0.0, "actual_gross": 0.0,
                                     "total_deduction": 0.0, "net_pay": 0.0, "bank": 0.0, "cheque": 0.0})
        ctc = _ctc_components(emp, emp.get("_cla_cfg"))
        net = float(p.get("net_salary") or 0)
        b["employees"] += 1
        b["fixed_gross"] += ctc["gross"]
        b["actual_gross"] += float(p.get("gross_salary") or 0)
        b["total_deduction"] += float(p.get("total_deductions") or 0)
        b["net_pay"] += net
        if (emp.get("bank_account") or "").strip():
            b["bank"] += net
        else:
            b["cheque"] += net

    def sort_key(k):
        eid, grp = k
        gi = GROUP_ORDER.index(grp) if grp in GROUP_ORDER else 99
        code = (ent_map.get(eid) or {}).get("code", "")
        return (code, gi)

    group_rows = []
    grand = {"employees": 0, "fixed_gross": 0.0, "actual_gross": 0.0,
             "total_deduction": 0.0, "net_pay": 0.0, "bank": 0.0, "cheque": 0.0}
    for key in sorted(buckets, key=sort_key):
        eid, grp = key
        b = buckets[key]
        ent = ent_map.get(eid) or {}
        group_rows.append({"particulars": grp, "institute": ent.get("code") or ent.get("name", ""),
                           **{k: round(v, 2) for k, v in b.items()}})
        for k in grand:
            grand[k] += b[k]
    grand = {k: round(v, 2) for k, v in grand.items()}
    return group_rows, grand, bool(items)


@router.get("/salary-reports/summary")
async def salary_summary(entity_id: Optional[str] = None, month: str = "",
                         include_descendants: bool = True, employee_ids: Optional[str] = None,
                         current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    if not month:
        raise HTTPException(status_code=400, detail="month is required (YYYY-MM)")
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    group_rows, grand, has = await _build_summary_data(entity_ids, month, employee_ids)
    if not has:
        raise HTTPException(status_code=404, detail=f"No generated payroll found for {month}.")
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet("Summary", set())
    S.build_summary_statement(ws, month=month, group_rows=group_rows, grand=grand)
    await log_audit(current_user, "download", "salary_summary", None,
                    f"Salary summary {entity_id or 'ALL'}/{month}")
    return _stream(wb, f"salary_summary_{month}.xlsx")


# ======================= PF / PT LISTINGS =======================

@router.get("/salary-reports/pf")
async def pf_report(entity_id: str, month: str, include_descendants: bool = False,
                    employee_ids: Optional[str] = None,
                    current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month, employee_ids=employee_ids)
    rows = []
    sr = 0
    for it in items:
        p, emp = it["p"], it["emp"]
        pf = float(p.get("pf") or 0)
        if pf <= 0:
            continue
        sr += 1
        basic_da = float(p.get("gross_basic") or 0) + float(p.get("da") or 0)
        pf_emp = float(p.get("pf_employer") or 0)
        rows.append([sr, full_name(emp), round(basic_da, 2), round(pf, 2),
                     round(pf_emp, 2), round(pf + pf_emp, 2)])
    if not rows:
        raise HTTPException(status_code=404, detail=f"No PF-applicable payroll found for {month}.")
    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet("PF", set())
    S.build_pf_report(ws, institute_name=entity.get("name") or "Sanjay Ghodawat Institute",
                      month=month, rows=rows)
    await log_audit(current_user, "download", "pf_report", None, f"PF report {entity_id}/{month}")
    return _stream(wb, f"pf_report_{month}.xlsx")


@router.get("/salary-reports/pt")
async def pt_report(entity_id: str, month: str, include_descendants: bool = False,
                    employee_ids: Optional[str] = None,
                    current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month, employee_ids=employee_ids)
    rows = []
    sr = 0
    for it in items:
        p, emp = it["p"], it["emp"]
        pt = float(p.get("professional_tax") or 0)
        if pt <= 0:
            continue
        sr += 1
        rows.append([sr, full_name(emp), round(float(p.get("gross_salary") or 0), 2),
                     round(pt, 2), emp.get("gender") or ""])
    if not rows:
        raise HTTPException(status_code=404, detail=f"No PT-applicable payroll found for {month}.")
    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet("PT", set())
    S.build_pt_report(ws, institute_name=entity.get("name") or "Sanjay Ghodawat Institute",
                      month=month, rows=rows)
    await log_audit(current_user, "download", "pt_report", None, f"PT report {entity_id}/{month}")
    return _stream(wb, f"pt_report_{month}.xlsx")


# ======================= NET PAY / BANK TRANSFER =======================

@router.get("/salary-reports/net-pay")
async def net_pay_sheet(entity_id: str, month: str, category: Optional[str] = None,
                        include_descendants: bool = False, employee_ids: Optional[str] = None,
                        current_user: dict = Depends(get_current_user)):
    _require_role(current_user)
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month, category=category, employee_ids=employee_ids)
    if not items:
        raise HTTPException(status_code=404, detail=f"No generated payroll found for {month}.")
    narration = f"SALARY {S.month_label(month)}"
    rows = []
    for i, it in enumerate(items, start=1):
        emp, p = it["emp"], it["p"]
        rows.append([i, emp.get("bank_account") or "", full_name(emp),
                     round(float(p.get("net_salary") or 0), 2), narration])
    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet("Net Pay", set())
    S.build_net_pay_sheet(ws, institute_name=entity.get("name") or "Sanjay Ghodawat Institute",
                          month=month, rows=rows)
    await log_audit(current_user, "download", "net_pay_sheet", None, f"Net pay sheet {entity_id}/{month}")
    return _stream(wb, f"net_pay_{month}.xlsx")


# ======================= FULL MONTHLY WORKBOOK =======================

@router.get("/salary-reports/workbook")
async def full_monthly_workbook(entity_id: Optional[str] = None, month: str = "",
                                include_descendants: bool = True, employee_ids: Optional[str] = None,
                                current_user: dict = Depends(get_current_user)):
    """One workbook: Summary + a detailed statement sheet per (institute × category)
    + PF + PT + Net Pay sheets."""
    _require_role(current_user)
    if not month:
        raise HTTPException(status_code=400, detail="month is required (YYYY-MM)")
    entity_ids = await _scope_entity_ids(current_user, entity_id, include_descendants)
    items, _ = await _load_rows(entity_ids, month, employee_ids=employee_ids)
    if not items:
        raise HTTPException(status_code=404, detail=f"No generated payroll found for {month}.")

    ent_ids = list({it["emp"].get("entity_id") for it in items})
    ent_docs = await db.entities.find({"entity_id": {"$in": ent_ids}},
                                      {"_id": 0, "entity_id": 1, "name": 1, "code": 1}).to_list(100)
    ent_map = {e["entity_id"]: e for e in ent_docs}
    mdays = _monthly_days(items)

    wb = Workbook()
    used = set()

    # 1) Summary (first sheet)
    ws_sum = wb.active
    ws_sum.title = _safe_sheet("SUMMARY", used)
    group_rows, grand, _ = await _build_summary_data(entity_ids, month, employee_ids)
    S.build_summary_statement(ws_sum, month=month, group_rows=group_rows, grand=grand)

    # 2) Detailed statement per (entity, group) — templated staff get their own
    #    per-template sheet; everyone else keeps the standard per-(entity × category) sheet.
    def group_key(it):
        eid = it["emp"].get("entity_id")
        code = (ent_map.get(eid) or {}).get("code", "")
        gi = GROUP_ORDER.index(it["group"]) if it["group"] in GROUP_ORDER else 99
        return (code, gi)

    templates = await _active_templates()
    chain_map = await _entity_chains({it["emp"].get("entity_id") for it in items})
    templated, leftover = _split_by_template(items, templates, chain_map)

    for grp in templated:
        tmpl = grp["tmpl"]
        grp_items = sorted(grp["items"], key=lambda it: (
            it["emp"].get("display_order") if isinstance(it["emp"].get("display_order"), (int, float)) else 999999,
            (it["emp"].get("first_name") or "").lower()))
        ws = wb.create_sheet(_safe_sheet(tmpl["name"], used))
        _first_ent = ent_map.get((grp_items[0]["emp"].get("entity_id")) if grp_items else None) or {}
        S.build_templated_statement(
            ws, institute_name=_first_ent.get("name") or "Sanjay Ghodawat Institute",
            title=f"{tmpl['name'].upper()} SALARY STATEMENT - {S.month_label(month)}",
            monthly_days=mdays,
            heads=[{"head_id": h["head_id"], "label": h["label"], "bucket": h["bucket"]}
                   for h in T.visible_heads(tmpl)],
            rows=_templated_rows(tmpl, grp_items, mdays), rows_per_page=12)

    seen = {}
    for it in leftover:
        seen.setdefault((it["emp"].get("entity_id"), it["group"]), []).append(it)
    for key in sorted(seen, key=lambda k: ((ent_map.get(k[0]) or {}).get("code", ""),
                                           GROUP_ORDER.index(k[1]) if k[1] in GROUP_ORDER else 99)):
        eid, grp = key
        grp_items = sorted(seen[key], key=lambda it: (
            it["emp"].get("display_order") if isinstance(it["emp"].get("display_order"), (int, float)) else 999999,
            (it["emp"].get("first_name") or "").lower()))
        ent = ent_map.get(eid) or {}
        code = ent.get("code") or ent.get("name", "")[:8]
        ws = wb.create_sheet(_safe_sheet(f"{code} {grp}", used))
        title = f"{grp.upper()} STAFF SALARY STATEMENT - {S.month_label(month)}"
        S.build_detailed_statement(
            ws,
            institute_name=ent.get("name") or "Sanjay Ghodawat Institute",
            title=title,
            monthly_days=mdays,
            rows=[_statement_row(it["emp"], it["p"]) for it in grp_items],
            rows_per_page=12,
        )

    # 3) PF listing
    pf_rows, sr = [], 0
    for it in sorted(items, key=group_key):
        p, emp = it["p"], it["emp"]
        pf = float(p.get("pf") or 0)
        if pf <= 0:
            continue
        sr += 1
        basic_da = float(p.get("gross_basic") or 0) + float(p.get("da") or 0)
        pf_er = float(p.get("pf_employer") or 0)
        pf_rows.append([sr, full_name(emp), round(basic_da, 2), round(pf, 2),
                        round(pf_er, 2), round(pf + pf_er, 2)])
    if pf_rows:
        ws_pf = wb.create_sheet(_safe_sheet("PF", used))
        S.build_pf_report(ws_pf, institute_name="SANJAY GHODAWAT INSTITUTE", month=month, rows=pf_rows)

    # 4) PT listing
    pt_rows, sr = [], 0
    for it in sorted(items, key=group_key):
        p, emp = it["p"], it["emp"]
        pt = float(p.get("professional_tax") or 0)
        if pt <= 0:
            continue
        sr += 1
        pt_rows.append([sr, full_name(emp), round(float(p.get("gross_salary") or 0), 2),
                        round(pt, 2), emp.get("gender") or ""])
    if pt_rows:
        ws_pt = wb.create_sheet(_safe_sheet("PT", used))
        S.build_pt_report(ws_pt, institute_name="SANJAY GHODAWAT INSTITUTE", month=month, rows=pt_rows)

    # 5) Net pay / bank transfer
    narration = f"SALARY {S.month_label(month)}"
    np_rows = []
    for i, it in enumerate(sorted(items, key=group_key), start=1):
        emp, p = it["emp"], it["p"]
        np_rows.append([i, emp.get("bank_account") or "", full_name(emp),
                        round(float(p.get("net_salary") or 0), 2), narration])
    ws_np = wb.create_sheet(_safe_sheet("Net Pay", used))
    S.build_net_pay_sheet(ws_np, institute_name="SANJAY GHODAWAT INSTITUTE", month=month, rows=np_rows)

    await log_audit(current_user, "download", "salary_workbook", None,
                    f"Full monthly salary workbook {entity_id or 'ALL'}/{month} — {len(items)} staff")
    return _stream(wb, f"salary_reports_{month}.xlsx")
