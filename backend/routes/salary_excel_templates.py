"""Excel-uploaded salary structure templates (NEW module — does not touch current
payroll). HR uploads an .xlsx table (header + one sample employee row). Columns are
auto-mapped to employee fields / formulas / constants. HR sets who it applies to
(appointment type / category / department + institute), previews with a real
employee, then locks. After payroll is generated for a month, HR downloads a
combined workbook (one row per employee) built from the template.
"""
import io
import uuid
import logging
import calendar
from datetime import datetime, timezone
from typing import List, Optional, Any

from fastapi import APIRouter, HTTPException, Depends, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from openpyxl import load_workbook

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.names import full_name
from helpers.entity_tree import get_descendant_entity_ids, get_user_entity_scope, get_ancestor_chain
from helpers.salary_templates import field_values
from helpers.excel_salary import (
    parse_workbook, mappable_fields, text_values, compute_template_row, normalize_formula,
    encode_file, decode_file, NUM_KEYS, TEXT_KEYS, _norm, _MONTH_DAYS_TOKENS,
)
from helpers.excel_payroll import (
    assign_excel_templates, build_template_rows, compute_template_fv, DERIVED_KEYS,
    apply_cell_overrides, mapped_financials, stat_rules_for,
)

logger = logging.getLogger(__name__)
router = APIRouter()

MANAGE_ROLES = ("super_admin", "admin", "hr", "institute_admin", "branch_admin", "finance", "finance_head")


def _require_manage(current_user: dict):
    if (current_user.get("role") or "").lower() not in MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Only HR / Admin / Finance can manage salary templates")


def _uploader_entities(user: dict) -> list:
    """The institutes an uploaded template is tagged to by default: the uploader's primary
    institute + any extra institutes they cover. Empty for super_admin (all-institute)."""
    if (user.get("role") or "").strip().lower() == "super_admin":
        return []
    out = []
    for e in [user.get("entity_id")] + list(user.get("extra_entity_ids") or []):
        if e and e not in out:
            out.append(e)
    return out


async def _viewer_lineage(user: dict) -> set:
    """Entities on the viewer's vertical path: their institutes + every ancestor + every
    descendant. A template tagged anywhere on this path (its own institute, a parent institute,
    or a branch) is visible to them — so an institute HR/finance head and a branch finance head
    both see the templates relevant to their institute and branch."""
    roots = [user.get("entity_id")] + list(user.get("extra_entity_ids") or [])
    lineage = set()
    for r in roots:
        if not r:
            continue
        lineage.update(await get_descendant_entity_ids(r))
        lineage.update(await get_ancestor_chain(r))
    return lineage


def _month_days(month: Optional[str]) -> float:
    try:
        if month and len(month) >= 7:
            return float(calendar.monthrange(int(month[:4]), int(month[5:7]))[1])
    except (ValueError, TypeError):
        pass
    return 31.0


# ---------- models ----------
class AppliesTo(BaseModel):
    appointment_types: List[str] = []
    categories: List[str] = []
    departments: List[str] = []


class ColumnIn(BaseModel):
    index: int
    col_letter: str
    header: str
    kind: str                       # field | formula | constant
    field_key: Optional[str] = None
    formula: Optional[str] = None
    constant: Optional[Any] = None
    sample: Optional[Any] = None
    role: Optional[str] = None      # basic|da|hra|gross|deductions|net|present_days (for mapping)


class TemplateUpdate(BaseModel):
    name: str
    description: Optional[str] = ""
    entity_ids: List[str] = []
    applies_to: AppliesTo = AppliesTo()
    priority: int = 0
    columns: List[ColumnIn]


class PreviewIn(BaseModel):
    employee_id: str
    month: Optional[str] = None


class PreviewDraftIn(BaseModel):
    employee_id: str
    month: Optional[str] = None
    columns: List[ColumnIn]


class GenerateIn(BaseModel):
    month: str
    entity_id: Optional[str] = None


class TemplateEditIn(BaseModel):
    edits: dict = {}            # {col_letter: value} — full desired override state
    overrides: dict = {}        # legacy: {field_key: value}
    dry_run: bool = False
    persist_to_master: bool = False


# template field_key → employee-master field (only inputs that should persist across months)
MASTER_FIELD_MAP = {
    "basic": "basic_salary", "agp": "agp", "da": "da", "hra": "hra",
    "hod_allowance": "hod_allowance", "special_allowance": "special_allowance",
    "pf": "provident_fund", "professional_tax": "profession_tax", "esic": "esic",
    "bus_charges": "bus", "tds": "tds", "staff_quarters": "accommodation",
    "local_mart": "localmart", "other_deductions": "other_deduction",
}


def _clean_columns(cols: List[ColumnIn]) -> list:
    out = []
    for c in cols:
        d = c.dict()
        if d["kind"] not in ("field", "formula", "constant", "serial"):
            d["kind"] = "constant"
        if d["kind"] == "field":
            fk = d.get("field_key")
            if fk not in NUM_KEYS and fk not in TEXT_KEYS:
                raise HTTPException(status_code=400,
                                    detail=f"Unknown field '{fk}' mapped to column '{d['header']}'")
        out.append(d)
    return out


def _validate_formulas(columns: list) -> None:
    """Reject saving a template whose formulas have syntax errors or reference columns that
    don't exist (so a broken formula can't silently produce blank payroll values)."""
    from helpers.formula_engine import extract_refs, FormulaError
    names = {_norm(c["header"]) for c in columns} | {_norm(c["col_letter"]) for c in columns} | set(_MONTH_DAYS_TOKENS)
    for c in columns:
        if c.get("kind") != "formula":
            continue
        expr = normalize_formula(c.get("formula") or "", columns)
        if not expr.strip():
            raise HTTPException(status_code=400,
                                detail=f"Column '{c['header']}' is set to Formula but is empty.")
        try:
            refs = extract_refs(expr)
        except FormulaError as e:
            raise HTTPException(status_code=400, detail=f"Column '{c['header']}': {e}")
        missing = sorted({r for r in refs if _norm(r) not in names})
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Column '{c['header']}' uses unknown column(s): {', '.join(missing)}")


def _public(doc: dict) -> dict:
    doc = dict(doc)
    doc.pop("_id", None)
    doc.pop("file_b64", None)            # never ship the raw file in list/detail JSON
    src = doc.get("columns") or []
    cols = []
    for c in src:
        c = dict(c)
        if c.get("kind") == "formula":
            c["formula"] = normalize_formula(c.get("formula") or "", src)
        cols.append(c)
    doc["columns"] = cols
    return doc


async def _scope_entity_set(current_user: dict) -> Optional[set]:
    """Entity ids the user may see; None = all (super_admin)."""
    role = (current_user.get("role") or "").lower()
    if role == "super_admin" or not current_user.get("entity_id"):
        return None
    return set(await get_descendant_entity_ids(current_user["entity_id"]))


async def _resolve_scope(current_user: dict, entity_id: Optional[str]) -> Optional[set]:
    """User's allowed entity set, further narrowed to the UI-selected institute (and its
    descendants). Returns None only when unrestricted (super_admin with NO institute selected,
    i.e. 'all institutes'). A restricted user can never widen past their own allowed scope."""
    allowed = await _scope_entity_set(current_user)
    if entity_id:
        sel = set(await get_descendant_entity_ids(entity_id))
        return sel if allowed is None else (sel & allowed)
    return allowed


async def _template_entity_set(tmpl: dict) -> Optional[set]:
    ents = [e for e in (tmpl.get("entity_ids") or []) if e]
    if not ents:
        return None
    s = set()
    for e in ents:
        s |= set(await get_descendant_entity_ids(e))
    return s


def _emp_matches(emp: dict, applies: dict, ent_set: Optional[set]) -> bool:
    if ent_set is not None and emp.get("entity_id") not in ent_set:
        return False
    a = applies or {}
    def _in(val, lst):
        lst = [str(x).strip().lower() for x in (lst or []) if str(x).strip()]
        return (not lst) or (str(val or "").strip().lower() in lst)
    return (_in(emp.get("appointment_type"), a.get("appointment_types"))
            and _in(emp.get("category"), a.get("categories"))
            and _in(emp.get("department"), a.get("departments")))


# ---------- meta ----------
@router.get("/salary-excel-templates/meta")
async def meta(current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    role = (current_user.get("role") or "").lower()
    eq = {}
    emp_q = {}
    if role != "super_admin" and current_user.get("entity_id"):
        chain = await get_descendant_entity_ids(current_user["entity_id"])
        eq["entity_id"] = {"$in": chain}
        emp_q["entity_id"] = {"$in": chain}
    ents = await db.entities.find(eq, {"_id": 0, "entity_id": 1, "name": 1}).sort("name", 1).to_list(2000)

    def _clean(vals):
        seen = {}
        for v in vals:
            if v and str(v).strip():
                seen.setdefault(str(v).strip().lower(), str(v).strip())
        return sorted(seen.values(), key=lambda s: s.lower())

    appts = _clean(await db.employees.distinct("appointment_type", emp_q))
    cats = _clean(await db.employees.distinct("category", emp_q))
    deps = _clean(await db.employees.distinct("department", emp_q))
    months = sorted([m for m in await db.payroll.distinct("month", emp_q) if m], reverse=True)
    return {
        "fields": mappable_fields(),
        "appointment_types": appts, "categories": cats, "departments": deps,
        "entities": [{"entity_id": e["entity_id"], "name": e.get("name") or e["entity_id"]} for e in ents],
        "payroll_months": months,
    }


# ---------- upload ----------
@router.post("/salary-excel-templates/upload")
async def upload_template(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    name = (file.filename or "").lower()
    if not name.endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="Please upload an .xlsx file")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 8 MB)")
    try:
        parsed = parse_workbook(raw)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read the sheet: {e}")

    base = (file.filename or "Salary Template").rsplit(".", 1)[0]
    doc = {
        "template_id": f"xltmpl_{uuid.uuid4().hex[:8]}",
        "name": base[:120],
        "description": "",
        "entity_ids": _uploader_entities(current_user),
        "applies_to": {"appointment_types": [], "categories": [], "departments": []},
        "priority": 0,
        "sheet_name": parsed["sheet_name"],
        "header_row": parsed["header_row"],
        "pattern_row": parsed["pattern_row"],
        "month_days_cell": parsed.get("month_days_cell"),
        "columns": parsed["columns"],
        "file_b64": encode_file(raw),
        "file_name": file.filename,
        "locked": False,
        "created_by": current_user.get("name"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.salary_excel_templates.insert_one(doc)
    await log_audit(current_user, "create", "salary_excel_template", doc["template_id"],
                    f"Uploaded Excel salary template '{doc['name']}' ({len(doc['columns'])} columns)")
    detected = sum(1 for c in parsed["columns"] if c["kind"] == "field")
    formulas = sum(1 for c in parsed["columns"] if c["kind"] == "formula")
    return {"template": _public(doc),
            "notes": {"columns": len(parsed["columns"]), "fields_detected": detected,
                      "formulas_detected": formulas}}


@router.get("/salary-excel-templates/payroll-view")
async def payroll_view(month: str, mode: str = "payroll",
                       entity_id: Optional[str] = None,
                       current_user: dict = Depends(get_current_user)):
    """On-screen template-wise salary sheets for a month. Each locked template that claims
    staff (with payroll that month) is returned with its columns, staff rows and totals.
    mode='payroll' uses the generated payroll figures; mode='live' recalculates from master.
    When `entity_id` is given, the view is strictly limited to that institute (and its
    descendants); super_admin with none selected sees all institutes."""
    _require_manage(current_user)
    if mode not in ("payroll", "live"):
        mode = "payroll"
    scope = await _resolve_scope(current_user, entity_id)
    pay_q = {"month": month}
    if scope is not None:
        pay_q["entity_id"] = {"$in": list(scope)}
    payrolls = await db.payroll.find(pay_q, {"_id": 0}).to_list(10000)
    pay_by_emp = {p["employee_id"]: p for p in payrolls}

    # Include active in-scope staff (so template-claimed staff appear even before their
    # payroll is generated) plus any payroll employee (e.g. a leaver) missed by that filter.
    emp_q = {}
    if scope is not None:
        emp_q["entity_id"] = {"$in": list(scope)}
    emps = await db.employees.find({**emp_q, "status": {"$ne": "inactive"}}, {"_id": 0}).to_list(20000)
    have = {e["employee_id"] for e in emps}
    extra_ids = [eid for eid in pay_by_emp if eid not in have]
    if extra_ids:
        emps += await db.employees.find({"employee_id": {"$in": extra_ids}}, {"_id": 0}).to_list(10000)

    assign, _tmpls = await assign_excel_templates(emps)
    from routes.payroll import cla_cfg_map
    cla_map = await cla_cfg_map([e.get("entity_id") for e in emps])

    ov_docs = await db.salary_excel_template_overrides.find({"month": month}, {"_id": 0}).to_list(20000)
    ov_index = {}
    for d in ov_docs:
        ov_index.setdefault(d["template_id"], {})[d["employee_id"]] = {
            "field": d.get("overrides") or {}, "cell": d.get("cell_overrides") or {}}

    groups = {}
    for e in emps:
        t = assign.get(e["employee_id"])
        if t:
            groups.setdefault(t["template_id"], {"tmpl": t, "emps": []})["emps"].append(e)
    assigned_ids = set(assign.keys())
    untemplated = len([eid for eid in pay_by_emp if eid not in assigned_ids])

    out = []
    for g in sorted(groups.values(), key=lambda x: (x["tmpl"].get("name") or "").lower()):
        t = g["tmpl"]
        g["emps"].sort(key=lambda e: (e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 1e9,
                                      (e.get("first_name") or "").lower()))
        cols, rows, totals = build_template_rows(t, g["emps"], pay_by_emp, month, mode, cla_map,
                                                 ov_index.get(t["template_id"]))
        out.append({"template_id": t["template_id"], "name": t.get("name"),
                    "priority": t.get("priority", 0), "columns": cols,
                    "rows": rows, "totals": totals, "count": len(rows),
                    "member_ids": [e["employee_id"] for e in g["emps"]]})
    return {"month": month, "mode": mode, "templates": out,
            "untemplated_count": untemplated, "total_payroll": len(payrolls)}


# ---------- template-aware payroll edit (from the Payroll module) ----------
async def _resolve_payroll_template(payroll_id: str, current_user: dict):
    """(payroll record, employee, assigned locked template) or (p, emp, None) if not covered."""
    p = await db.payroll.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not p:
        p = await db.salary_slips.find_one({"payroll_id": payroll_id}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Payroll record not found")
    emp = await db.employees.find_one({"employee_id": p.get("employee_id")}, {"_id": 0})
    if not emp:
        return p, None, None
    assign, _ = await assign_excel_templates([emp])
    return p, emp, assign.get(emp["employee_id"])


def _edit_columns(tmpl: dict, row: dict, field_ov: dict, cell_ov: dict) -> list:
    """Every numeric/formula/derived column is editable. Input fields feed the formulas;
    other columns (formula/derived/constant) accept a final per-cell value that overrides
    the calculation. Text columns stay read-only."""
    field_ov = field_ov or {}
    cell_ov = cell_ov or {}
    cols = []
    for c in tmpl["columns"]:
        fk = c.get("field_key")
        cl = c["col_letter"]
        is_text = c["kind"] == "field" and fk in TEXT_KEYS
        is_input = c["kind"] == "field" and fk in NUM_KEYS and fk not in DERIVED_KEYS
        overridden = (cl in cell_ov) or (is_input and fk in field_ov)
        cols.append({"col_letter": cl, "header": c["header"], "kind": c["kind"],
                     "field_key": fk, "role": c.get("role"),
                     "editable": not is_text and c["kind"] != "serial", "input_field": is_input,
                     "overridden": overridden, "value": row.get(cl)})
    return cols


def _edits_map(tmpl: dict, field_ov: dict, cell_ov: dict) -> dict:
    """Current override state keyed by column letter (for the editor to pre-fill)."""
    edits = {}
    for c in tmpl["columns"]:
        cl, fk = c["col_letter"], c.get("field_key")
        if cl in (cell_ov or {}):
            edits[cl] = cell_ov[cl]
        elif c["kind"] == "field" and fk in (field_ov or {}):
            edits[cl] = field_ov[fk]
    return edits


def _split_edits(tmpl: dict, edits: dict) -> tuple:
    """Classify {col_letter: value} edits into input-field overrides (feed formulas) and
    final per-cell overrides (a typed value wins)."""
    by_letter = {c["col_letter"]: c for c in tmpl["columns"]}
    field_ov, cell_ov = {}, {}
    for cl, v in (edits or {}).items():
        col = by_letter.get(cl)
        if not col or v in (None, ""):
            continue
        try:
            val = float(v)
        except (TypeError, ValueError):
            continue
        fk = col.get("field_key")
        if col["kind"] == "field" and fk in NUM_KEYS and fk not in DERIVED_KEYS:
            field_ov[fk] = val
        else:
            cell_ov[cl] = val
    return field_ov, cell_ov


@router.get("/salary-excel-templates/payroll-edit/{payroll_id}")
async def payroll_template_edit_get(payroll_id: str, current_user: dict = Depends(get_current_user)):
    """Does this payroll record belong to a template? If so, return the template's columns
    and the current (master + saved edits) values so the Payroll module can edit template-wise."""
    _require_manage(current_user)
    p, emp, tmpl = await _resolve_payroll_template(payroll_id, current_user)
    if not emp or not tmpl:
        return {"covered": False}
    from routes.payroll import get_cla_cfg
    month = p.get("month")
    cla_cfg = await get_cla_cfg(emp.get("entity_id"))
    ovdoc = await db.salary_excel_template_overrides.find_one(
        {"template_id": tmpl["template_id"], "employee_id": emp["employee_id"], "month": month}, {"_id": 0})
    field_ov = (ovdoc or {}).get("overrides") or {}
    cell_ov = (ovdoc or {}).get("cell_overrides") or {}
    md = _month_days(month)
    fv = compute_template_fv(emp, month, cla_cfg, field_ov, md, payroll=p)
    row, _ = compute_template_row(tmpl["columns"], fv, text_values(emp),
                                  stat_rules_for(emp, fv.get("gross_earned"), month), serial=1)
    apply_cell_overrides(row, cell_ov, tmpl["columns"], set(field_ov.keys()))
    return {"covered": True,
            "template": {"template_id": tmpl["template_id"], "name": tmpl.get("name")},
            "month": month,
            "employee": {"employee_id": emp["employee_id"], "name": full_name(emp),
                         "designation": emp.get("designation", "")},
            "columns": _edit_columns(tmpl, row, field_ov, cell_ov),
            "edits": _edits_map(tmpl, field_ov, cell_ov)}


@router.post("/salary-excel-templates/payroll-edit/{payroll_id}")
async def payroll_template_edit_post(payroll_id: str, body: TemplateEditIn,
                                     current_user: dict = Depends(get_current_user)):
    """Recalculate (dry_run) or save per-month template edits for one templated employee.
    Input-field edits feed the formulas; any column can also be pinned to a final typed value."""
    _require_manage(current_user)
    p, emp, tmpl = await _resolve_payroll_template(payroll_id, current_user)
    if not emp or not tmpl:
        raise HTTPException(status_code=400, detail="This staff member is not covered by a salary template.")
    from routes.payroll import get_cla_cfg
    month = p.get("month")
    cla_cfg = await get_cla_cfg(emp.get("entity_id"))
    # Prefer the new col-letter edits; fall back to the legacy field-key overrides.
    if body.edits:
        field_ov, cell_ov = _split_edits(tmpl, body.edits)
    else:
        field_ov, cell_ov = {}, {}
        for k, v in (body.overrides or {}).items():
            if k in NUM_KEYS and k not in DERIVED_KEYS and v not in (None, ""):
                try:
                    field_ov[k] = float(v)
                except (TypeError, ValueError):
                    pass
    md = _month_days(month)
    fv = compute_template_fv(emp, month, cla_cfg, field_ov, md, payroll=p)
    row, _ = compute_template_row(tmpl["columns"], fv, text_values(emp),
                                  stat_rules_for(emp, fv.get("gross_earned"), month), serial=1)
    apply_cell_overrides(row, cell_ov, tmpl["columns"], set(field_ov.keys()))

    persisted = []
    if not body.dry_run:
        now = datetime.now(timezone.utc).isoformat()
        await db.salary_excel_template_overrides.update_one(
            {"template_id": tmpl["template_id"], "employee_id": emp["employee_id"], "month": month},
            {"$set": {"overrides": field_ov, "cell_overrides": cell_ov,
                      "updated_at": now, "updated_by": current_user.get("user_id")},
             "$setOnInsert": {"template_id": tmpl["template_id"],
                              "employee_id": emp["employee_id"], "month": month}},
            upsert=True)
        if body.persist_to_master:
            emp_update = {}
            for k, v in field_ov.items():
                mk = MASTER_FIELD_MAP.get(k)
                if mk:
                    emp_update[mk] = v
                    persisted.append(k)
            if emp_update:
                await db.employees.update_one({"employee_id": emp["employee_id"]}, {"$set": emp_update})
        await log_audit(current_user, "update", "salary_excel_template", tmpl["template_id"],
                        f"Edited {month} template values for {full_name(emp)}")

    return {"covered": True,
            "template": {"template_id": tmpl["template_id"], "name": tmpl.get("name")},
            "month": month, "columns": _edit_columns(tmpl, row, field_ov, cell_ov),
            "edits": _edits_map(tmpl, field_ov, cell_ov),
            "persisted": persisted, "dry_run": body.dry_run}


# ---------- list / detail ----------
@router.get("/salary-excel-templates")
async def list_templates(current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    rows = await db.salary_excel_templates.find({}, {"file_b64": 0}).sort("name", 1).to_list(500)
    # Institute separation: a template is visible to users on the same vertical path as any
    # institute it is tagged to (institute HR + that institute's/branch's finance heads).
    # All-institute templates (no entity assigned) stay super-admin-only.
    if (current_user.get("role") or "").strip().lower() != "super_admin":
        lineage = await _viewer_lineage(current_user)
        rows = [r for r in rows if {e for e in (r.get("entity_ids") or []) if e} & lineage]
    return [_public(r) for r in rows]


@router.get("/salary-excel-templates/{template_id}")
async def get_template(template_id: str, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    return _public(doc)


# ---------- update ----------
@router.put("/salary-excel-templates/{template_id}")
async def update_template(template_id: str, body: TemplateUpdate,
                          current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    existing = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Template not found")
    if existing.get("locked"):
        raise HTTPException(status_code=400, detail="Template is locked. Unlock it to edit.")
    update = {
        "name": body.name.strip(),
        "description": (body.description or "").strip(),
        "entity_ids": [e for e in (body.entity_ids or []) if e and e.strip()],
        "applies_to": {
            "appointment_types": [a.strip() for a in body.applies_to.appointment_types if a and a.strip()],
            "categories": [a.strip() for a in body.applies_to.categories if a and a.strip()],
            "departments": [a.strip() for a in body.applies_to.departments if a and a.strip()],
        },
        "priority": int(body.priority or 0),
        "columns": _clean_columns(body.columns),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _validate_formulas(update["columns"])
    await db.salary_excel_templates.update_one({"template_id": template_id}, {"$set": update})
    await log_audit(current_user, "update", "salary_excel_template", template_id,
                    f"Updated Excel salary template '{update['name']}'")
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    return _public(doc)


@router.post("/salary-excel-templates/{template_id}/duplicate")
async def duplicate_template(template_id: str, current_user: dict = Depends(get_current_user)):
    """Clone an existing template (columns, formatting, applies-to, uploaded file) into a new
    DRAFT so HR can tweak and lock it without touching the original."""
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    now = datetime.now(timezone.utc).isoformat()
    new = dict(doc)
    new.pop("_id", None)
    new["template_id"] = f"xltmpl_{uuid.uuid4().hex[:8]}"
    new["name"] = f"{(doc.get('name') or 'Template')} (Copy)"[:120]
    new["locked"] = False
    new["created_by"] = current_user.get("name")
    new["created_at"] = now
    new["updated_at"] = now
    await db.salary_excel_templates.insert_one(new)
    await log_audit(current_user, "create", "salary_excel_template", new["template_id"],
                    f"Duplicated '{doc.get('name')}' → '{new['name']}'")
    return _public(new)


@router.delete("/salary-excel-templates/{template_id}")
async def delete_template(template_id: str, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    res = await db.salary_excel_templates.delete_one({"template_id": template_id})
    if not res.deleted_count:
        raise HTTPException(status_code=404, detail="Template not found")
    await log_audit(current_user, "delete", "salary_excel_template", template_id,
                    "Deleted Excel salary template")
    return {"message": "Template deleted"}


# ---------- compute helpers ----------
async def _employee_fv_preview(emp: dict, month: Optional[str]):
    from routes.salary_templates import _synth_payroll
    from routes.payroll import get_cla_cfg
    p, ctc, md = _synth_payroll(emp, month, await get_cla_cfg(emp.get("entity_id")))
    return field_values(emp, p, ctc, md)


def _row_payload(doc: dict, engine_row: dict):
    cols = [{"col_letter": c["col_letter"], "header": c["header"], "kind": c["kind"],
             "field_key": c.get("field_key")} for c in doc["columns"]]
    return {"columns": cols, "values": {c["col_letter"]: engine_row.get(c["col_letter"]) for c in doc["columns"]}}


# ---------- preview (one real employee) ----------
@router.post("/salary-excel-templates/{template_id}/preview")
async def preview_template(template_id: str, body: PreviewIn,
                           current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    role = (current_user.get("role") or "").lower()
    q = {"employee_id": body.employee_id}
    if role != "super_admin" and current_user.get("entity_id"):
        q["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    emp = await db.employees.find_one(q, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found or outside your scope")
    fv = await _employee_fv_preview(emp, body.month)
    row, _ = compute_template_row(doc["columns"], fv, text_values(emp),
                                  stat_rules_for(emp, fv.get("gross_earned"), body.month), serial=1)
    out = _row_payload(doc, row)
    out["employee"] = {"employee_id": emp["employee_id"], "name": full_name(emp),
                       "designation": emp.get("designation", ""),
                       "appointment_type": emp.get("appointment_type", ""),
                       "category": emp.get("category", ""), "department": emp.get("department", "")}
    return out


@router.post("/salary-excel-templates/{template_id}/preview-draft")
async def preview_template_draft(template_id: str, body: PreviewDraftIn,
                                 current_user: dict = Depends(get_current_user)):
    """Live preview for the editor: compute one employee's row using the PROPOSED (unsaved)
    columns/formulas, so HR can confirm a formula edit before saving. Returns per-column errors
    so a bad formula can be flagged inline."""
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    role = (current_user.get("role") or "").lower()
    q = {"employee_id": body.employee_id}
    if role != "super_admin" and current_user.get("entity_id"):
        q["entity_id"] = {"$in": await get_descendant_entity_ids(current_user["entity_id"])}
    emp = await db.employees.find_one(q, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found or outside your scope")
    cols = _clean_columns(body.columns)
    fv = await _employee_fv_preview(emp, body.month)
    row, errors = compute_template_row(cols, fv, text_values(emp),
                                       stat_rules_for(emp, fv.get("gross_earned"), body.month), serial=1)
    return {"values": {c["col_letter"]: row.get(c["col_letter"]) for c in cols},
            "errors": errors,
            "employee": {"employee_id": emp["employee_id"], "name": full_name(emp),
                         "designation": emp.get("designation", "")}}


# ---------- overlap / lock ----------
async def _overlap_warnings(target: dict) -> List[dict]:
    """Employees matched by BOTH this template and another locked template."""
    others = await db.salary_excel_templates.find(
        {"locked": True, "template_id": {"$ne": target["template_id"]}}).to_list(500)
    if not others:
        return []
    t_set = await _template_entity_set(target)
    t_applies = target.get("applies_to") or {}
    # gather candidate employees in union of scopes
    ent_filter = {}
    if t_set is not None:
        ent_filter = {"entity_id": {"$in": list(t_set)}}
    emps = await db.employees.find({"is_active": True, **ent_filter},
                                   {"_id": 0, "employee_id": 1, "first_name": 1, "middle_name": 1,
                                    "last_name": 1, "entity_id": 1, "appointment_type": 1,
                                    "category": 1, "department": 1}).to_list(10000)
    other_sets = []
    for o in others:
        other_sets.append((o, await _template_entity_set(o), o.get("applies_to") or {}))
    warnings = []
    for e in emps:
        if not _emp_matches(e, t_applies, t_set):
            continue
        clash = [o for (o, oset, oap) in other_sets if _emp_matches(e, oap, oset)]
        if clash:
            warnings.append({"employee": full_name(e),
                             "also_in": [c["name"] for c in clash]})
    return warnings[:50]


@router.post("/salary-excel-templates/{template_id}/lock")
async def lock_template(template_id: str, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    warnings = await _overlap_warnings(doc)
    await db.salary_excel_templates.update_one(
        {"template_id": template_id},
        {"$set": {"locked": True, "updated_at": datetime.now(timezone.utc).isoformat()}})
    await log_audit(current_user, "lock", "salary_excel_template", template_id,
                    f"Locked Excel salary template '{doc['name']}'")
    return {"locked": True, "warnings": warnings,
            "message": ("Locked. Note: some staff also match another template — the higher Priority "
                        "number wins when downloading." if warnings else "Template locked and finalised.")}


@router.post("/salary-excel-templates/{template_id}/unlock")
async def unlock_template(template_id: str, current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    res = await db.salary_excel_templates.update_one(
        {"template_id": template_id},
        {"$set": {"locked": False, "updated_at": datetime.now(timezone.utc).isoformat()}})
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Template not found")
    return {"locked": False, "message": "Template unlocked — you can edit it again."}


# ---------- generate combined workbook ----------
def _render_formatted_workbook(doc: dict, staff_rows: list):
    """Write computed staff rows into the UPLOADED workbook, preserving its layout, header
    titles, cell styling AND its merged-cell pattern so the download looks exactly like the
    template HR uploaded. Title/header merges above the data row are kept; the sample row's
    merges are replicated on every employee row; stray merges below the sample row are dropped."""
    import re
    from copy import copy
    from openpyxl.utils import range_boundaries
    raw = decode_file(doc["file_b64"])
    wb = load_workbook(io.BytesIO(raw))
    sheet = doc.get("sheet_name")
    ws = wb[sheet] if sheet in wb.sheetnames else wb.active
    cols = doc["columns"]
    prow = int(doc["pattern_row"])
    hrow = int(doc.get("header_row") or (prow - 1))
    n = max(len(staff_rows), 1)
    listed_idx = {int(c["index"]) for c in cols}
    col_by_idx = {int(c["index"]): c for c in cols}

    # --- Find the FULL sample-data block. The uploaded sheet often ships with MANY sample rows
    # (not just one). We must write exactly `n` employee rows and delete/insert the rest, otherwise
    # the leftover sample rows show up as duplicate/garbage rows in the download. ---
    id_idx = [int(c["index"]) for c in cols
              if c.get("kind") == "serial" or c.get("field_key") in ("employee_name", "employee_code")]
    if not id_idx:
        id_idx = [int(c["index"]) for c in cols[:2]]
    _rng = re.compile(r"[A-Z]+(\d+)\s*:\s*[A-Z]+(\d+)")

    def _is_sample_row(r):
        for idx in id_idx:
            v = ws.cell(r, idx).value
            if v is not None and not (isinstance(v, str) and v.strip() == ""):
                return True
        return False

    def _is_total_like(r):                    # a subtotal/footer row, NOT an employee row
        for c in cols:
            v = ws.cell(r, int(c["index"])).value
            if isinstance(v, str):
                vl = v.strip().lower()
                if "total" in vl or "grand" in vl:
                    return True
                if vl.startswith("="):
                    for m in _rng.finditer(v):     # a vertical SUM spanning multiple rows
                        if m.group(1) != m.group(2):
                            return True
        return False

    block_end = prow
    r = prow
    while r <= ws.max_row and _is_sample_row(r) and not _is_total_like(r):
        block_end = r
        r += 1
    sample_count = max(block_end - prow + 1, 1)

    # Classify merges relative to the whole sample block, then unmerge all to edit freely.
    header_merges, pattern_spans, below_merges = [], [], []
    for mr in list(ws.merged_cells.ranges):
        min_c, min_r, max_c, max_r = range_boundaries(str(mr))
        if max_r < prow:
            header_merges.append((min_c, min_r, max_c, max_r))
        elif min_r > block_end:
            below_merges.append((min_c, min_r, max_c, max_r))        # footer/total merges
        elif min_r <= prow <= max_r and min_c != max_c and max_r <= block_end:
            pattern_spans.append((min_c, max_c))                     # a per-row horizontal merge
    for mr in list(ws.merged_cells.ranges):
        ws.unmerge_cells(str(mr))

    # Capture the totals row (first row just below the sample block) BEFORE we resize.
    total_src = block_end + 1
    total_agg_idx, is_total_row = set(), False
    for c in cols:
        idx = int(c["index"])
        tv = ws.cell(total_src, idx).value
        if isinstance(tv, str) and tv.strip().startswith("="):
            total_agg_idx.add(idx); is_total_row = True
        elif isinstance(tv, (int, float)) and not isinstance(tv, bool):
            total_agg_idx.add(idx)
        elif isinstance(tv, str) and "total" in tv.lower():
            is_total_row = True

    for c in cols:                       # reflect header renames made in the editor
        try:
            ws.cell(hrow, int(c["index"])).value = c["header"]
        except Exception:
            pass

    sample = {}
    for c in cols:
        idx = int(c["index"])
        cell = ws.cell(prow, idx)
        sample[idx] = (copy(cell.font), copy(cell.fill), copy(cell.border),
                       copy(cell.alignment), cell.number_format)
    sample_h = ws.row_dimensions[prow].height
    max_col = max([ws.max_column] + list(listed_idx))

    # Resize the sample block to exactly `n` rows.
    delta = n - sample_count
    if delta > 0:
        ws.insert_rows(block_end + 1, delta)
    elif delta < 0:
        ws.delete_rows(prow + n, -delta)        # drop the surplus sample rows (the "duplicate" rows)

    for i, row in enumerate(staff_rows):
        r = prow + i
        if sample_h:
            ws.row_dimensions[r].height = sample_h
        for ci in range(1, max_col + 1):      # clear any column not in the template (e.g. deleted)
            if ci not in listed_idx:
                ws.cell(r, ci).value = None
        for c in cols:
            idx = int(c["index"])
            cell = ws.cell(r, idx)
            cell.value = row.get(c["col_letter"])
            font, fill, border, align, numfmt = sample[idx]
            cell.font = copy(font)
            cell.fill = copy(fill)
            cell.border = copy(border)
            cell.alignment = copy(align)
            cell.number_format = numfmt
        for (mn, mx) in pattern_spans:        # keep the sample row's merge pattern per employee
            try:
                ws.merge_cells(start_row=r, start_column=mn, end_row=r, end_column=mx)
            except Exception:
                pass

    for (mn, mnr, mx, mxr) in header_merges:  # restore title/header merges unchanged
        try:
            ws.merge_cells(start_row=mnr, start_column=mn, end_row=mxr, end_column=mx)
        except Exception:
            pass

    for (mn, mnr, mx, mxr) in below_merges:   # footer/total merges move with the resized block
        try:
            ws.merge_cells(start_row=mnr + delta, start_column=mn,
                           end_row=mxr + delta, end_column=mx)
        except Exception:
            pass

    if is_total_row and total_agg_idx:        # rewrite the subtotal row with real column totals
        total_dst = prow + n                  # the totals row now sits right after the employees
        for idx in total_agg_idx:
            c = col_by_idx.get(idx)
            if not c:
                continue
            cl = c["col_letter"]
            s = sum(r.get(cl) for r in staff_rows
                    if isinstance(r.get(cl), (int, float)) and not isinstance(r.get(cl), bool))
            ws.cell(total_dst, idx).value = (round(s, 1)
                                             if c.get("field_key") in ("present_days", "monthly_days")
                                             else int(round(s)))

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out


@router.post("/salary-excel-templates/{template_id}/generate")
async def generate_workbook(template_id: str, body: GenerateIn,
                            current_user: dict = Depends(get_current_user)):
    _require_manage(current_user)
    doc = await db.salary_excel_templates.find_one({"template_id": template_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Template not found")
    month = body.month
    scope = await _resolve_scope(current_user, body.entity_id)

    pay_q = {"month": month}
    if scope is not None:
        pay_q["entity_id"] = {"$in": list(scope)}
    payrolls = await db.payroll.find(pay_q, {"_id": 0}).to_list(10000)
    pay_by_emp = {p["employee_id"]: p for p in payrolls}

    # Templated staff are included even when payroll isn't generated yet (full-month
    # figures); when a payroll record exists their earnings/days are prorated to attendance.
    emp_q = {}
    if scope is not None:
        emp_q["entity_id"] = {"$in": list(scope)}
    emps = await db.employees.find({**emp_q, "status": {"$ne": "inactive"}}, {"_id": 0}).to_list(20000)
    have = {e["employee_id"] for e in emps}
    extra_ids = [eid for eid in pay_by_emp if eid not in have]
    if extra_ids:
        emps += await db.employees.find({"employee_id": {"$in": extra_ids}}, {"_id": 0}).to_list(10000)

    t_set = await _template_entity_set(doc)
    t_applies = doc.get("applies_to") or {}
    # other locked templates (for highest-priority-wins de-dup)
    others = await db.salary_excel_templates.find(
        {"locked": True, "template_id": {"$ne": template_id}}).to_list(500)
    other_meta = [(o, await _template_entity_set(o), o.get("applies_to") or {},
                   int(o.get("priority") or 0)) for o in others]
    my_priority = int(doc.get("priority") or 0)

    chosen = []
    for e in emps:
        if not _emp_matches(e, t_applies, t_set):
            continue
        # skip if another locked template with strictly higher priority also matches
        higher = any(_emp_matches(e, oap, oset) and oprio > my_priority
                     for (_o, oset, oap, oprio) in other_meta)
        if higher:
            continue
        chosen.append(e)
    if not chosen:
        raise HTTPException(status_code=400,
                            detail="No employees match this template for the selected month.")

    chosen.sort(key=lambda e: (e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 1e9,
                               (e.get("first_name") or "").lower()))
    chosen = [e for e in chosen if pay_by_emp.get(e["employee_id"])]   # only generated payrolls
    if not chosen:
        raise HTTPException(status_code=400,
                            detail="No payroll has been generated for this template's staff for the selected month. Generate payroll first, then download.")

    md = _month_days(month)
    from routes.payroll import cla_cfg_map
    _cla_map = await cla_cfg_map([e.get("entity_id") for e in chosen])
    ov_docs = await db.salary_excel_template_overrides.find(
        {"template_id": template_id, "month": month}, {"_id": 0}).to_list(20000)
    ov_by_emp = {d["employee_id"]: d for d in ov_docs}
    staff_rows = []
    for i, e in enumerate(chosen):
        od = ov_by_emp.get(e["employee_id"]) or {}
        fv = compute_template_fv(e, month, _cla_map.get(e.get("entity_id")),
                                 od.get("overrides") or {}, md,
                                 payroll=pay_by_emp.get(e["employee_id"]))
        row, _ = compute_template_row(doc["columns"], fv, text_values(e),
                                      stat_rules_for(e, fv.get("gross_earned"), month), serial=i + 1)
        apply_cell_overrides(row, od.get("cell_overrides") or {},
                             doc["columns"], set((od.get("overrides") or {}).keys()))
        staff_rows.append(row)

    out = _render_formatted_workbook(doc, staff_rows)
    await log_audit(current_user, "export", "salary_excel_template", template_id,
                    f"Generated '{doc['name']}' salary file for {month} ({len(chosen)} staff)")
    safe = (doc.get("name") or "salary").replace(" ", "_").replace("/", "-")
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe}_{month}.xlsx"'},
    )
