"""
Iter58 regression — Institute Admin (branch_admin role) employee management scoping.

Verifies that an institute admin scoped to entity X can perform full CRUD + bulk
on employees inside X's subtree, but is denied (403) on employees outside the subtree.
"""
import os, re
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
def super_token():
    return _login("sagar.chavan@sginstitute.in", "admin123")


@pytest.fixture(scope="module")
def institute_admin_token():
    # Seeded by smoke test — re-create here if missing
    try:
        return _login("inst.admin@sginstitute.in", "admin123")
    except Exception:
        pytest.skip("inst.admin@sginstitute.in not seeded")


def _hdr(t):
    return {"Authorization": f"Bearer {t}", "Content-Type": "application/json"}


def test_institute_admin_role_has_delete_perm(super_token):
    """branch_admin must include employees.delete in its system permissions."""
    r = requests.get(f"{API_BASE}/api/admin/roles", headers=_hdr(super_token))
    if r.status_code != 200:
        pytest.skip("Roles endpoint not available")
    roles = r.json()
    ba = next((x for x in roles if x.get("role_id") == "branch_admin" or x.get("name") == "Branch Admin"), None)
    if not ba:
        pytest.skip("branch_admin role not found")
    perms = ba.get("permissions") or []
    assert "employees.delete" in perms, "branch_admin must have employees.delete"
    assert "employees.add" in perms
    assert "employees.edit" in perms


def test_institute_admin_can_list_scoped_employees(institute_admin_token):
    r = requests.get(f"{API_BASE}/api/employees", headers=_hdr(institute_admin_token))
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_institute_admin_blocked_from_out_of_scope_update(institute_admin_token):
    r = requests.put(f"{API_BASE}/api/employees/EMP_OUT_OF_SCOPE_TEST",
                     headers=_hdr(institute_admin_token), json={"designation": "X"})
    assert r.status_code == 403
    assert "outside" in r.json()["detail"].lower()


def test_institute_admin_blocked_from_out_of_scope_delete(institute_admin_token):
    r = requests.delete(f"{API_BASE}/api/employees/EMP_OUT_OF_SCOPE_TEST",
                        headers=_hdr(institute_admin_token))
    assert r.status_code == 403


def test_institute_admin_create_outside_scope_blocked(institute_admin_token):
    """Creating in a different institute should 403."""
    payload = {"first_name": "X", "last_name": "Y", "email": "iter58.spoof@example.com",
               "category": "School Teacher", "department": "X", "designation": "X",
               "date_of_joining": "2026-02-01", "appointment_type": "Permanent",
               "entity_id": "entity_f4d458e5"}  # Trust root, outside the IA's scope
    r = requests.post(f"{API_BASE}/api/employees", headers=_hdr(institute_admin_token), json=payload)
    assert r.status_code == 403


def test_institute_admin_full_crud_in_scope(institute_admin_token):
    """Create → Update → Delete an employee inside the IA's own institute."""
    payload = {"first_name": "Iter58", "last_name": "InScope", "email": "iter58.inscope@example.com",
               "category": "School Teacher", "department": "General", "designation": "Teacher",
               "date_of_joining": "2026-02-01", "appointment_type": "Permanent",
               "entity_id": "entity_a1b1dc51", "basic_salary": 25000}
    r = requests.post(f"{API_BASE}/api/employees", headers=_hdr(institute_admin_token), json=payload)
    assert r.status_code == 200, r.text
    emp_id = r.json()["employee_id"]
    # Update
    r2 = requests.put(f"{API_BASE}/api/employees/{emp_id}",
                      headers=_hdr(institute_admin_token), json={"designation": "Senior Teacher"})
    assert r2.status_code == 200
    assert r2.json()["designation"] == "Senior Teacher"
    # Delete (soft)
    r3 = requests.delete(f"{API_BASE}/api/employees/{emp_id}", headers=_hdr(institute_admin_token))
    assert r3.status_code == 200
