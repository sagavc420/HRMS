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
from openpyxl.utils import get_column_letter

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
    "localmart": "local_mart", "localmartdeduction": "local_mart", "mart": "local_mart",
    "totaldeduction": "total_deductions", "totaldeductions": "total_deductions",
    "deductions": "total_deductions", "deduction": "total_deductions",
    "net": "net", "netpay": "net", "netsalary": "net", "netpayable": "net",
    "netamount": "net", "takehome": "net",
}


def detect_field(header) -> Optional[str]:
    return SYNONYMS.get(_norm(header))


def _json_safe(v):
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat()
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)


def parse_workbook(file_bytes: bytes) -> dict:
    """Detect the header row, the sample row and classify every column."""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=False)
    ws = wb.active
    max_c = min(ws.max_column or 0, 60)
    max_r = min(ws.max_row or 0, 200)

    header_row = None
    for r in range(1, min(max_r, 30) + 1):
        vals = [ws.cell(r, c).value for c in range(1, max_c + 1)]
        nonempty = [v for v in vals if v not in (None, "")]
        if len(nonempty) >= 2 and any(isinstance(v, str) for v in nonempty):
            header_row = r
            break
    if not header_row:
        raise ValueError("Could not find a header row (need a row of column titles).")

    pattern_row = None
    for r in range(header_row + 1, min(max_r, header_row + 60) + 1):
        vals = [ws.cell(r, c).value for c in range(1, max_c + 1)]
        if any(v not in (None, "") for v in vals):
            pattern_row = r
            break
    if not pattern_row:
        raise ValueError("Could not find a sample employee row below the header.")

    columns = []
    for c in range(1, max_c + 1):
        raw_header = ws.cell(header_row, c).value
        cell_val = ws.cell(pattern_row, c).value
        if raw_header in (None, "") and cell_val in (None, ""):
            continue
        col_letter = get_column_letter(c)
        header = str(raw_header).strip() if raw_header not in (None, "") else col_letter
        is_formula = isinstance(cell_val, str) and cell_val.startswith("=")
        if is_formula:
            col = {"kind": "formula", "field_key": None, "formula": cell_val, "constant": None}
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

    return {"sheet_name": ws.title, "header_row": header_row,
            "pattern_row": pattern_row, "columns": columns}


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
