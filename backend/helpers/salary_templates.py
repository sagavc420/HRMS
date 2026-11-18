"""Salary-sheet templates — resolve each template "head" (column) into a value
for a given employee + generated payroll record.

A template is a named, ordered list of heads assigned to one or more appointment
types. Each head gets its value from one of:
  - field   : a built-in payroll / CTC field (see FIELD_CATALOG)
  - formula : a percentage of a base amount (e.g. ESIC 3.25% of gross)
  - fixed   : a per-employee amount (override) else the head's default_amount
  - manual  : same storage as fixed; label hint that HR fills it in

The caller (routes/salary_reports.py) already has the employee doc, the generated
payroll record `p`, and the CTC block from routes.payroll._ctc_components.
"""
from typing import List, Dict, Optional

# Built-in fields a head can read. bucket is the default bucket when the head is
# created from this field (the builder still lets HR override the bucket).
FIELD_CATALOG = [
    {"key": "present_days", "label": "Present / Payable Days", "bucket": "info"},
    {"key": "monthly_days", "label": "Monthly Days", "bucket": "info"},
    {"key": "ctc_basic", "label": "Basic / Pay (fixed CTC)", "bucket": "earning"},
    {"key": "ctc_gross_basic", "label": "Basic + AGP (fixed)", "bucket": "earning"},
    {"key": "ctc_da", "label": "D.A. (fixed CTC)", "bucket": "earning"},
    {"key": "ctc_hra", "label": "H.R.A. (fixed CTC)", "bucket": "earning"},
    {"key": "ctc_gross", "label": "Gross Salary (fixed CTC)", "bucket": "earning"},
    {"key": "basic", "label": "Basic (earned)", "bucket": "earning"},
    {"key": "agp", "label": "A.G.P. (earned)", "bucket": "earning"},
    {"key": "da", "label": "D.A. (earned)", "bucket": "earning"},
    {"key": "hra", "label": "H.R.A. (earned)", "bucket": "earning"},
    {"key": "cla", "label": "C.L.A. (earned)", "bucket": "earning"},
    {"key": "hod_allowance", "label": "H.O.D. Allowance", "bucket": "earning"},
    {"key": "special_allowance", "label": "Special Allowance", "bucket": "earning"},
    {"key": "basic_da", "label": "Basic + D.A. (earned)", "bucket": "earning"},
    {"key": "arrears", "label": "Arrears", "bucket": "earning"},
    {"key": "gross_earned", "label": "Gross Salary (earned)", "bucket": "earning"},
    {"key": "pf", "label": "Provident Fund", "bucket": "deduction"},
    {"key": "professional_tax", "label": "Profession Tax", "bucket": "deduction"},
    {"key": "esic", "label": "ESIC", "bucket": "deduction"},
    {"key": "bus_charges", "label": "Bus Charges", "bucket": "deduction"},
    {"key": "tds", "label": "TDS", "bucket": "deduction"},
    {"key": "advance", "label": "Advance", "bucket": "deduction"},
    {"key": "staff_quarters", "label": "Staff Quarters", "bucket": "deduction"},
    {"key": "electricity", "label": "Electricity", "bucket": "deduction"},
    {"key": "local_mart", "label": "Local Mart Deduction", "bucket": "deduction"},
    {"key": "other_deductions", "label": "Other Deduction", "bucket": "deduction"},
    {"key": "total_deductions", "label": "Total Deduction", "bucket": "info"},
    {"key": "net", "label": "Net Payable", "bucket": "info"},
]
FIELD_KEYS = {f["key"] for f in FIELD_CATALOG}

# Bases a percentage formula can be applied to.
FORMULA_BASES = [
    {"key": "gross_earned", "label": "Gross Salary (earned)"},
    {"key": "ctc_gross", "label": "Gross Salary (fixed CTC)"},
    {"key": "basic_da", "label": "Basic + D.A. (earned)"},
    {"key": "basic", "label": "Basic (earned)"},
    {"key": "ctc_gross_basic", "label": "Basic + AGP (fixed)"},
]


def field_values(emp: dict, p: dict, ctc: dict, monthly_days: float) -> Dict[str, float]:
    """All built-in field values for one employee's month."""
    basic_e = float(p.get("basic_salary") or 0)
    da_e = float(p.get("da") or 0)
    present = float(p.get("payable_days") or p.get("present_days") or 0)
    md = float(p.get("month_days") or p.get("working_days") or monthly_days or 0)
    # Earned A.G.P.: use the stored value if payroll carries one, else prorate the CTC A.G.P.
    if p.get("agp") not in (None, ""):
        agp_e = float(p.get("agp"))
    elif md:
        agp_e = round(float(ctc.get("agp", 0)) * present / md, 2)
    else:
        agp_e = float(ctc.get("agp", 0))
    return {
        "present_days": present,
        "monthly_days": md,
        "ctc_basic": ctc.get("pay", 0), "ctc_gross_basic": ctc.get("gross_basic", 0),
        "ctc_da": ctc.get("da", 0), "ctc_hra": ctc.get("hra", 0), "ctc_gross": ctc.get("gross", 0),
        "basic": basic_e, "agp": agp_e, "da": da_e, "hra": float(p.get("hra") or 0),
        "cla": float(p.get("cla") or 0), "hod_allowance": float(p.get("hod_allowance") or 0),
        "special_allowance": float(p.get("special_allowance") or p.get("allowance") or 0),
        "basic_da": basic_e + da_e, "arrears": float(p.get("arrears") or 0),
        "gross_earned": float(p.get("gross_salary") or 0),
        "pf": float(p.get("pf") or 0), "professional_tax": float(p.get("professional_tax") or 0),
        "esic": float(p.get("esi") or 0), "bus_charges": float(p.get("bus_charges") or 0),
        "tds": float(p.get("tds") or 0), "advance": float(p.get("advance") or 0),
        "staff_quarters": float(p.get("staff_quarters") or 0),
        "electricity": float(p.get("electricity") or 0),
        "local_mart": float(p.get("local_mart_deduction") or 0),
        "other_deductions": float(p.get("other_deductions") or 0),
        "total_deductions": float(p.get("total_deductions") or 0),
        "net": float(p.get("net_salary") or 0),
    }


def head_value(head: dict, fv: Dict[str, float], overrides: Optional[dict],
               monthly_days: float) -> float:
    """Resolve one head to a number for one employee."""
    st = (head.get("source_type") or "fixed").lower()
    if st == "none":
        return 0.0
    if st == "field":
        return round(float(fv.get(head.get("field_key") or "", 0.0) or 0), 2)
    if st == "formula":
        base = float(fv.get(head.get("formula_base") or "gross_earned", 0.0) or 0)
        return round(base * float(head.get("formula_percent") or 0) / 100.0, 2)
    # fixed / manual — per-employee override else the head default
    ov = (overrides or {}).get(head.get("head_id"))
    val = float(ov) if ov not in (None, "") else float(head.get("default_amount") or 0)
    if head.get("prorate") and (head.get("bucket") == "earning") and monthly_days:
        present = float(fv.get("present_days") or 0)
        val = val * present / float(monthly_days)
    return round(val, 2)


def visible_heads(template: dict) -> List[dict]:
    """Heads shown as columns — a 'none' (Not applicable) head stays in the template
    definition so HR can toggle it back, but is omitted from the generated sheet."""
    return [h for h in (template.get("heads") or [])
            if (h.get("source_type") or "").lower() != "none"]


def resolve_row(template: dict, emp: dict, p: dict, ctc: dict,
                monthly_days: float, overrides: Optional[dict], name: str) -> dict:
    """{name, designation, values:{head_id: number}} for the templated statement."""
    fv = field_values(emp, p, ctc, monthly_days)
    values = {}
    for h in visible_heads(template):
        values[h["head_id"]] = head_value(h, fv, overrides, monthly_days)
    return {"name": name, "designation": emp.get("designation", ""), "values": values}


def template_for_appointment(templates: List[dict], appt_type: str) -> Optional[dict]:
    """First active template whose appointment_types contains this appointment type."""
    a = (appt_type or "").strip().lower()
    if not a:
        return None
    for t in templates:
        if t.get("is_active") is False:
            continue
        for at in (t.get("appointment_types") or []):
            if (at or "").strip().lower() == a:
                return t
    return None


def template_for_employee(templates: List[dict], emp: dict, entity_chain: set,
                          require_locked: bool = True) -> Optional[dict]:
    """Best salary template for one employee.

    Matched on the employee's INSTITUTE (entity_chain = {entity_id} ∪ its ancestors)
    and APPOINTMENT TYPE. A template with no entity_ids applies to every institute;
    with no appointment_types, to every type. The most specific match wins (exact
    institute beats campus-wide; a type match beats type-agnostic). When
    require_locked, only finalised (locked) templates drive payroll generation.
    """
    appt = (emp.get("appointment_type") or "").strip().lower()
    chain = {e for e in (entity_chain or set()) if e}
    best, best_score = None, -1
    for t in templates:
        if require_locked and not t.get("locked"):
            continue
        if not require_locked and t.get("is_active") is False:
            continue
        ents = {e for e in (t.get("entity_ids") or []) if e}
        if ents and not (chain & ents):
            continue
        appts = {(a or "").strip().lower() for a in (t.get("appointment_types") or []) if a}
        if appts and appt not in appts:
            continue
        score = (2 if ents else 0) + (1 if appts else 0)
        if score > best_score:
            best, best_score = t, score
    return best
