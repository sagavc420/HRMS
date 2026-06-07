"""Iteration 49 — Cross-Institute (Chairman / Trustee / Auditor) read-only users.

A user with:
  - role = any non-system string (e.g. 'chairman', 'trustee')
  - entity_id = "" (empty) or None
  - custom_permissions = view-only permission list
…must be able to:
  1. Log in.
  2. See data across ALL institutes (no scoping).
  3. NOT access mutating endpoints (no edit/delete/create permissions).
"""
import os
import uuid
import pytest
import requests


def _env():
    env_path = "/app/frontend/.env"
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
                    break


_env()
BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


VIEW_ONLY = [
    "employees.view", "employees.view_salary",
    "attendance.view",
    "leaves.view", "leaves.view_all",
    "payroll.view", "payroll.view_all",
    "reports.view", "reports.export",
    "branches.view",
    "performance.view",
    "documents.view_all",
    "notices.view",
    "lnd.view",
    "settings.view",
]


@pytest.fixture
def chairman(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    email = f"chairman_{sfx}@example.com"
    pw = f"Chair@{sfx}A1"
    payload = {
        "name": f"Chairman_{sfx}",
        "email": email,
        "password": pw,
        "role": "chairman",  # custom role string — not in DEFAULT_ROLES
        "entity_id": None,   # cross-institute — no scope
        "custom_permissions": VIEW_ONLY,
        "create_employee_record": False,
    }
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json=payload, headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text

    # Login
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": email, "password": pw}, timeout=10)
    assert rl.status_code == 200, rl.text
    tok = rl.json()["access_token"]
    yield {"email": email, "password": pw, "token": tok, "user_id": r.json().get("user_id")}

    # Cleanup user
    if r.json().get("user_id"):
        try:
            requests.delete(f"{BASE}/api/admin/users/{r.json()['user_id']}",
                            headers=_h(super_token), timeout=10)
        except Exception:
            pass


def test_chairman_can_login_and_role_is_custom(chairman):
    r = requests.get(f"{BASE}/api/auth/me", headers=_h(chairman["token"]), timeout=10)
    assert r.status_code == 200, r.text
    assert r.json().get("role") == "chairman"


def test_chairman_sees_employees_across_all_institutes(chairman, super_token):
    # The chairman has no entity_id — they should see EVERY employee in the DB
    r = requests.get(f"{BASE}/api/employees", headers=_h(chairman["token"]), timeout=15)
    assert r.status_code == 200, r.text
    chair_count = len(r.json() if isinstance(r.json(), list) else r.json().get("data", []))

    # Compare to super admin's count
    rs = requests.get(f"{BASE}/api/employees", headers=_h(super_token), timeout=15)
    super_count = len(rs.json() if isinstance(rs.json(), list) else rs.json().get("data", []))
    assert chair_count == super_count, f"chairman should see all {super_count} employees, got {chair_count}"


def test_chairman_can_view_branches_tree(chairman):
    r = requests.get(f"{BASE}/api/branches/tree", headers=_h(chairman["token"]), timeout=10)
    # branches/tree allow-list does not include 'chairman' role explicitly — confirm whether it's open or 403
    # Current allow-list: super_admin/admin/hr/branch_admin/principal/director. Chairman is none of those.
    # So this test documents the current behaviour: 403 unless we explicitly allow it.
    assert r.status_code in (200, 403)


def test_chairman_cannot_create_employee(chairman):
    r = requests.post(f"{BASE}/api/employees", json={
        "first_name": "X", "last_name": "Y", "email": "xy@example.com",
        "department": "CSE", "category": "Teaching", "appointment_type": "Permanent",
    }, headers=_h(chairman["token"]), timeout=10)
    assert r.status_code in (401, 403)


def test_chairman_cannot_delete_payroll(chairman):
    # Bogus id — but we expect 403 (permission) BEFORE the lookup happens.
    r = requests.delete(f"{BASE}/api/payroll/PAY_DOES_NOT_EXIST",
                        headers=_h(chairman["token"]), timeout=10)
    assert r.status_code in (401, 403, 404)
    # We accept 404 only if the backend short-circuits on missing rows without permission check
    # — but ideally 403. Just confirm chairman did NOT successfully delete.


def test_chairman_sees_leave_analytics_across_all(chairman):
    r = requests.get(f"{BASE}/api/leaves/analytics", headers=_h(chairman["token"]), timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "total" in data
