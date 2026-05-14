"""
Regression tests for "Account not linked to employee profile" bug.
Covers: case-insensitive email matching, auto user-creation on employee add,
whitespace tolerance, idempotent admin/create-user.
"""
import os
import pytest
import requests
import uuid

BASE = os.environ.get("REACT_APP_BACKEND_URL", "http://localhost:8001").rstrip("/")
ADMIN = "sagar.chavan@sginstitute.in"
ADMIN_PASS = "admin123"


def _login(email, password):
    return requests.post(f"{BASE}/api/auth/login", json={"email": email, "password": password})


def _admin_headers():
    r = _login(ADMIN, ADMIN_PASS)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin_h():
    return _admin_headers()


@pytest.fixture(scope="module")
def entity(admin_h):
    r = requests.post(f"{BASE}/api/entities", headers=admin_h, json={
        "name": f"Test-{uuid.uuid4().hex[:6]}", "code": f"TX{uuid.uuid4().hex[:4]}", "type": "School"
    })
    eid = r.json()["entity_id"]
    yield eid
    requests.delete(f"{BASE}/api/entities/{eid}", headers=admin_h)


def _mk_emp(admin_h, entity, email):
    r = requests.post(f"{BASE}/api/employees", headers=admin_h, json={
        "first_name": "Test", "last_name": "Emp", "email": email, "entity_id": entity,
        "department": "IT", "designation": "Dev", "date_of_joining": "2024-01-01",
        "category": "non_teaching", "appointment_type": "permanent"
    })
    return r


class TestAutoUserCreation:
    def test_creating_employee_auto_creates_user(self, admin_h, entity):
        email = f"auto_{uuid.uuid4().hex[:6]}@test.in"
        r = _mk_emp(admin_h, entity, email)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["auto_user_created"] is True
        assert data["default_password"]
        assert data["login_email"] == email
        # Cleanup
        requests.delete(f"{BASE}/api/employees/{data['employee_id']}?permanent=true", headers=admin_h)
        requests.delete(f"{BASE}/api/admin/cleanup-user?email={email}", headers=admin_h)

    def test_employee_email_stored_lowercase(self, admin_h, entity):
        email = f"MIXED.Case_{uuid.uuid4().hex[:6]}@TEST.in"
        r = _mk_emp(admin_h, entity, email)
        assert r.status_code == 200
        data = r.json()
        assert data["email"] == email.lower()
        # Cleanup
        requests.delete(f"{BASE}/api/employees/{data['employee_id']}?permanent=true", headers=admin_h)


class TestCaseInsensitiveLogin:
    @pytest.fixture
    def employee_creds(self, admin_h, entity):
        email = f"casetest_{uuid.uuid4().hex[:6]}@TEST.in"
        r = _mk_emp(admin_h, entity, email)
        data = r.json()
        yield {"email": email, "password": data["default_password"], "emp_id": data["employee_id"]}
        requests.delete(f"{BASE}/api/employees/{data['employee_id']}?permanent=true", headers=admin_h)

    def test_login_with_uppercase(self, employee_creds):
        r = _login(employee_creds["email"].upper(), employee_creds["password"])
        assert r.status_code == 200

    def test_login_with_lowercase(self, employee_creds):
        r = _login(employee_creds["email"].lower(), employee_creds["password"])
        assert r.status_code == 200

    def test_login_with_mixed_case(self, employee_creds):
        r = _login(employee_creds["email"], employee_creds["password"])
        assert r.status_code == 200

    def test_login_with_whitespace(self, employee_creds):
        r = _login("  " + employee_creds["email"] + "  ", employee_creds["password"])
        assert r.status_code == 200

    def test_me_employee_profile_resolves_after_case_login(self, employee_creds):
        r = _login(employee_creds["email"].upper(), employee_creds["password"])
        assert r.status_code == 200
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        prof = requests.get(f"{BASE}/api/me/employee-profile", headers=h)
        assert prof.status_code == 200
        body = prof.json()
        assert body is not None
        assert body["employee_id"] == employee_creds["emp_id"]


class TestIdempotentCreateUser:
    def test_create_user_twice_updates_password(self, admin_h, entity):
        email = f"idem_{uuid.uuid4().hex[:6]}@test.in"
        # First creation
        r1 = requests.post(f"{BASE}/api/admin/create-user", headers=admin_h, json={
            "email": email, "password": "First@123", "name": "Test", "role": "employee", "entity_id": entity
        })
        assert r1.status_code == 200
        # Login works with first password
        assert _login(email, "First@123").status_code == 200

        # Re-create with new password
        r2 = requests.post(f"{BASE}/api/admin/create-user", headers=admin_h, json={
            "email": email, "password": "Second@123", "name": "Test", "role": "employee", "entity_id": entity
        })
        assert r2.status_code == 200
        assert r2.json().get("updated") is True
        # Old password should NOT work, new one should
        assert _login(email, "First@123").status_code == 401
        assert _login(email, "Second@123").status_code == 200
