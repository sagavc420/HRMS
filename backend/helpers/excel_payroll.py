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
from helpers.excel_salary import compute_template_row, text_values, TEXT_KEYS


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
             "field_key": c.get("field_key"), "role": c.get("role")} for c in template["columns"]]


# Field-catalog keys that are DERIVED (computed) and must not be hand-edited as INPUTS.
# (They can still be overridden as final cell values — see cell_overrides.)
DERIVED_KEYS = {"present_days", "monthly_days", "ctc_basic", "ctc_gross_basic",
                "ctc_da", "ctc_hra", "ctc_gross", "basic_da", "gross_earned",
                "total_deductions", "net"}

# Map a column (by explicit role, else its field_key) to a standard payroll figure so the
# Payroll records table / stat cards / reports can reflect the TEMPLATE's own numbers.
_ROLE_BY_FIELDKEY = {
    "gross_earned": "gross", "ctc_gross": "gross",
    "net": "net", "total_deductions": "deductions",
    "basic": "basic", "ctc_basic": "basic",
    "da": "da", "hra": "hra", "present_days": "present_days",
}


def mapped_financials(cols: list, row: dict) -> dict:
    """Pick out {basic,da,hra,gross,deductions,net,present_days} from a template row using each
    column's explicit `role` (preferred) or its field_key, so other screens can show the same
    figures the template sheet shows."""
    m = {}
    for c in cols:
        r = c.get("role")
        if r and r not in m:
            v = row.get(c["col_letter"])
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                m[r] = v
    for c in cols:
        r = _ROLE_BY_FIELDKEY.get(c.get("field_key"))
        if r and r not in m:
            v = row.get(c["col_letter"])
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                m[r] = v
    return m


def _f(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def stat_rules_for(emp: dict, gross: float = 0.0, month: Optional[str] = None) -> dict:
    """PF / PT / ESIC decision from the employee MASTER.
    PF / ESIC: not applicable -> 0; applicable + a fixed master amount -> that amount;
               applicable + 0 -> fall back to the template's own formula.
    PT: not applicable -> 0; applicable -> the Maharashtra gender/gross/February slab (a fixed
        master amount is intentionally IGNORED so every template uses the statutory slab)."""
    from helpers.salary_master import compute_profession_tax_slab
    exempt_pt = bool(emp.get("is_handicapped") or emp.get("is_senior_citizen"))
    pt_applicable = bool(emp.get("pt_applicable", True)) and not exempt_pt
    pt_slab = compute_profession_tax_slab(float(gross or 0), emp.get("gender"), month) if pt_applicable else 0.0
    return {
        "pf":   {"applicable": bool(emp.get("pf_applicable", True)),  "fixed": _f(emp.get("provident_fund"))},
        "pt":   {"applicable": pt_applicable, "fixed": _f(emp.get("profession_tax")), "slab": pt_slab},
        "esic": {"applicable": bool(emp.get("esic_applicable", False)), "fixed": _f(emp.get("esic"))},
    }


def apply_cell_overrides(row: dict, cell_ov: Optional[dict],
                         columns: Optional[list] = None,
                         field_ov_keys: Optional[set] = None) -> dict:
    """Overlay HR's final per-cell edits (by column letter) onto a computed row. A manual value
    wins over the formula/derived result so any last-minute adjustment sticks.

    A value pinned on a FORMULA column goes STALE once one of its inputs is edited via a field
    override (e.g. pinned Total Deduction = 1090, then Other Deduction raised to 5000). When
    `columns` + `field_ov_keys` are supplied, such stale pins are ignored so the formula wins
    and the sheet stays internally consistent (Total matches Net)."""
    if not cell_ov:
        return row
    skip = set()
    if columns is not None and field_ov_keys:
        from helpers.excel_salary import stale_pinned_cols
        skip = stale_pinned_cols(columns, field_ov_keys)
    for cl, v in cell_ov.items():
        if cl in skip or v in (None, ""):
            continue
        try:
            row[cl] = float(v)
        except (TypeError, ValueError):
            pass
    return row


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
    """Deprecated: template sheets now read the actual generated payroll record directly
    (see compute_template_fv). Kept only to avoid breaking any external import."""
    return dict(p_full)


def compute_template_fv(emp: dict, month: str, cla_cfg: Optional[dict],
                        overrides: Optional[dict], md: float,
                        payroll: Optional[dict] = None) -> dict:
    """Field values for ONE template employee. When a generated payroll record exists, the
    template sheet uses its ACTUAL earned figures (basic/da/hra, present & payable days,
    deductions, net) so it matches the real payroll exactly — the same source the standard
    payroll sheet reads. Only when payroll isn't generated yet do we fall back to the
    full-month master synth (so the row can still be previewed). HR edits applied last."""
    from routes.salary_templates import _synth_payroll
    p_synth, ctc, _md = _synth_payroll(emp, month, cla_cfg)
    p = dict(payroll) if payroll else p_synth
    fv = field_values(emp, p, ctc, _md)
    return _apply_overrides(fv, overrides)


async def template_mapped_by_emp(month: str, emps: List[dict], payroll_by_emp: dict) -> dict:
    """{employee_id: mapped figures} for every template-claimed employee for `month`, using the
    same compute path (incl. HR field + cell overrides) as the on-screen template sheet. Lets
    reports/statements show the TEMPLATE's own numbers instead of the raw payroll record."""
    assign, _ = await assign_excel_templates(emps)
    if not assign:
        return {}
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
    out = {}
    for g in groups.values():
        t = g["tmpl"]
        _cols, rows, _tot = build_template_rows(t, g["emps"], payroll_by_emp, month, "payroll",
                                                cla_map, ov_index.get(t["template_id"]))
        for r in rows:
            out[r["employee_id"]] = r.get("mapped") or {}
    return out


def build_template_rows(template: dict, emps: List[dict], payroll_by_emp: dict,
                        month: str, mode: str, cla_map: dict,
                        overrides_by_emp: Optional[dict] = None) -> Tuple[list, list, dict]:
    """Compute (columns, rows, totals) for one template's employees.
    Only staff WITH a generated payroll record for the month are listed (no pre-generation
    preview). mode='payroll' applies HR edits — both input-field edits (feed formulas) and
    final per-cell edits (a typed value wins); mode='live' ignores edits. Each row carries
    `mapped` (basic/gross/deductions/net/present_days) and PF/PT/ESIC follow the master rule."""
    cols = template["columns"]
    rows = []
    md = _month_days(month)
    ov_map = overrides_by_emp or {}
    pub_cols = _public_columns(template)
    for e in emps:
        pr = payroll_by_emp.get(e["employee_id"])
        if not pr:
            continue                       # don't preview un-generated staff
        cla_cfg = cla_map.get(e.get("entity_id"))
        od = ov_map.get(e["employee_id"]) if mode != "live" else None
        field_ov = (od or {}).get("field") or {}
        cell_ov = (od or {}).get("cell") or {}
        pr_for_calc = pr if mode != "live" else None
        fv = compute_template_fv(e, month, cla_cfg, field_ov, md, payroll=pr_for_calc)
        row, _ = compute_template_row(cols, fv, text_values(e),
                                      stat_rules_for(e, fv.get("gross_earned"), month), serial=len(rows) + 1)
        apply_cell_overrides(row, cell_ov, cols, set(field_ov.keys()))
        rows.append({"employee_id": e["employee_id"], "name": full_name(e),
                     "values": row, "generated": True,
                     "mapped": mapped_financials(pub_cols, row)})

    totals = {}
    for c in cols:
        if c["kind"] == "field" and c.get("field_key") in TEXT_KEYS:
            continue
        nums = [r["values"].get(c["col_letter"]) for r in rows]
        nums = [v for v in nums if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums:
            totals[c["col_letter"]] = int(round(sum(nums)))
    return pub_cols, rows, totals
