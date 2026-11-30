"""Full-month master salary calculation — the SAME formulas payroll uses, with no proration.

Used by the editable Employee Master grid so what HR sees while typing is exactly what
payroll will compute at month end. `routes/payroll.py` imports the two slab helpers from
here so there is only ONE definition of each rule.

Rules confirmed by SGI HR:
  Gross Basic = Basic + AGP
  DA          = Gross Basic × DA%          (when DA% set, else the stored DA amount)
  HRA         = 10% of Gross Basic         (when DA% set, else the stored HRA amount)
  CLA         = ₹800 Teaching / ₹400 Non-Teaching (fixed by category)
  GROSS       = Gross Basic + DA + HRA + CLA + HOD + Special + Other allowance
  PF          = stored amount, else 12% of (Gross Basic + DA) capped at ₹15,000 → max ₹1,800
  PF employer = 13% of the same capped base
  Prof. Tax   = NIL for handicapped / senior citizen; else stored, else gender slab on GROSS
  ESIC        = stored, else 0.75% of GROSS (rounded up) when applicable and GROSS ≤ ₹21,000
  NET         = GROSS − (PF + ESIC + PT + TDS + Bus + Accommodation + Local Mart + Other)
Consolidated staff: GROSS = the consolidated amount, no breakdown components.
"""
import math
from typing import Optional


DEFAULT_CLA = {"enabled": True, "teaching": 800.0, "non_teaching": 400.0}


def cla_amount(emp: dict, cla_cfg: Optional[dict] = None) -> float:
    """CLA for one employee given a per-institute config.
    Config: {enabled: bool, teaching: float, non_teaching: float}. None → default 800/400."""
    cfg = cla_cfg or DEFAULT_CLA
    if not cfg.get("enabled", True):
        return 0.0
    is_non = "non" in (emp.get("category") or "").lower()
    val = cfg.get("non_teaching") if is_non else cfg.get("teaching")
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


def round_half(amount: float) -> float:
    """₹112.49 → ₹112, ₹112.50 → ₹113."""
    return float(math.floor(amount + 0.5))


def compute_pf_slab(basic_plus_da: float) -> float:
    """12% of (Gross Basic + DA) capped at the ₹15,000 wage ceiling."""
    if basic_plus_da <= 0:
        return 0
    return round_half(min(basic_plus_da, 15000.0) * 0.12)


def compute_profession_tax_slab(gross_salary: float, gender: Optional[str] = None,
                                month: Optional[str] = None) -> float:
    """Maharashtra Profession Tax slabs (gender-based).
       Male:   ≤7500 → 0 | 7501–10000 → 175 | >10000 → 200 (February → 300)
       Female: ≤25000 → 0 | >25000 → 200 (February → 300)
    """
    is_feb = bool(month and str(month).endswith("-02"))
    g = (gender or "male").strip().lower()
    if g == "female":
        if gross_salary <= 25000:
            return 0
        return 300.0 if is_feb else 200.0
    if gross_salary > 10000:
        return 300.0 if is_feb else 200.0
    if 7501 <= gross_salary <= 10000:
        return 175.0
    return 0


def _f(emp: dict, key: str) -> float:
    try:
        return float(emp.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def compute_master_salary(emp: dict, month: Optional[str] = None, cla_cfg: Optional[dict] = None) -> dict:
    """Full-month (un-prorated) salary figures for one employee master record.

    cla_cfg (per-institute) controls CLA: {enabled, teaching, non_teaching}.
    When None, the default ₹800 Teaching / ₹400 Non-Teaching applies."""
    consolidated = (emp.get("salary_type") or "breakdown").lower() == "consolidated"

    if consolidated:
        gross_basic = da = hra = cla = 0.0
        gross = _f(emp, "consolidated_salary")
        pf = pf_employer = 0.0
    else:
        gross_basic = _f(emp, "basic_salary") + _f(emp, "agp")
        da_pct = _f(emp, "da_percentage")
        if da_pct > 0:
            da = round(gross_basic * da_pct / 100.0, 2)
            entered_hra = _f(emp, "hra")
            hra = entered_hra if entered_hra > 0 else round(gross_basic * 0.10, 2)
        else:
            da = _f(emp, "da")
            hra = _f(emp, "hra")
        cla = cla_amount(emp, cla_cfg)
        special = _f(emp, "special_allowance")
        other = _f(emp, "other_allowance")
        if special <= 0 and other > 0:          # legacy records kept Special under Other
            special, other = other, 0.0
        gross = round(gross_basic + da + hra + cla + _f(emp, "hod_allowance") + special + other, 2)
        pf_stored = _f(emp, "provident_fund")
        _bd = gross_basic + da
        if pf_stored > 0:
            # Fixed PF holds only while basic+DA ≥ ₹15,000; below that → 12% of basic+DA.
            pf = round_half(0.12 * _bd) if 0 < _bd < 15000 else pf_stored
        elif emp.get("pf_applicable", True):
            pf = compute_pf_slab(_bd)
        else:
            pf = 0.0
        pf_employer = round_half(min(gross_basic + da, 15000.0) * 0.13) if pf > 0 else 0.0

    pt_stored = _f(emp, "profession_tax")
    if emp.get("is_handicapped") or emp.get("is_senior_citizen"):
        profession_tax = 0.0
    elif pt_stored > 0:
        profession_tax = pt_stored
    elif emp.get("pt_applicable", True):
        profession_tax = compute_profession_tax_slab(gross, emp.get("gender"), month)
    else:
        profession_tax = 0.0

    esic_stored = _f(emp, "esic")
    if esic_stored > 0:
        esic = esic_stored
        esic_employer = float(math.ceil(gross * 0.0325))
    elif emp.get("esic_applicable") and 0 < gross <= 21000:
        esic = float(math.ceil(gross * 0.0075))
        esic_employer = float(math.ceil(gross * 0.0325))
    else:
        esic = esic_employer = 0.0

    fixed = (_f(emp, "tds") + _f(emp, "bus") + _f(emp, "accommodation")
             + _f(emp, "localmart") + _f(emp, "other_deduction"))
    total_deductions = round(pf + esic + profession_tax + fixed, 2)
    return {
        "gross_basic": round(gross_basic, 2),
        "da_amount": round(da, 2),
        "hra_amount": round(hra, 2),
        "cla_amount": round(cla, 2),
        "gross_salary": round(gross, 2),
        "pf_amount": round(pf, 2),
        "pf_employer": round(pf_employer, 2),
        "profession_tax_amount": round(profession_tax, 2),
        "esic_amount": round(esic, 2),
        "esic_employer": round(esic_employer, 2),
        "other_deductions_fixed": round(fixed, 2),
        "total_deductions": total_deductions,
        "net_salary": round(gross - total_deductions, 2),
    }
