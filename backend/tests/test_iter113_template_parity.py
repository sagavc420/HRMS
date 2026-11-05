# Iter 113: Excel template payroll parity (payroll-view, payroll-edit, preview-draft, scoped reports)
import io
import os
import pytest
import requests
import openpyxl

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL').rstrip('/')
ENT, MONTH, TID = "entity_a1b1dc51", "2026-05", "tmpl_fixture_test2"
FIX_IDS = ["EMP_FIX27", "EMP_FIX31", "EMP_FIX_NOPAY"]


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"})
    if r.status_code != 200:
        pytest.skip("login failed")
    j = r.json()
    sess.headers["Authorization"] = "Bearer " + (j.get("token") or j.get("access_token"))
    return sess


def _tmpl(s):
    d = s.get(f"{BASE_URL}/api/salary-excel-templates/payroll-view",
              params={"entity_id": ENT, "month": MONTH, "include_descendants": "true"}).json()
    return [t for t in d["templates"] if t["template_id"] == TID][0]


# payroll-view: template rows use actual attendance
def test_payroll_view_fix27_actual_days(s):
    t = _tmpl(s)
    rows = {r["employee_id"]: r for r in t["rows"]}
    assert {"EMP_FIX27", "EMP_FIX31"} <= set(rows)
    assert rows["EMP_FIX27"]["values"]["B"] == 27
    assert rows["EMP_FIX27"]["mapped"]["present_days"] == 27
    assert "EMP_FIX_NOPAY" not in rows            # un-generated staff are no longer listed


# payroll-edit: every column except text Name is editable
def test_payroll_edit_all_columns_editable(s):
    d = s.get(f"{BASE_URL}/api/salary-excel-templates/payroll-edit/PAY_FIX27").json()
    assert d["covered"] is True
    ed = {c["col_letter"]: c["editable"] for c in d["columns"]}
    assert ed["A"] is False
    assert all(ed[c] for c in "BCDEFGH")


# payroll-edit dry-run recalculates formula columns from inputs
def test_payroll_edit_dry_run_recalc(s):
    r = s.post(f"{BASE_URL}/api/salary-excel-templates/payroll-edit/PAY_FIX27",
               json={"edits": {"D": 23000, "F": 3500}, "dry_run": True})
    assert r.status_code == 200
    v = {c["col_letter"]: c["value"] for c in r.json()["columns"]}
    assert v["G"] == v["D"] + v["E"] + v["F"]


# preview-draft reflects proposed (unsaved) formulas
def test_preview_draft_uses_edited_formula(s):
    lst = s.get(f"{BASE_URL}/api/salary-excel-templates").json()
    lst = lst if isinstance(lst, list) else lst.get("templates", [])
    t = [x for x in lst if x["template_id"] == TID][0]
    cols = [dict(c) for c in t["columns"]]
    for c in cols:
        if c["col_letter"] == "H":
            c["formula"] = "=G2-100"
    r = s.post(f"{BASE_URL}/api/salary-excel-templates/{TID}/preview-draft", json={"employee_id": "EMP_FIX31", "columns": cols})
    assert r.status_code == 200
    vals = r.json()["values"]
    g = vals.get("G", vals.get(7)) if isinstance(vals, dict) else None
    h = vals.get("H", vals.get(8)) if isinstance(vals, dict) else None
    assert g is not None and h is not None
    assert round(float(g) - float(h)) == 100


# reports scoped by employee_ids return only template staff
def test_net_pay_scoped_to_template_staff(s):
    r = s.get(f"{BASE_URL}/api/salary-reports/net-pay", params={"entity_id": ENT, "month": MONTH, "employee_ids": ",".join(FIX_IDS)})
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True).active
    names = [str(c) for row in ws.iter_rows(values_only=True) for c in row if c]
    assert "Fix 27" in names and "Fix 31" in names
    assert "AlphaTest User" not in names


# KNOWN BUG (iter 113): scoped Net Pay report should carry template Net (sheet/edit) not raw payroll net
def test_net_pay_report_matches_template_net(s):
    t = _tmpl(s)
    tmpl_net = {r["values"]["A"]: r["mapped"]["net"] for r in t["rows"] if r["generated"]}
    r = s.get(f"{BASE_URL}/api/salary-reports/net-pay", params={"entity_id": ENT, "month": MONTH, "employee_ids": ",".join(FIX_IDS)})
    ws = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True).active
    rep = {}
    for row in ws.iter_rows(values_only=True):
        vals = [v for v in row if v not in (None, "")]
        if len(vals) >= 3 and vals[1] in tmpl_net:
            rep[vals[1]] = vals[2]
    for name, net in tmpl_net.items():
        assert round(float(rep[name])) == round(float(net)), f"{name}: report {rep.get(name)} vs template {net}"
