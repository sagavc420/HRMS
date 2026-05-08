"""
Tests for new employee self-service endpoints introduced in iteration 29:
- GET /api/me/employee-profile
- GET /api/me/attendance-status
- GET /api/me/payslip-summary
- POST /api/leaves works for employee role
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")

EMPLOYEE_EMAIL = "kurhadeishwar123@gmail.com"
EMPLOYEE_PASSWORD = "ishwC0A4"

ADMIN_EMAIL = "admin@sgi.edu"
ADMIN_PASSWORD = "admin123"


def _login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    return r


@pytest.fixture(scope="module")
def employee_token():
    r = _login(EMPLOYEE_EMAIL, EMPLOYEE_PASSWORD)
    if r.status_code != 200:
        pytest.skip(f"Employee login failed: {r.status_code} {r.text}")
    data = r.json()
    # If must_change_password is true, change it (use same password)
    if data.get("must_change_password"):
        token = data["access_token"] if "access_token" in data else data.get("token")
        headers = {"Authorization": f"Bearer {token}"}
        cp = requests.post(
            f"{BASE_URL}/api/auth/change-password",
            json={"current_password": EMPLOYEE_PASSWORD, "new_password": EMPLOYEE_PASSWORD},
            headers=headers,
            timeout=30,
        )
        # re-login
        r = _login(EMPLOYEE_EMAIL, EMPLOYEE_PASSWORD)
        data = r.json()
    return data.get("access_token") or data.get("token")


@pytest.fixture(scope="module")
def admin_token():
    r = _login(ADMIN_EMAIL, ADMIN_PASSWORD)
    if r.status_code != 200:
        pytest.skip(f"Admin login failed: {r.status_code}")
    return r.json().get("access_token") or r.json().get("token")


@pytest.fixture
def emp_headers(employee_token):
    return {"Authorization": f"Bearer {employee_token}"}


@pytest.fixture
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


# ---- /api/me/employee-profile ----
class TestMyEmployeeProfile:
    def test_employee_can_access_profile(self, emp_headers):
        r = requests.get(f"{BASE_URL}/api/me/employee-profile", headers=emp_headers, timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data is not None, "expected employee profile, got null"
        assert "employee_id" in data
        assert data.get("email", "").lower() == EMPLOYEE_EMAIL.lower()
        assert "first_name" in data
        # should NOT contain mongo _id
        assert "_id" not in data

    def test_unauth_request_rejected(self):
        r = requests.get(f"{BASE_URL}/api/me/employee-profile", timeout=30)
        assert r.status_code in (401, 403)


# ---- /api/me/attendance-status ----
class TestMyAttendanceStatus:
    def test_attendance_status_shape(self, emp_headers):
        r = requests.get(f"{BASE_URL}/api/me/attendance-status", headers=emp_headers, timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "has_profile" in data
        assert data["has_profile"] is True
        assert "employee_id" in data
        assert "employee_name" in data
        assert "today" in data  # may be None or a record


# ---- /api/me/payslip-summary ----
class TestMyPayslipSummary:
    def test_payslip_summary_returns_null_or_object(self, emp_headers):
        r = requests.get(f"{BASE_URL}/api/me/payslip-summary", headers=emp_headers, timeout=30)
        assert r.status_code == 200, r.text
        body = r.json()
        # null is valid (no payslip yet)
        if body is not None:
            assert isinstance(body, dict)
            assert "_id" not in body


# ---- POST /api/leaves as employee ----
class TestEmployeeLeaveSubmission:
    def test_employee_can_submit_leave(self, emp_headers):
        # Get profile to fetch employee_id
        rp = requests.get(f"{BASE_URL}/api/me/employee-profile", headers=emp_headers, timeout=30)
        assert rp.status_code == 200
        emp = rp.json()
        emp_id = emp["employee_id"]

        payload = {
            "employee_id": emp_id,
            "entity_id": emp.get("entity_id"),
            "leave_type": "Casual Leave",
            "start_date": "2026-02-15",
            "end_date": "2026-02-15",
            "days": 1,
            "reason": "TEST_pytest_iteration29",
        }
        r = requests.post(f"{BASE_URL}/api/leaves", json=payload, headers=emp_headers, timeout=30)
        assert r.status_code in (200, 201), f"leave submit failed: {r.status_code} {r.text}"
        data = r.json()
        assert "leave_id" in data or "id" in data
        # status should be a pending-like value
        status_field = data.get("status", "").lower()
        assert "pending" in status_field or status_field in ("submitted", "applied"), f"unexpected status: {status_field}"

    def test_employee_can_list_own_leaves(self, emp_headers):
        # Endpoint pattern: /api/me/leaves OR /api/leaves?employee_id= (test which exists)
        r1 = requests.get(f"{BASE_URL}/api/me/leaves", headers=emp_headers, timeout=30)
        if r1.status_code == 200:
            assert isinstance(r1.json(), list)
            return
        # fallback
        rp = requests.get(f"{BASE_URL}/api/me/employee-profile", headers=emp_headers, timeout=30)
        emp_id = rp.json()["employee_id"]
        r2 = requests.get(f"{BASE_URL}/api/leaves?employee_id={emp_id}", headers=emp_headers, timeout=30)
        assert r2.status_code == 200, r2.text
        assert isinstance(r2.json(), list)


# ---- Admin can still access employees list (HR/Admin dropdown sanity) ----
class TestAdminEmployeesList:
    def test_admin_can_list_employees(self, admin_headers):
        r = requests.get(f"{BASE_URL}/api/employees", headers=admin_headers, timeout=30)
        assert r.status_code == 200
        assert isinstance(r.json(), list)
