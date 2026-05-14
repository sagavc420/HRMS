"""Tests for Iteration 31 bug fixes:
- GET /api/auth/me freshness (permissions/profile propagation)
- GET /api/me/attendance (self-only)
- PUT /api/users/me (self-service profile update)
- DELETE /api/payroll/{payroll_id} (HR/Admin/Finance vs employee 403)
- Admin role permission edit propagates via /api/auth/me
- Admin employee edit reflected in /api/me/employee-profile
"""
import os
import uuid
import time
import pytest
import requests

def _load_backend_url():
    v = os.environ.get("REACT_APP_BACKEND_URL")
    if v:
        return v.rstrip("/")
    # Fallback: read /app/frontend/.env
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    return line.split("=", 1)[1].strip().rstrip("/")
    except Exception:
        pass
    raise RuntimeError("REACT_APP_BACKEND_URL not set")

BASE = _load_backend_url()
API = f"{BASE}/api"

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASS = "admin123"

TEST_PREFIX = f"iter31{uuid.uuid4().hex[:6]}"


def _login(email, pwd):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": pwd}, timeout=15)
    return r


@pytest.fixture(scope="module")
def admin_token():
    r = _login(ADMIN_EMAIL, ADMIN_PASS)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def entity_id(admin_headers):
    r = requests.get(f"{API}/entities", headers=admin_headers, timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data) > 0, "No entities exist"
    return data[0]["entity_id"]


@pytest.fixture(scope="module")
def seeded(admin_headers, entity_id):
    """Create 2 employees + user accounts + attendance + payroll."""
    ctx = {}
    # Employee A (will become logged-in employee)
    email_a = f"{TEST_PREFIX}_a@test.com"
    email_b = f"{TEST_PREFIX}_b@test.com"
    emp_payload_a = {
        "entity_id": entity_id,
        "first_name": "AlphaTest",
        "last_name": "User",
        "email": email_a,
        "category": "Teaching",
        "department": "CSE",
        "designation": "Lecturer",
        "date_of_joining": "2024-01-01",
        "appointment_type": "Regular",
        "basic_salary": 30000,
    }
    ra = requests.post(f"{API}/employees", headers=admin_headers, json=emp_payload_a, timeout=15)
    assert ra.status_code in (200, 201), ra.text
    ctx["emp_a"] = ra.json()
    ctx["email_a"] = email_a

    emp_payload_b = {**emp_payload_a, "email": email_b, "first_name": "BetaTest"}
    rb = requests.post(f"{API}/employees", headers=admin_headers, json=emp_payload_b, timeout=15)
    assert rb.status_code in (200, 201), rb.text
    ctx["emp_b"] = rb.json()
    ctx["email_b"] = email_b

    # Create user accounts
    pwd_a = "AlphaPass123"
    create_ua = requests.post(
        f"{API}/admin/create-user",
        headers=admin_headers,
        json={
            "email": email_a,
            "name": "AlphaTest User",
            "password": pwd_a,
            "role": "employee",
            "entity_id": entity_id,
            "department": "CSE",
        },
        timeout=15,
    )
    assert create_ua.status_code in (200, 201), create_ua.text
    ctx["pwd_a"] = pwd_a

    # Link user_id on employee_a so /me/attendance works via email lookup
    # (email-based lookup used by endpoint so linking not strictly required, but be safe)

    # Create attendance for A and B
    for d in ("2025-12-01", "2025-12-02", "2025-12-03"):
        for emp, e_email in ((ctx["emp_a"], email_a), (ctx["emp_b"], email_b)):
            att = {
                "employee_id": emp["employee_id"],
                "entity_id": entity_id,
                "date": d,
                "status": "present",
                "check_in": "09:00:00",
                "check_out": "17:00:00",
            }
            r = requests.post(f"{API}/attendance", headers=admin_headers, json=att, timeout=15)
            # Some backends may reject duplicates; ignore non-200 softly but log
            assert r.status_code in (200, 201, 400), r.text

    # Create payroll via generate
    pr = requests.post(
        f"{API}/payroll/generate",
        headers=admin_headers,
        json={
            "employee_id": ctx["emp_a"]["employee_id"],
            "entity_id": entity_id,
            "month": "2025-12",
        },
        timeout=20,
    )
    assert pr.status_code in (200, 201), pr.text
    ctx["payroll"] = pr.json()

    yield ctx

    # Cleanup employees
    for emp in (ctx.get("emp_a"), ctx.get("emp_b")):
        if emp:
            requests.delete(
                f"{API}/employees/{emp['employee_id']}?permanent=true",
                headers=admin_headers,
                timeout=15,
            )


@pytest.fixture(scope="module")
def emp_token(seeded):
    r = _login(seeded["email_a"], seeded["pwd_a"])
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def emp_headers(emp_token):
    return {"Authorization": f"Bearer {emp_token}", "Content-Type": "application/json"}


# ---------- TESTS ----------

class TestAuthMeFresh:
    def test_auth_me_returns_permissions(self, admin_headers):
        r = requests.get(f"{API}/auth/me", headers=admin_headers, timeout=15)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["email"] == ADMIN_EMAIL
        assert isinstance(data.get("permissions"), list)
        assert len(data["permissions"]) > 0

    def test_auth_me_requires_auth(self):
        r = requests.get(f"{API}/auth/me", timeout=15)
        assert r.status_code in (401, 403)


class TestMeAttendance:
    def test_me_attendance_self_only(self, seeded, emp_headers):
        r = requests.get(f"{API}/me/attendance", headers=emp_headers, timeout=15)
        assert r.status_code == 200, r.text
        records = r.json()
        assert isinstance(records, list)
        assert len(records) >= 1
        my_emp_id = seeded["emp_a"]["employee_id"]
        for rec in records:
            assert rec["employee_id"] == my_emp_id, f"Leak: {rec}"

    def test_me_attendance_does_not_include_other_employees(self, seeded, emp_headers):
        r = requests.get(f"{API}/me/attendance", headers=emp_headers, timeout=15)
        assert r.status_code == 200
        other_id = seeded["emp_b"]["employee_id"]
        assert not any(rec["employee_id"] == other_id for rec in r.json())

    def test_me_attendance_date_filter(self, emp_headers):
        r = requests.get(
            f"{API}/me/attendance?start_date=2025-12-02&end_date=2025-12-03",
            headers=emp_headers,
            timeout=15,
        )
        assert r.status_code == 200
        records = r.json()
        for rec in records:
            assert "2025-12-02" <= rec["date"] <= "2025-12-03"

    def test_me_attendance_requires_auth(self):
        r = requests.get(f"{API}/me/attendance", timeout=15)
        assert r.status_code in (401, 403)


class TestSelfProfileUpdate:
    def test_put_users_me_requires_auth(self):
        r = requests.put(f"{API}/users/me", json={"name": "x"}, timeout=15)
        assert r.status_code in (401, 403)

    def test_put_users_me_updates_user_and_employee(self, seeded, emp_headers, admin_headers):
        new_name = "Alpha Renamed"
        new_phone = "9876543210"
        new_dept = "IT Department"
        r = requests.put(
            f"{API}/users/me",
            headers=emp_headers,
            json={"name": new_name, "phone": new_phone, "department": new_dept},
            timeout=15,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["name"] == new_name
        assert body["department"] == new_dept
        # /auth/me should now reflect update
        me = requests.get(f"{API}/auth/me", headers=emp_headers, timeout=15).json()
        assert me["name"] == new_name
        assert me["department"] == new_dept
        # Linked employee mirrored
        ep = requests.get(f"{API}/me/employee-profile", headers=emp_headers, timeout=15)
        assert ep.status_code == 200
        emp = ep.json()
        assert emp is not None
        assert emp.get("phone") == new_phone
        assert emp.get("first_name") == "Alpha"
        assert emp.get("last_name") == "Renamed"
        assert emp.get("department") == new_dept


class TestPayrollDelete:
    def test_employee_cannot_delete_payroll(self, seeded, emp_headers):
        pid = seeded["payroll"]["payroll_id"]
        r = requests.delete(f"{API}/payroll/{pid}", headers=emp_headers, timeout=15)
        assert r.status_code == 403, r.text

    def test_admin_can_delete_payroll_and_verify_removal(self, seeded, admin_headers):
        pid = seeded["payroll"]["payroll_id"]
        # Sanity: record exists in list
        lst = requests.get(
            f"{API}/payroll?employee_id={seeded['emp_a']['employee_id']}",
            headers=admin_headers,
            timeout=15,
        ).json()
        assert any(p.get("payroll_id") == pid for p in lst), "Payroll not found before delete"
        r = requests.delete(f"{API}/payroll/{pid}", headers=admin_headers, timeout=15)
        assert r.status_code == 200, r.text
        # Verify removal
        lst2 = requests.get(
            f"{API}/payroll?employee_id={seeded['emp_a']['employee_id']}",
            headers=admin_headers,
            timeout=15,
        ).json()
        assert not any(p.get("payroll_id") == pid for p in lst2), "Payroll still present after delete"

    def test_admin_delete_missing_returns_404(self, admin_headers):
        r = requests.delete(
            f"{API}/payroll/nonexistent_{uuid.uuid4().hex[:8]}",
            headers=admin_headers,
            timeout=15,
        )
        assert r.status_code == 404


class TestAdminEmployeeEditPropagation:
    def test_admin_update_employee_reflects_in_me_employee_profile(self, seeded, admin_headers, emp_headers):
        eid = seeded["emp_a"]["employee_id"]
        new_designation = "Senior Lecturer"
        r = requests.put(
            f"{API}/employees/{eid}",
            headers=admin_headers,
            json={"designation": new_designation},
            timeout=15,
        )
        assert r.status_code == 200, r.text
        # Verify via /me/employee-profile
        ep = requests.get(f"{API}/me/employee-profile", headers=emp_headers, timeout=15)
        assert ep.status_code == 200
        emp = ep.json()
        assert emp["designation"] == new_designation


class TestRolePermissionPropagation:
    def test_custom_role_permission_update_reflects_in_auth_me(self, admin_headers, entity_id):
        # Create custom role
        role_payload = {
            "code": f"test_role_{TEST_PREFIX}",
            "name": f"TestRole_{TEST_PREFIX}",
            "description": "Iter31 test role",
            "permissions": ["employees.view"],
        }
        rc = requests.post(f"{API}/roles", headers=admin_headers, json=role_payload, timeout=15)
        assert rc.status_code in (200, 201), rc.text
        role = rc.json()
        role_id = role["role_id"]

        # Create a user with that role
        email = f"{TEST_PREFIX}_role@test.com"
        pwd = "RolePass123"
        uc = requests.post(
            f"{API}/admin/create-user",
            headers=admin_headers,
            json={
                "email": email,
                "name": "Role Tester",
                "password": pwd,
                "role": "employee",  # fallback base role string
                "entity_id": entity_id,
            },
            timeout=15,
        )
        assert uc.status_code in (200, 201), uc.text
        user_id = uc.json()["user_id"]

        # Assign role via PUT /users/{user_id}
        up = requests.put(
            f"{API}/users/{user_id}",
            headers=admin_headers,
            json={"role_id": role_id},
            timeout=15,
        )
        assert up.status_code == 200, up.text

        # Login as user
        tok = _login(email, pwd)
        assert tok.status_code == 200
        uheaders = {"Authorization": f"Bearer {tok.json()['access_token']}"}

        me1 = requests.get(f"{API}/auth/me", headers=uheaders, timeout=15).json()
        perms1 = set(me1.get("permissions") or [])
        assert "employees.view" in perms1

        # Admin updates role permissions
        ru = requests.put(
            f"{API}/roles/{role_id}",
            headers=admin_headers,
            json={"permissions": ["employees.view", "attendance.view", "leaves.apply"]},
            timeout=15,
        )
        assert ru.status_code == 200, ru.text

        time.sleep(0.5)
        me2 = requests.get(f"{API}/auth/me", headers=uheaders, timeout=15).json()
        perms2 = set(me2.get("permissions") or [])
        assert "attendance.view" in perms2, f"Permission did not propagate. Got: {perms2}"
        assert "leaves.apply" in perms2

        # Cleanup
        requests.delete(f"{API}/users/{user_id}", headers=admin_headers, timeout=15)
        requests.delete(f"{API}/roles/{role_id}", headers=admin_headers, timeout=15)
