"""Shared logic for applying LOCKED Excel salary templates to payroll:
 - which locked template "claims" each employee (highest priority wins),
 - excluding those employees from the normal payroll sheet/reports,
 - building each template's on-screen / downloadable rows from payroll or live master data.

Kept free of top-level route imports to avoid circular imports; payroll / salary_templates
helpers are imported lazily inside the compute function.
"""
import calendar
from typing import Optional, List, Dict, Tuple

from database import db
from helpers.entity_tree import get_descendant_entity_ids
from helpers.names import full_name
from helpers.salary_templates import field_values
from helpers.excel_salary import TemplateEngine, text_values, decode_file, TEXT_KEYS


def _month_days(month: Optional[str]) -> float:
    try:
        if month and len(month) >= 7:
            return float(calendar.monthrange(int(month[:4]), int(month[5:7]))[1])
    except (ValueError, TypeError):
        pass
    return 31.0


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


async def _template_entity_set(tmpl: dict) -> Optional[set]:
    ents = [e for e in (tmpl.get("entity_ids") or []) if e]
    if not ents:
        return None
    s = set()
    for e in ents:
        s |= set(await get_descendant_entity_ids(e))
    return s


async def load_locked_excel_templates() -> list:
    return await db.salary_excel_templates.find({"locked": True}).to_list(500)


async def assign_excel_templates(emps: List[dict]) -> Tuple[Dict[str, dict], list]:
    """Map employee_id → the highest-priority LOCKED Excel template that claims them.
    Returns (assignment, all_locked_templates)."""
    tmpls = await load_locked_excel_templates()
    if not tmpls or not emps:
        return {}, tmpls
    meta = []
    for t in tmpls:
        meta.append((t, await _template_entity_set(t), t.get("applies_to") or {}, int(t.get("priority") or 0)))
    assign: Dict[str, dict] = {}
    for e in emps:
        best, best_pri = None, None
        for (t, eset, applies, pri) in meta:
            if _emp_matches(e, applies, eset):
                if best is None or pri > best_pri:
                    best, best_pri = t, pri
        if best is not None:
            assign[e["employee_id"]] = best
    return assign, tmpls


async def covered_employee_ids(emps: List[dict]) -> set:
    """Employee ids claimed by some locked Excel template (for exclusion from normal sheets)."""
    assign, _ = await assign_excel_templates(emps)
    return set(assign.keys())


def _public_columns(template: dict) -> list:
    return [{"col_letter": c["col_letter"], "header": c["header"], "kind": c["kind"],
             "field_key": c.get("field_key")} for c in template["columns"]]


# Field-catalog keys that are DERIVED (computed) and must not be hand-edited as inputs.
DERIVED_KEYS = {"present_days", "monthly_days", "ctc_basic", "ctc_gross_basic",
                "ctc_da", "ctc_hra", "ctc_gross", "basic_da", "gross_earned",
                "total_deductions", "net"}


def _apply_overrides(fv: dict, overrides: Optional[dict]) -> dict:
    """Overlay HR's per-month edits onto the computed field values (numeric inputs only)."""
    if not overrides:
        return fv
    for k, v in overrides.items():
        if k in DERIVED_KEYS or k not in fv or isinstance(fv.get(k), str):
            continue
        if v in (None, ""):
            continue
        try:
            fv[k] = float(v)
        except (TypeError, ValueError):
            pass
    return fv


def _prorate_to_attendance(p_full: dict, payroll: dict, md_full: float) -> dict:
    """Scale a full-month synth payroll down to the actual payable days of a generated
    payroll record, so a templated staff member who was present fewer days is paid pro-rata."""
    month_days = float(payroll.get("month_days") or payroll.get("working_days") or md_full or 31)
    payable = payroll.get("payable_days")
    if payable in (None, ""):
        payable = payroll.get("present_days")
    payable = float(payable if payable not in (None, "") else month_days)
    present = payroll.get("present_days")
    present = float(present if present not in (None, "") else payable)
    factor = (payable / month_days) if month_days else 1.0
    p = dict(p_full)
    for k in ("basic_salary", "da", "hra", "cla", "hod_allowance", "special_allowance", "gross_salary"):
        if p.get(k):
            p[k] = round(float(p[k]) * factor, 2)
    p["agp"] = None  # let field_values prorate A.G.P. from CTC by present/month days
    p["payable_days"] = payable
    p["present_days"] = present
    p["month_days"] = month_days
    return p


def compute_template_fv(emp: dict, month: str, cla_cfg: Optional[dict],
                        overrides: Optional[dict], md: float,
                        payroll: Optional[dict] = None) -> dict:
    """Field values for ONE template employee, built from the SAME master-based path as the
    template preview (so a generated template sheet matches the preview). When a generated
    payroll record is given, earnings/days are prorated to its actual payable days. HR edits
    (overrides) are applied last."""
    from routes.salary_templates import _synth_payroll
    p, ctc, _md = _synth_payroll(emp, month, cla_cfg)
    if payroll:
        p = _prorate_to_attendance(p, payroll, _md)
    fv = field_values(emp, p, ctc, _md)
    return _apply_overrides(fv, overrides)


def build_template_rows(template: dict, emps: List[dict], payroll_by_emp: dict,
                        month: str, mode: str, cla_map: dict,
                        overrides_by_emp: Optional[dict] = None) -> Tuple[list, list, dict]:
    """Compute (columns, rows, totals) for one template's employees.
    Both modes compute from the employee's master salary (same as the preview) so the
    numbers always match. mode='payroll' also applies any per-month HR edits; mode='live'
    recalculates fresh from master, ignoring edits."""
    cols = template["columns"]
    engine = TemplateEngine(decode_file(template["file_b64"]), template["sheet_name"],
                            template["pattern_row"], cols)
    rows = []
    md = _month_days(month)
    ov_map = overrides_by_emp or {}
    try:
        for e in emps:
            # Templated staff are shown even when their payroll isn't generated yet
            # (full-month figures, flagged generated=False). When a payroll record exists,
            # earnings/days are prorated to its actual payable days.
            pr = payroll_by_emp.get(e["employee_id"])
            cla_cfg = cla_map.get(e.get("entity_id"))
            ov = ov_map.get(e["employee_id"]) if mode != "live" else None
            pr_for_calc = pr if mode != "live" else None
            fv = compute_template_fv(e, month, cla_cfg, ov, md, payroll=pr_for_calc)
            row = engine.compute(fv, text_values(e))
            rows.append({"employee_id": e["employee_id"], "name": full_name(e),
                         "values": row, "generated": bool(pr)})
    finally:
        engine.close()

    totals = {}
    for c in cols:
        if c["kind"] == "field" and c.get("field_key") in TEXT_KEYS:
            continue
        nums = [r["values"].get(c["col_letter"]) for r in rows]
        nums = [v for v in nums if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums:
            totals[c["col_letter"]] = int(round(sum(nums)))
    return _public_columns(template), rows, totals
