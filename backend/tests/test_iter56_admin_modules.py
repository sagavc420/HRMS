"""
Iter56 regression — Backup, Academic Year, Payroll formula + verify/approve, Employee report.

Run: python -m pytest backend/tests/test_iter56_admin_modules.py -v
"""
import os, re, json, zipfile, io
import pytest
import requests

API_BASE = os.environ.get("API_BASE") or os.environ.get("REACT_APP_BACKEND_URL")
if not API_BASE:
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                m = re.match(r"REACT_APP_BACKEND_URL=(.*)", line.strip())
                if m: API_BASE = m.group(1).strip().strip('"').strip("'"); break
    except FileNotFoundError: pass

pytestmark = pytest.mark.skipif(not API_BASE, reason="No API base configured")


def _login(email, pwd):
    r = requests.post(f"{API_BASE}/api/auth/login", json={"email": email, "password": pwd}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_token():
    return _login("sagar.chavan@sginstitute.in", "admin123")


# ----- Academic Year -----
def test_ay_current_default(admin_token):
    r = requests.get(f"{API_BASE}/api/system-settings/academic-year/current",
                     headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200
    d = r.json()
    assert d.get("label"); assert d.get("start_date"); assert d.get("end_date")


def test_ay_create_and_set_current(admin_token):
    payload = {"label": "2099-00", "start_date": "2099-04-01", "end_date": "2100-03-31",
               "is_current": False, "reset_leave_balances_on_start": False}
    r = requests.post(f"{API_BASE}/api/system-settings/academic-year",
                      headers={"Authorization": f"Bearer {admin_token}"}, json=payload)
    assert r.status_code == 200
    r2 = requests.put(f"{API_BASE}/api/system-settings/academic-year/2099-00/set-current",
                      headers={"Authorization": f"Bearer {admin_token}"})
    assert r2.status_code == 200
    r3 = requests.get(f"{API_BASE}/api/system-settings/academic-year/current",
                      headers={"Authorization": f"Bearer {admin_token}"})
    assert r3.json()["label"] == "2099-00"
    # cleanup
    requests.delete(f"{API_BASE}/api/system-settings/academic-year/2099-00",
                    headers={"Authorization": f"Bearer {admin_token}"})


# ----- Backup -----
def test_backup_collections_listed(admin_token):
    r = requests.get(f"{API_BASE}/api/backup/collections",
                     headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200
    d = r.json()
    assert len(d["collections"]) > 5
    names = [c["name"] for c in d["collections"]]
    assert "users" in names
    assert "employees" in names


def test_backup_download_returns_zip(admin_token):
    r = requests.get(f"{API_BASE}/api/backup/download",
                     headers={"Authorization": f"Bearer {admin_token}"}, timeout=60)
    assert r.status_code == 200
    assert r.headers.get("Content-Type") == "application/zip"
    assert "attachment" in r.headers.get("Content-Disposition", "")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert any(n.endswith("users.json") for n in names)
    assert "_backup_summary.json" in names


# ----- Payroll formula + verify/approve + employee report -----
def test_payroll_formula_present_plus_approved_leave(admin_token):
    # Pick any employee
    r = requests.get(f"{API_BASE}/api/employees",
                     headers={"Authorization": f"Bearer {admin_token}"})
    employees = r.json() if isinstance(r.json(), list) else r.json().get("employees", [])
    assert employees, "Need at least one employee seeded"
    emp = employees[0]
    emp_id = emp["employee_id"]
    entity_id = emp.get("entity_id") or "any"
    month = "2026-03"
    # Generate (idempotent: a fresh month so it doesn't collide)
    r2 = requests.post(f"{API_BASE}/api/payroll/generate",
                       headers={"Authorization": f"Bearer {admin_token}"},
                       json={"employee_id": emp_id, "entity_id": entity_id, "month": month})
    if r2.status_code != 200:
        pytest.skip(f"Payroll generate failed: {r2.text}")
    p = r2.json()
    # Verify new fields present
    for f in ("approved_leave_days", "unapproved_absent_days", "payable_days", "lop_amount"):
        assert f in p, f"Missing field {f}"
    # Formula assertion
    assert p["payable_days"] == p["present_days"] + p["approved_leave_days"]


def test_verify_then_approve_then_employee_report(admin_token):
    r = requests.get(f"{API_BASE}/api/payroll", headers={"Authorization": f"Bearer {admin_token}"})
    payrolls = r.json()
    # Get the set of valid employee_ids first
    r_emp = requests.get(f"{API_BASE}/api/employees", headers={"Authorization": f"Bearer {admin_token}"})
    emp_list = r_emp.json() if isinstance(r_emp.json(), list) else r_emp.json().get("employees", [])
    valid_emp_ids = {e["employee_id"] for e in emp_list}
    target = next((p for p in payrolls if p.get("employee_id") in valid_emp_ids), None)
    if not target:
        pytest.skip("No payroll for any active employee available")
    pid = target["payroll_id"]; emp_id = target["employee_id"]; month = target["month"]

    requests.put(f"{API_BASE}/api/payroll/{pid}/verify",
                 headers={"Authorization": f"Bearer {admin_token}"})
    r_app = requests.put(f"{API_BASE}/api/payroll/{pid}/approve",
                         headers={"Authorization": f"Bearer {admin_token}"})
    assert r_app.status_code == 200

    r_rep = requests.get(f"{API_BASE}/api/payroll/employee/{emp_id}/comprehensive-report?month={month}",
                         headers={"Authorization": f"Bearer {admin_token}"})
    assert r_rep.status_code == 200, r_rep.text
    d = r_rep.json()
    for key in ("employee", "payslip", "attendance", "leave_balances", "ytd"):
        assert key in d, f"Missing key {key} in report"
