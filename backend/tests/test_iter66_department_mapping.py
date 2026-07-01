"""Iter66 — Department Mapping (bulk-assign) endpoint tests.

Covers:
- Success flow as super_admin: create dept + assign employee + set HOD
- Role guards (employee => 403)
- Institute admin scope enforcement (employee from different institute rejected)
- Edge cases: duplicate new dept, unknown employee, empty body
- Cleanup at the end so the fixture data is restored.
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")

SUPER = ("sagar.chavan@sginstitute.in", "admin123")
INST_ADMIN = ("inst.admin@sginstitute.in", "admin123")

ENTITY_ID = "entity_a1b1dc51"
EMP_ID = "EMP2F99DE90"
TEST_DEPT_NAME = "TEST_Diploma-Testing"
TEST_DEPT_CODE = "TDTS"


def _login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return r.json()["access_token"], r.json()["user"]


@pytest.fixture(scope="module")
def super_headers():
    tok, _ = _login(*SUPER)
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def inst_headers():
    tok, _ = _login(*INST_ADMIN)
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def original_employee(super_headers):
    """Capture the original department and user role, for restoration after tests."""
    r = requests.get(f"{BASE_URL}/api/employees/{EMP_ID}", headers=super_headers, timeout=30)
    assert r.status_code == 200
    emp = r.json()
    yield emp
    # -------- CLEANUP --------
    # 1) restore employee's department
    try:
        requests.put(
            f"{BASE_URL}/api/employees/{EMP_ID}",
            headers=super_headers,
            json={"department": emp.get("department") or "CSE"},
            timeout=30,
        )
    except Exception:
        pass
    # 2) demote the user back to employee & restore department
    user_id = emp.get("user_id")
    if user_id:
        try:
            requests.put(
                f"{BASE_URL}/api/users/{user_id}",
                headers=super_headers,
                json={"role": "employee", "department": emp.get("department") or "CSE"},
                timeout=30,
            )
        except Exception:
            pass
    # 3) delete the test department
    try:
        deps = requests.get(f"{BASE_URL}/api/departments", headers=super_headers, timeout=30).json()
        for d in deps if isinstance(deps, list) else deps.get("departments", []):
            if d.get("name") == TEST_DEPT_NAME and d.get("entity_id") == ENTITY_ID:
                requests.delete(
                    f"{BASE_URL}/api/departments/{d['department_id']}?force=true",
                    headers=super_headers,
                    timeout=30,
                )
                break
    except Exception:
        pass


# -------------------- Success flow --------------------
class TestBulkAssignSuccess:
    def test_bulk_assign_creates_dept_assigns_and_sets_hod(self, super_headers, original_employee):
        body = {
            "entity_id": ENTITY_ID,
            "new_departments": [{"name": TEST_DEPT_NAME, "code": TEST_DEPT_CODE}],
            "employee_assignments": [{"employee_id": EMP_ID, "department": TEST_DEPT_NAME}],
            "hod_assignments": [{"department": TEST_DEPT_NAME, "hod_employee_id": EMP_ID}],
        }
        r = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=super_headers, json=body, timeout=30)
        assert r.status_code == 200, f"unexpected {r.status_code}: {r.text}"
        data = r.json()
        assert data["created"] == 1
        assert data["assigned"] == 1
        assert data["hods_set"] == 1
        assert data["errors"] == []

        # Verify (i) department exists
        deps = requests.get(f"{BASE_URL}/api/departments", headers=super_headers, timeout=30).json()
        deps_list = deps if isinstance(deps, list) else deps.get("departments", [])
        new_dept = next((d for d in deps_list if d.get("name") == TEST_DEPT_NAME and d.get("entity_id") == ENTITY_ID), None)
        assert new_dept is not None, "new department not persisted"
        assert new_dept.get("code") == TEST_DEPT_CODE
        assert new_dept.get("hod_id") == original_employee["user_id"]

        # Verify (ii) employee's department updated
        emp_r = requests.get(f"{BASE_URL}/api/employees/{EMP_ID}", headers=super_headers, timeout=30)
        assert emp_r.status_code == 200
        assert emp_r.json().get("department") == TEST_DEPT_NAME

        # Verify (iii) linked user is HOD with matching department
        users_r = requests.get(f"{BASE_URL}/api/users", headers=super_headers, timeout=30)
        assert users_r.status_code == 200
        users = users_r.json()
        users_list = users if isinstance(users, list) else users.get("users", [])
        u = next((x for x in users_list if x.get("user_id") == original_employee["user_id"]), None)
        assert u is not None, "linked user not found"
        assert u.get("role") == "hod"
        assert u.get("department") == TEST_DEPT_NAME


# -------------------- Role guard --------------------
class TestRoleGuards:
    def test_employee_role_forbidden(self, super_headers):
        # Fetch any employee user credential set from seeded accounts. We attempt a
        # regular employee login; if none available -> skip.
        # Try known seeded EMP2F99DE90 user email
        emp_r = requests.get(f"{BASE_URL}/api/employees/{EMP_ID}", headers=super_headers, timeout=30)
        email = emp_r.json().get("email") or emp_r.json().get("official_email")
        if not email:
            pytest.skip("no employee email to test with")
        # We don't know the pw; try common test password. If login fails, skip.
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": "employee123"}, timeout=30)
        if r.status_code != 200:
            pytest.skip(f"cannot login as employee {email}")
        tok = r.json()["access_token"]
        # If this user has since been promoted to HOD, skip.
        if r.json()["user"].get("role") != "employee":
            pytest.skip("user is not role=employee currently")
        r2 = requests.post(
            f"{BASE_URL}/api/departments/bulk-assign",
            headers={"Authorization": f"Bearer {tok}"},
            json={"entity_id": ENTITY_ID},
            timeout=30,
        )
        assert r2.status_code == 403

    def test_institute_admin_scope_rejects_out_of_scope_employee(self, inst_headers, super_headers):
        # Find an employee that DOES NOT belong to entity_a1b1dc51
        all_emps = requests.get(f"{BASE_URL}/api/employees?limit=500", headers=super_headers, timeout=30).json()
        emps = all_emps if isinstance(all_emps, list) else all_emps.get("employees", [])
        other = next((e for e in emps if e.get("entity_id") and e.get("entity_id") != ENTITY_ID), None)
        if not other:
            pytest.skip("no employee outside entity_a1b1dc51 to use for scope test")
        body = {
            "employee_assignments": [{"employee_id": other["employee_id"], "department": "CSE"}]
        }
        r = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=inst_headers, json=body, timeout=30)
        assert r.status_code == 200
        errs = r.json().get("errors", [])
        assert any("outside your scope" in (e.get("error") or "") for e in errs), f"expected scope error, got: {errs}"


# -------------------- Edge cases --------------------
class TestEdgeCases:
    def test_duplicate_new_department_silently_skipped(self, super_headers):
        # Create once
        body = {
            "entity_id": ENTITY_ID,
            "new_departments": [{"name": TEST_DEPT_NAME, "code": TEST_DEPT_CODE}],
        }
        r = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=super_headers, json=body, timeout=30)
        assert r.status_code == 200
        # Re-post same
        r2 = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=super_headers, json=body, timeout=30)
        assert r2.status_code == 200
        data = r2.json()
        assert data["created"] == 0
        # The second one should be flagged as "already exists"
        nd = data.get("new_departments", [])
        assert any((not x.get("created")) and x.get("reason") == "already exists" for x in nd)

    def test_unknown_employee_recorded_in_errors(self, super_headers):
        body = {
            "entity_id": ENTITY_ID,
            "employee_assignments": [{"employee_id": "EMP_DOES_NOT_EXIST_XYZ", "department": "CSE"}],
        }
        r = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=super_headers, json=body, timeout=30)
        assert r.status_code == 200
        errs = r.json().get("errors", [])
        assert any("employee not found" in (e.get("error") or "") for e in errs), f"expected employee not found error, got: {errs}"

    def test_empty_body_returns_zeros(self, super_headers):
        r = requests.post(f"{BASE_URL}/api/departments/bulk-assign", headers=super_headers, json={}, timeout=30)
        assert r.status_code == 200
        data = r.json()
        assert data["created"] == 0
        assert data["assigned"] == 0
        assert data["hods_set"] == 0
        assert data["errors"] == []
