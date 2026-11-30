"""Excel-uploaded salary structure templates.

HR uploads an .xlsx 'salary structure' laid out as a TABLE (header row + one
sample employee row). Columns are auto-classified:
  - field    : the header matches a known employee/payroll field (Basic, DA, ...)
               → filled per employee from master / payroll data.
  - formula  : the sample cell holds an Excel formula (=B2*0.1, =SUM(...), =IF(...))
               → recalculated per employee with the real engine (pycel).
  - constant : a literal value typed in the sample row → same for everyone.

The original workbook (with its formulas) is kept; to compute a row for one
employee we set the 'field' cells of the sample row to that employee's values and
re-evaluate every cell of that row. No current payroll logic is touched.
"""
import io
import os
import re
import math
import base64
import tempfile
import datetime as _dt
from typing import Dict, List, Optional

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string

from helpers.salary_templates import FIELD_CATALOG
from helpers.names import full_name

# ---- Mappable fields -------------------------------------------------------
TEXT_FIELDS = [
    {"key": "employee_name", "label": "Employee Name"},
    {"key": "employee_code", "label": "Employee Code / ID"},
    {"key": "designation", "label": "Designation"},
    {"key": "department", "label": "Department"},
    {"key": "category", "label": "Category"},
    {"key": "appointment_type", "label": "Appointment Type"},
]
TEXT_KEYS = {f["key"] for f in TEXT_FIELDS}
NUM_KEYS = {f["key"] for f in FIELD_CATALOG}


def mappable_fields() -> List[dict]:
    txt = [{"key": f["key"], "label": f["label"], "kind": "text"} for f in TEXT_FIELDS]
    num = [{"key": f["key"], "label": f["label"], "kind": "number"} for f in FIELD_CATALOG]
    return txt + num


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", (str(s) if s is not None else "").lower())


# Built-in formula tokens that resolve to the actual number of days in the payroll month
# (28/29/30/31) even when no column carries that value. Lets formulas prorate dynamically
# instead of hardcoding /30 or /31.
_MONTH_DAYS_TOKENS = {"daysinmonth", "daysofmonth", "monthdays", "monthlydays",
                      "noofdays", "numberofdays", "totaldaysinmonth", "calendardays"}


# header text (normalised) -> field key
SYNONYMS = {
    # text
    "name": "employee_name", "employeename": "employee_name", "empname": "employee_name",
    "staffname": "employee_name", "nameofemployee": "employee_name", "nameofstaff": "employee_name",
    "fullname": "employee_name",
    "empid": "employee_code", "employeeid": "employee_code", "employeecode": "employee_code",
    "code": "employee_code", "empcode": "employee_code", "staffid": "employee_code",
    "designation": "designation", "post": "designation", "designationpost": "designation",
    "department": "department", "dept": "department",
    "category": "category", "cat": "category",
    "appointmenttype": "appointment_type", "appointment": "appointment_type", "type": "appointment_type",
    # numeric
    "presentdays": "present_days", "payabledays": "present_days", "paiddays": "present_days",
    "days": "present_days", "workingdays": "monthly_days", "monthdays": "monthly_days",
    "monthlydays": "monthly_days", "totaldays": "monthly_days",
    "basic": "basic", "basicpay": "basic", "basicsalary": "basic", "pay": "basic", "earnedbasic": "basic",
    "agp": "agp", "academicgradepay": "agp", "gradepay": "agp",
    "da": "da", "dearnessallowance": "da", "dearness": "da",
    "hra": "hra", "houserentallowance": "hra", "houserent": "hra",
    "cla": "cla", "cityallowance": "cla", "compensatorylocalallowance": "cla",
    "hodallowance": "hod_allowance", "hod": "hod_allowance",
    "specialallowance": "special_allowance", "special": "special_allowance", "allowance": "special_allowance",
    "basicda": "basic_da", "basicplusda": "basic_da", "earnedbasicda": "basic_da",
    "arrears": "arrears", "arrear": "arrears",
    "gross": "gross_earned", "grosssalary": "gross_earned", "grosspay": "gross_earned",
    "grossearning": "gross_earned", "totalearning": "gross_earned", "totalearnings": "gross_earned",
    "pf": "pf", "providentfund": "pf", "epf": "pf",
    "professiontax": "professional_tax", "professionaltax": "professional_tax",
    "pt": "professional_tax", "ptax": "professional_tax",
    "esic": "esic", "esi": "esic",
    "buscharges": "bus_charges", "bus": "bus_charges", "transport": "bus_charges",
    "tds": "tds", "incometax": "tds", "tax": "tds",
    "advance": "advance", "loan": "advance", "advancededuction": "advance",
    "staffquarters": "staff_quarters", "quarters": "staff_quarters", "accommodation": "staff_quarters",
    "electricity": "electricity", "electricitycharges": "electricity", "electric": "electricity",
    "electriccharges": "electricity", "electriccharge": "electricity", "electricitycharge": "electricity",
    "electricitybill": "electricity", "electricbill": "electricity", "lightbill": "electricity",
    "localmart": "local_mart", "localmartdeduction": "local_mart", "mart": "local_mart", "lmart": "local_mart",
    "otherdeduction": "other_deductions", "otherdeductions": "other_deductions", "other": "other_deductions",
    "otherded": "other_deductions", "misc": "other_deductions", "miscdeduction": "other_deductions",
    "miscellaneous": "other_deductions", "miscellaneousdeduction": "other_deductions",
    "otherrecovery": "other_deductions", "recovery": "other_deductions",
    "totaldeduction": "total_deductions", "totaldeductions": "total_deductions",
    "deductions": "total_deductions", "deduction": "total_deductions",
    "net": "net", "netpay": "net", "netsalary": "net", "netpayable": "net",
    "netamount": "net", "takehome": "net",
}


def detect_field(header) -> Optional[str]:
    return SYNONYMS.get(_norm(header))


def detect_stat_role(header) -> Optional[str]:
    """Recognise a PF / PT / ESIC column from its HEADER even when it isn't the exact
    synonym (e.g. "PF 13%", "P.F 12%", "ESIC", "Prof. Tax"), so the master applicability
    rule is enforced on statutory columns that were never tagged with an explicit role."""
    n = _norm(header)
    if not n:
        return None
    core = n.rstrip("0123456789")        # drop trailing % / slab digits: pf13 -> pf
    if "esic" in n or core in ("esi",):
        return "esic"
    if core in ("pf", "epf") or core.startswith("providentfund"):
        return "pf"
    if core in ("pt", "ptax", "proftax", "professiontax", "professionaltax"):
        return "pt"
    return None


def _json_safe(v):
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat()
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)


_REF_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)(?::\$?([A-Za-z]{1,3})\$?(\d+))?")


def _normalize_uploaded(formula, pattern_row, letter_to_header, ws, month_days_coord):
    """Convert a raw Excel cell formula from the sample row into a name-based formula:
      - same-row refs (F8, M8)          -> [Header]
      - the monthly-days cell ($S$5)    -> [DAYS IN MONTH]  (dynamic month length)
      - any other off-row fixed cell    -> its literal numeric value
    Processed in a single left-to-right pass so inserted [names] are never rescanned."""
    if not isinstance(formula, str):
        return formula
    f = formula.strip()
    if f.startswith("="):
        f = f[1:]

    def _col_name(col):
        h = letter_to_header.get(col.upper())
        return f"[{h}]" if h else None

    def ref_repl(m):
        c1, r1 = m.group(1).upper(), int(m.group(2))
        if m.group(3):                                    # a range A8:B8
            c2, r2 = m.group(3).upper(), int(m.group(4))
            if r1 == pattern_row and r2 == pattern_row:
                lo, hi = sorted([column_index_from_string(c1), column_index_from_string(c2)])
                parts = []
                for ci in range(lo, hi + 1):
                    nm = _col_name(get_column_letter(ci))
                    if nm is None:
                        return m.group(0)
                    parts.append(nm)
                return ",".join(parts)
            return m.group(0)
        coord = f"{c1}{r1}"                                # a single cell
        if month_days_coord and coord == month_days_coord:
            return "[DAYS IN MONTH]"
        if r1 == pattern_row:
            nm = _col_name(c1)
            return nm if nm else m.group(0)
        try:                                              # off-row fixed cell -> its value
            val = ws[coord].value
        except Exception:
            val = None
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return repr(val)
        return "0"

    return _REF_RE.sub(ref_repl, f)


def parse_workbook(file_bytes: bytes) -> dict:
    """Detect the header row, the sample row and classify every column."""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=False)
    ws = wb.active
    max_c = min(ws.max_column or 0, 60)
    max_r = min(ws.max_row or 0, 200)

    # Header row = the row (within the first 25) with the MOST text cells across >=3 columns.
    # This beats stray label rows like "MONTHLY DAYS : 31" that carry only a cell or two.
    header_row, best = None, 0
    for r in range(1, min(max_r, 25) + 1):
        text_cells = sum(1 for c in range(1, max_c + 1)
                         if isinstance(ws.cell(r, c).value, str) and ws.cell(r, c).value.strip() != "")
        if text_cells >= 3 and text_cells > best:
            best, header_row = text_cells, r
    if not header_row:                              # fallback: first row with >=2 non-empty incl. text
        for r in range(1, min(max_r, 30) + 1):
            vals = [ws.cell(r, c).value for c in range(1, max_c + 1)]
            nonempty = [v for v in vals if v not in (None, "")]
            if len(nonempty) >= 2 and any(isinstance(v, str) for v in nonempty):
                header_row = r
                break
    if not header_row:
        raise ValueError("Could not find a header row (need a row of column titles).")

    # Monthly-days cell (e.g. "MONTHLY DAYS : 31") sitting above the header, if present.
    month_days_coord = None
    for r in range(1, header_row):
        for c in range(1, max_c + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and "day" in _norm(v) and any(k in _norm(v) for k in ("month", "total", "no")):
                for cc in range(c, max_c + 1):
                    vv = ws.cell(r, cc).value
                    if isinstance(vv, (int, float)) and not isinstance(vv, bool):
                        month_days_coord = f"{get_column_letter(cc)}{r}"
                        break
            if month_days_coord:
                break
        if month_days_coord:
            break

    pattern_row = None
    for r in range(header_row + 1, min(max_r, header_row + 60) + 1):
        vals = [ws.cell(r, c).value for c in range(1, max_c + 1)]
        if any(v not in (None, "") for v in vals):
            pattern_row = r
            break
    if not pattern_row:
        raise ValueError("Could not find a sample employee row below the header.")

    # Unique, cleaned header per column letter. Salary sheets reuse labels (a monthly-rate
    # block and an earned block both say "D. A."), so duplicates get a (2), (3)… suffix;
    # formula refs are mapped by their exact source column, so they still point correctly.
    letter_to_header = {}
    _seen = {}
    for c in range(1, max_c + 1):
        rawh = ws.cell(header_row, c).value
        if rawh in (None, ""):
            continue
        h = re.sub(r"\s+", " ", str(rawh).strip())
        key = _norm(h)
        _seen[key] = _seen.get(key, 0) + 1
        letter_to_header[get_column_letter(c)] = h if _seen[key] == 1 else f"{h} ({_seen[key]})"

    columns = []
    for c in range(1, max_c + 1):
        raw_header = ws.cell(header_row, c).value
        cell_val = ws.cell(pattern_row, c).value
        if raw_header in (None, "") and cell_val in (None, ""):
            continue
        col_letter = get_column_letter(c)
        header = letter_to_header.get(col_letter) or col_letter
        is_formula = isinstance(cell_val, str) and cell_val.startswith("=")
        if is_formula:
            norm = _normalize_uploaded(cell_val, pattern_row, letter_to_header, ws, month_days_coord)
            col = {"kind": "formula", "field_key": None, "formula": norm, "constant": None}
        else:
            fk = detect_field(header)
            if fk:
                col = {"kind": "field", "field_key": fk, "formula": None, "constant": None}
            else:
                col = {"kind": "constant", "field_key": None, "formula": None,
                       "constant": _json_safe(cell_val)}
        col.update({"index": c, "col_letter": col_letter, "header": header,
                    "sample": _json_safe(cell_val)})
        columns.append(col)

    return {"sheet_name": ws.title, "header_row": header_row, "pattern_row": pattern_row,
            "month_days_cell": month_days_coord, "columns": columns}


def text_values(emp: dict) -> Dict[str, str]:
    return {
        "employee_name": full_name(emp),
        "employee_code": emp.get("employee_id", ""),
        "designation": emp.get("designation", ""),
        "department": emp.get("department", ""),
        "category": emp.get("category", ""),
        "appointment_type": emp.get("appointment_type", ""),
    }


def _round(v):
    """Template amounts are shown in whole rupees (round half up): 2500.40 → 2500, 2500.60 → 2501."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return int(math.floor(float(v) + 0.5))
    return v


class TemplateEngine:
    """Compiles the uploaded workbook once; computes one row per employee by
    driving the sample (pattern) row's 'field' cells and re-evaluating."""

    def __init__(self, file_bytes: bytes, sheet_name: str, pattern_row: int, columns: List[dict]):
        from pycel import ExcelCompiler
        self.sheet = sheet_name
        self.prow = int(pattern_row)
        self.columns = columns
        self._tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        self._tmp.write(file_bytes)
        self._tmp.flush()
        self._tmp.close()
        self.xc = ExcelCompiler(filename=self._tmp.name)
        # Pre-evaluate every pattern-row cell so set_value can find them.
        for col in self.columns:
            self._eval(col["col_letter"])

    def _addr(self, col_letter: str) -> str:
        return f"{self.sheet}!{col_letter}{self.prow}"

    def _eval(self, col_letter: str):
        try:
            return self.xc.evaluate(self._addr(col_letter))
        except Exception:
            return None

    def compute(self, fv_num: Dict[str, float], fv_text: Dict[str, str]) -> Dict[str, object]:
        for col in self.columns:
            if col.get("kind") != "field":
                continue
            fk = col.get("field_key")
            if not fk:
                continue
            if fk in TEXT_KEYS:
                val = fv_text.get(fk, "")
            else:
                val = float(fv_num.get(fk, 0) or 0)
            try:
                self.xc.set_value(self._addr(col["col_letter"]), val)
            except Exception:
                pass
        row = {}
        for col in self.columns:
            row[col["col_letter"]] = _round(self._eval(col["col_letter"]))
        return row

    def close(self):
        try:
            os.unlink(self._tmp.name)
        except OSError:
            pass


def encode_file(file_bytes: bytes) -> str:
    return base64.b64encode(file_bytes).decode("ascii")


def decode_file(b64: str) -> bytes:
    return base64.b64decode(b64.encode("ascii"))


# ---- Name-based formula calculation ---------------------------------------
_RANGE_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?\d+:\$?([A-Za-z]{1,3})\$?\d+")
_CELL_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")


def normalize_formula(formula: Optional[str], columns: List[dict]) -> str:
    """Convert an OLD cell-letter formula (=D2+E2+F2, SUM(D2:F2)) into the name-based form
    (=[Basic]+[DA]+[HRA]). Name-based formulas (already containing '[') are returned unchanged,
    so this is safe to run repeatedly."""
    if not formula or not isinstance(formula, str):
        return formula or ""
    f = formula.strip()
    if f.startswith("="):
        f = f[1:]
    if "[" in f:                       # already name-based
        return f
    letter_to_header = {c["col_letter"].upper(): c["header"] for c in columns}

    def _hdr(letter):
        return letter_to_header.get(letter.upper())

    def repl_range(m):
        try:
            lo, hi = sorted([column_index_from_string(m.group(1).upper()),
                             column_index_from_string(m.group(2).upper())])
        except ValueError:
            return m.group(0)
        parts = []
        for ci in range(lo, hi + 1):
            h = _hdr(get_column_letter(ci))
            if h is None:
                return m.group(0)
            parts.append(f"[{h}]")
        return ",".join(parts)

    def repl_cell(m):
        h = _hdr(m.group(1))
        return f"[{h}]" if h is not None else m.group(0)

    f = _RANGE_RE.sub(repl_range, f)
    f = _CELL_RE.sub(repl_cell, f)
    return f


def _coerce_const(x):
    if x in (None, ""):
        return 0.0
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return x
    try:
        return float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return x


def compute_template_row(columns: List[dict], fv_num: Dict[str, float],
                         fv_text: Dict[str, str], stat_rules: Optional[dict] = None,
                         serial: Optional[int] = None):
    """Compute every column's value for one employee WITHOUT a spreadsheet engine.
    field    → employee value (number or text)
    constant → the fixed value
    serial   → the row's running number (1, 2, 3 …)
    formula  → evaluated by the name-based formula engine against other columns' values
    Columns whose `role` is pf/pt/esic follow the master rule in `stat_rules`
    (not applicable → 0; fixed amount set → that amount; else the formula result).
    Formulas may reference other formula columns (resolved on demand; cycles are flagged).
    Returns (row_by_col_letter, errors_by_col_letter)."""
    from helpers.formula_engine import evaluate, FormulaError
    by_letter = {c["col_letter"]: c for c in columns}
    name_idx = {}
    for c in columns:
        name_idx[_norm(c["header"])] = c["col_letter"]
        name_idx.setdefault(_norm(c["col_letter"]), c["col_letter"])
    cache, visiting, errors = {}, set(), {}

    def resolve(name):
        letter = name_idx.get(_norm(name))
        if letter is None:
            if _norm(name) in _MONTH_DAYS_TOKENS:
                return float(fv_num.get("monthly_days", 0) or 0)
            raise FormulaError(f'Unknown column "{name}"')
        return value_of(letter)

    def value_of(letter):
        if letter in cache:
            return cache[letter]
        if letter in visiting:
            raise FormulaError("Circular reference between columns")
        c = by_letter.get(letter)
        if not c:
            return 0.0
        visiting.add(letter)
        try:
            kind = c.get("kind")
            if kind == "field":
                fk = c.get("field_key")
                if fk in TEXT_KEYS:
                    v = fv_text.get(fk, "")
                else:
                    v = float(fv_num.get(fk, 0) or 0)
            elif kind == "constant":
                v = _coerce_const(c.get("constant"))
            elif kind == "serial":
                v = serial if serial is not None else ""
            elif kind == "formula":
                v = evaluate(normalize_formula(c.get("formula") or "", columns), resolve)
            else:
                v = 0.0
            role = c.get("role")
            stat_role = role if role in ("pf", "pt", "esic") else detect_stat_role(c.get("header"))
            if stat_rules and stat_role in ("pf", "pt", "esic"):
                rule = stat_rules.get(stat_role) or {}
                if not rule.get("applicable"):
                    v = 0.0
                elif stat_role == "pt":
                    v = rule.get("slab", 0.0)       # Maharashtra PT slab always wins when PT applies
                elif rule.get("fixed", 0) > 0:
                    if stat_role == "pf":
                        bd = float(fv_num.get("basic_da", 0) or 0)   # EARNED basic+DA
                        # Fixed PF holds only while earned basic+DA ≥ ₹15,000; below that
                        # (fewer paid days) → 12% of earned basic+DA.
                        v = float(math.floor(0.12 * bd + 0.5)) if 0 < bd < 15000 else rule["fixed"]
                    else:
                        v = rule["fixed"]
                # else (pf/esic applicable + no fixed): keep the computed formula/field value
        finally:
            visiting.discard(letter)
        cache[letter] = v
        return v

    row = {}
    for c in columns:
        cl = c["col_letter"]
        try:
            v = value_of(cl)
        except FormulaError as e:
            errors[cl] = str(e)
            v = None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if c.get("kind") == "field" and c.get("field_key") in ("present_days", "monthly_days"):
                row[cl] = round(v, 1)          # keep day fractions (e.g. 30.5) — never round up to a whole day
            else:
                row[cl] = _round(v)
        else:
            row[cl] = v
    return row, errors


def stale_pinned_cols(columns, field_ov_keys) -> set:
    """Col-letters of FORMULA columns that transitively reference a field column whose
    field_key is being overridden by an input edit. A value pinned on such a column goes
    stale the moment its input changes, so callers must ignore it and let the formula win."""
    keys = set(field_ov_keys or [])
    if not keys:
        return set()
    from helpers.formula_engine import extract_refs
    by_header = {_norm(c.get("header")): c for c in columns}
    tainted = {_norm(c.get("header")) for c in columns
               if c.get("kind") == "field" and c.get("field_key") in keys}
    if not tainted:
        return set()
    cache = {}

    def depends(col):
        cl = col.get("col_letter")
        if cl in cache:
            return cache[cl]
        cache[cl] = False
        if col.get("kind") != "formula":
            return False
        try:
            refs = extract_refs(col.get("formula") or "")
        except Exception:
            return False
        dep = False
        for ref in refs:
            rn = _norm(ref)
            if rn in tainted:
                dep = True
                break
            rc = by_header.get(rn)
            if rc is not None and rc is not col and rc.get("kind") == "formula" and depends(rc):
                dep = True
                break
        cache[cl] = dep
        return dep

    return {c["col_letter"] for c in columns if c.get("kind") == "formula" and depends(c)}
