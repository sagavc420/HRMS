"""Iter 74 — Comp-Off Register, Monthly Attendance Report, Payroll Visibility."""
import os
import pytest
import requests
from dotenv import dotenv_values

frontend_env = dotenv_values("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")).rstrip("/")

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASS = "admin123"
EMP_EMAIL = "test_emp_bd_8d06f5@example.com"
EMP_PASS = "emp123"
EMP_ID = "EMPE294D70E"


def _login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, f"Login failed for {email}: {r.status_code} {r.text[:200]}"
    return r.json().get("access_token") or r.json().get("token")


@pytest.fixture(scope="module")
def admin_headers():
    return {"Authorization": f"Bearer {_login(ADMIN_EMAIL, ADMIN_PASS)}"}


@pytest.fixture(scope="module")
def emp_headers():
    return {"Authorization": f"Bearer {_login(EMP_EMAIL, EMP_PASS)}"}


# ---------------- Comp-Off Register ----------------
class TestCompOffRegister:
    def test_register_as_admin(self, admin_headers):
        r = requests.get(f"{BASE_URL}/api/comp-off/register", headers=admin_headers)
        assert r.status_code == 200, r.text[:300]
        data = r.json()
        # Response may be list or object with items
        items = data if isinstance(data, list) else data.get("items") or data.get("register") or data.get("data") or []
        assert isinstance(items, list)
        if items:
            row = items[0]
            # Verify expected joined fields
            for f in ("employee_name", "days_left", "status"):
                assert f in row, f"Missing field {f}. Keys: {list(row.keys())}"
            assert row["status"] in ("active", "expiring_soon", "expired")

    def test_register_forbidden_for_employee(self, emp_headers):
        r = requests.get(f"{BASE_URL}/api/comp-off/register", headers=emp_headers)
        assert r.status_code == 403, f"Expected 403, got {r.status_code}: {r.text[:200]}"


# ---------------- Monthly Attendance Report ----------------
class TestMonthlyReport:
    def test_admin_selects_employee(self, admin_headers):
        r = requests.get(
            f"{BASE_URL}/api/attendance/monthly-report",
            params={"month": "2026-07", "employee_id": EMP_ID},
            headers=admin_headers,
        )
        assert r.status_code == 200, r.text[:400]
        data = r.json()
        rows = data.get("rows") or data.get("days") or data.get("report") or (data if isinstance(data, list) else [])
        assert len(rows) == 31, f"Expected 31 rows, got {len(rows)}"

        by_date = {row.get("date"): row for row in rows}

        def find(day):
            for k, v in by_date.items():
                if k and k.endswith(f"-{day:02d}"):
                    return v
            return None

        r06 = find(6)
        assert r06 and (not r06.get("reason") or r06.get("reason") == ""), f"07-06 should have no reason: {r06}"
        r07 = find(7)
        assert r07 and "Late Come" in (r07.get("reason") or ""), f"07-07 reason: {r07}"
        r08 = find(8)
        assert r08 and "Early Out" in (r08.get("reason") or ""), f"07-08 reason: {r08}"
        r09 = find(9)
        assert r09 and "Punch-Out missed" in (r09.get("reason") or ""), f"07-09 reason: {r09}"
        r10 = find(10)
        assert r10 and (r10.get("status") == "On Leave" or "Leave" in (r10.get("status") or "")), f"07-10: {r10}"
        # Sunday 2026-07-05 = Week Off
        r05 = find(5)
        assert r05 and "Week Off" in (r05.get("status") or "") + (r05.get("reason") or ""), f"07-05 sunday: {r05}"

    def test_excel_download(self, admin_headers):
        r = requests.get(
            f"{BASE_URL}/api/attendance/monthly-report",
            params={"month": "2026-07", "employee_id": EMP_ID, "format": "excel"},
            headers=admin_headers,
        )
        assert r.status_code == 200
        ctype = r.headers.get("content-type", "")
        assert "spreadsheet" in ctype or "excel" in ctype or "octet-stream" in ctype, f"content-type: {ctype}"
        # xlsx files start with PK (zip)
        assert r.content[:2] == b"PK", "Not a valid xlsx"

    def test_employee_self_scope_no_param(self, emp_headers):
        r = requests.get(
            f"{BASE_URL}/api/attendance/monthly-report",
            params={"month": "2026-07"},
            headers=emp_headers,
        )
        assert r.status_code == 200, r.text[:300]
        data = r.json()
        rows = data.get("rows") or data.get("days") or (data if isinstance(data, list) else [])
        assert len(rows) == 31

    def test_employee_forced_self_even_with_other_id(self, emp_headers):
        r = requests.get(
            f"{BASE_URL}/api/attendance/monthly-report",
            params={"month": "2026-07", "employee_id": "EMPSOMEOTHER"},
            headers=emp_headers,
        )
        # Either 200 with own data (forced) or 403 — main agent says "still return SELF data (forced)"
        assert r.status_code == 200, f"Expected forced self, got {r.status_code}: {r.text[:200]}"
        data = r.json()
        # employee_id in response should be EMP_ID
        emp_meta = data.get("employee_id") or (data.get("employee") or {}).get("employee_id")
        if emp_meta:
            assert emp_meta == EMP_ID, f"Expected forced to {EMP_ID}, got {emp_meta}"


# ---------------- Payroll Visibility ----------------
class TestPayrollVisibility:
    def test_get_visibility_admin(self, admin_headers):
        r = requests.get(f"{BASE_URL}/api/payroll/visibility", headers=admin_headers)
        assert r.status_code == 200, r.text[:300]
        data = r.json()
        items = data if isinstance(data, list) else data.get("items") or data.get("employees") or []
        assert isinstance(items, list) and len(items) > 0
        row = items[0]
        assert "payroll_visible" in row or "visible" in row
        assert "employee_id" in row

    def test_get_visibility_forbidden_for_employee(self, emp_headers):
        r = requests.get(f"{BASE_URL}/api/payroll/visibility", headers=emp_headers)
        assert r.status_code == 403

    def test_toggle_and_enforcement(self, admin_headers, emp_headers):
        # Baseline: hidden
        set_r = requests.post(
            f"{BASE_URL}/api/payroll/visibility",
            headers=admin_headers,
            json={"employee_ids": [EMP_ID], "visible": False},
        )
        assert set_r.status_code in (200, 201), set_r.text[:200]

        # Payroll should be empty for the employee
        pr = requests.get(f"{BASE_URL}/api/payroll", headers=emp_headers)
        assert pr.status_code == 200
        pr_data = pr.json()
        records = pr_data if isinstance(pr_data, list) else pr_data.get("records") or pr_data.get("items") or []
        assert records == [], f"Expected empty payroll when hidden, got {records}"

        ps = requests.get(f"{BASE_URL}/api/me/payslip-summary", headers=emp_headers)
        assert ps.status_code == 200
        ps_body = ps.json()
        assert ps_body is None or ps_body == {} or ps_body.get("summary") is None, f"payslip-summary should be null when hidden: {ps_body}"

        hist = requests.get(f"{BASE_URL}/api/payroll/history/{EMP_ID}", headers=emp_headers)
        assert hist.status_code == 200
        hist_body = hist.json()
        msg = (hist_body.get("message") or "") if isinstance(hist_body, dict) else ""
        history_list = hist_body.get("history", []) if isinstance(hist_body, dict) else []
        assert history_list == [] and ("not released" in msg.lower() or "not visible" in msg.lower() or msg), f"Expected empty history w/ message when hidden: {hist_body}"

        # Now toggle ON
        set_on = requests.post(
            f"{BASE_URL}/api/payroll/visibility",
            headers=admin_headers,
            json={"employee_ids": [EMP_ID], "visible": True},
        )
        assert set_on.status_code in (200, 201)

        hist2 = requests.get(f"{BASE_URL}/api/payroll/history/{EMP_ID}", headers=emp_headers)
        assert hist2.status_code == 200
        hist2_body = hist2.json()
        msg2 = (hist2_body.get("message") or "") if isinstance(hist2_body, dict) else ""
        assert "not released" not in msg2.lower(), f"After visible=True, should not have 'not released' message: {hist2_body}"

        # Cleanup: restore to hidden (per request)
        requests.post(
            f"{BASE_URL}/api/payroll/visibility",
            headers=admin_headers,
            json={"employee_ids": [EMP_ID], "visible": False},
        )
