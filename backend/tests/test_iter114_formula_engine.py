# Iter 114: name-based formula engine, preview-draft errors, payroll-view, formatted download, migration
import io
import os
import sys
import copy
import pytest
import requests
import openpyxl

sys.path.insert(0, "/app/backend")
BASE_URL = os.environ.get('REACT_APP_BACKEND_URL').rstrip('/')
ENT, MONTH, TID = "entity_a1b1dc51", "2026-05", "tmpl_fixture_test2"


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"})
    if r.status_code != 200:
        pytest.skip("login failed")
    j = r.json()
    sess.headers["Authorization"] = "Bearer " + (j.get("token") or j.get("access_token"))
    return sess


@pytest.fixture(scope="module")
def tmpl(s):
    lst = s.get(f"{BASE_URL}/api/salary-excel-templates").json()
    lst = lst if isinstance(lst, list) else lst.get("templates", [])
    return [x for x in lst if x["template_id"] == TID][0]


def _draft(s, tmpl, overrides, emp="EMP_FIX27"):
    cols = copy.deepcopy(tmpl["columns"])
    for c in cols:
        if c["col_letter"] in overrides:
            c["kind"] = "formula"
            c["formula"] = overrides[c["col_letter"]]
    r = s.post(f"{BASE_URL}/api/salary-excel-templates/{TID}/preview-draft", json={"employee_id": emp, "columns": cols})
    assert r.status_code == 200, r.text
    return r.json()


# Migration: Fixture2 formulas are name-based
def test_migration_name_based(tmpl):
    f = {c["col_letter"]: c.get("formula") for c in tmpl["columns"]}
    assert (f["G"] or "").lstrip("=") == "[Basic]+[DA]+[HRA]"
    assert (f["H"] or "").lstrip("=") == "[Gross]"


# preview-draft: Gross = Basic+DA+HRA, response shape
def test_draft_gross_sum(s, tmpl):
    d = _draft(s, tmpl, {"G": "[Basic]+[DA]+[HRA]"})
    assert set(d) >= {"values", "errors", "employee"}
    v = d["values"]
    assert v["G"] == v["D"] + v["E"] + v["F"]
    assert d["errors"] == {}
    assert d["employee"]["employee_id"] == "EMP_FIX27"


# unknown column -> errors map entry, not a crash
def test_draft_unknown_column(s, tmpl):
    d = _draft(s, tmpl, {"H": "[NoSuch]"})
    assert "H" in d["errors"] and "NoSuch" in d["errors"]["H"]
    assert d["values"]["H"] is None
    assert "G" not in d["errors"]


# IF / MIN / MAX / SUM / ROUND
def test_draft_functions(s, tmpl):
    d = _draft(s, tmpl, {"H": "IF([Basic]>15000, 1800, [Basic]*12%)"})
    v = d["values"]
    exp = 1800 if v["D"] > 15000 else round(v["D"] * 0.12)
    assert v["H"] == exp
    for f, fn in [("MIN([Basic],[DA])", lambda v: min(v["D"], v["E"])),
                  ("MAX([Basic],[DA])", lambda v: max(v["D"], v["E"])),
                  ("SUM([Basic],[DA],[HRA])", lambda v: v["D"] + v["E"] + v["F"]),
                  ("ROUND([Basic]/3, 0)", lambda v: int(v["D"] / 3 + 0.5))]:
        d = _draft(s, tmpl, {"H": f})
        assert d["errors"] == {}, (f, d["errors"])
        assert d["values"]["H"] == fn(d["values"]), f


# division by zero -> error
def test_draft_div_zero(s, tmpl):
    d = _draft(s, tmpl, {"H": "[Basic]/0"})
    assert "H" in d["errors"] and "zero" in d["errors"]["H"].lower()


# syntax error / circular reference
def test_draft_syntax_and_cycle(s, tmpl):
    d = _draft(s, tmpl, {"H": "[Basic]+*"})
    assert "H" in d["errors"]
    d = _draft(s, tmpl, {"G": "[Net]", "H": "[Gross]"})
    assert "G" in d["errors"] or "H" in d["errors"]


# payroll-view numbers
def test_payroll_view_numbers(s):
    d = s.get(f"{BASE_URL}/api/salary-excel-templates/payroll-view", params={"entity_id": ENT, "month": MONTH}).json()
    t = [x for x in d["templates"] if x["template_id"] == TID][0]
    assert t["name"] == "Fixture2"
    rows = {r["employee_id"]: r for r in t["rows"]}
    assert len(rows) == 2                       # only generated staff (NOPAY excluded)
    v = rows["EMP_FIX27"]["values"]
    # basic=23000 is an input override feeding Gross, so a stale pin on Gross (formula col) is
    # ignored and Gross recomputes consistently (23000+4413+2206=29619), matching Net.
    assert (v["B"], v["D"], v["G"], v["H"]) == (27, 23000, 29619, 29619)
    m = rows["EMP_FIX27"]["mapped"]
    for k in ["gross", "net", "basic", "da", "hra", "present_days"]:
        assert k in m
    v31 = rows["EMP_FIX31"]["values"]
    assert v31["G"] == v31["H"] == 32933


# generate: formatted workbook with correct rows
def test_generate_download(s):
    r = s.post(f"{BASE_URL}/api/salary-excel-templates/{TID}/generate", json={"month": MONTH, "entity_id": ENT})
    assert r.status_code == 200, r.text
    ws = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True).active
    rows = [list(x) for x in ws.iter_rows(values_only=True) if any(c not in (None, "") for c in x)]
    hi = [i for i, x in enumerate(rows) if x[:8] == ["Name", "Days", "MonthDays", "Basic", "DA", "HRA", "Gross", "Net"]]
    assert hi, rows[:3]
    data = rows[hi[0] + 1:]
    assert len(data) == 2, data                 # only generated staff download
    fix = [x for x in data if x[0] == "Fix 27"][0]
    # Gross recomputes (pin ignored because its input `basic` is overridden) and equals Net.
    assert [round(float(c)) if isinstance(c, (int, float)) else c for c in fix[:8]] == ["Fix 27", 27, 31, 23000, 4413, 2206, 29619, 29619]


# engine unit: round-half-up and normalize
def test_engine_unit():
    from helpers.formula_engine import evaluate
    from helpers.excel_salary import normalize_formula
    assert evaluate("ROUND(2500.5)", lambda n: 0) == 2501
    assert evaluate("ROUND(2.345, 2)", lambda n: 0) == 2.35
    cols = [{"col_letter": "D", "header": "Basic"}, {"col_letter": "E", "header": "DA"}, {"col_letter": "F", "header": "HRA"}]
    assert normalize_formula("=D2+E2+F2", cols) == "[Basic]+[DA]+[HRA]"
    assert normalize_formula("=SUM(D2:F2)", cols) == "SUM([Basic],[DA],[HRA])"
