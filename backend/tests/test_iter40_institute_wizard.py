"""Iteration 40 — Create Institute (with branches + admin) wizard tests.

Covers:
- POST /api/branches/institute-with-branches (success path: institute + 2 branches + admin login)
- Admin can log in immediately
- Admin role is branch_admin and scoped to the new institute
- Duplicate code rejected (409)
- Duplicate admin email rejected (409)
- Non-super-admin rejected (403)
- Tree sort: Trust roots appear before non-Trust roots
- POST /api/admin/create-user honours custom_permissions and works for branch_admin within their scope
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
SUPER_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_PASS = "admin123"


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login", json={"email": SUPER_EMAIL, "password": SUPER_PASS}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def created_institute(super_token):
    suffix = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"PytestInst_{suffix}", "type": "Engineering (AICTE)",
                      "code": f"PI{suffix}", "city": "Pune", "state": "Maharashtra"},
        "branches": [
            {"name": f"PB_A_{suffix}", "code": f"PA{suffix}", "city": "Pune"},
            {"name": f"PB_B_{suffix}", "code": f"PB{suffix}", "city": "Mumbai"},
        ],
        "admin": {"name": f"PAdmin_{suffix}", "email": f"padmin.{suffix.lower()}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=20)
    assert r.status_code == 200, r.text
    data = r.json()
    yield {"payload": payload, "data": data}
    # Cleanup
    for b in data.get("branches", []):
        requests.delete(f"{BASE}/api/entities/{b['entity_id']}", headers=_h(super_token), timeout=10)
    # Delete users/employees/entities
    import asyncio
    # Cleanup via direct entity delete (will fail if users still attached). Try regardless.
    requests.delete(f"{BASE}/api/entities/{data['institute']['entity_id']}", headers=_h(super_token), timeout=10)


def test_institute_wizard_creates_all_three(created_institute):
    data = created_institute["data"]
    assert data["institute"]["entity_id"]
    assert data["institute"]["level"] >= 0
    assert len(data["branches"]) == 2
    # Branches must be children of institute
    for b in data["branches"]:
        assert b["parent_entity_id"] == data["institute"]["entity_id"]
        assert b["level"] == data["institute"]["level"] + 1
        assert data["institute"]["entity_id"] in (b.get("ancestors") or [])
    # Admin returned
    assert data["admin"]["email"]
    assert data["admin"]["temp_password"]
    assert data["admin"]["role"] == "branch_admin"


def test_institute_admin_can_login(created_institute):
    creds = created_institute["data"]["admin"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]},
                      timeout=15)
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["role"] == "branch_admin"
    assert user["entity_id"] == created_institute["data"]["institute"]["entity_id"]
    assert user.get("must_change_password") is True
    # Has at least employees.view + leaves.view + payroll.view permissions
    perms = set(user.get("permissions", []))
    assert "employees.view" in perms
    assert "leaves.view" in perms
    assert "payroll.view" in perms


def test_institute_admin_sees_only_own_scope(created_institute, super_token):
    """When the institute admin lists employees with no filter, they should only see employees
    in their entity + descendants (the seeded admin employee, at minimum)."""
    creds = created_institute["data"]["admin"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]},
                      timeout=10)
    atok = r.json()["access_token"]
    r2 = requests.get(f"{BASE}/api/employees", headers=_h(atok), timeout=10)
    assert r2.status_code == 200
    allowed_entities = {created_institute["data"]["institute"]["entity_id"]} | {b["entity_id"] for b in created_institute["data"]["branches"]}
    for emp in r2.json():
        assert emp.get("entity_id") in allowed_entities, f"Leaked entity {emp.get('entity_id')}"


def test_duplicate_institute_code_rejected(super_token, created_institute):
    code = created_institute["data"]["institute"]["code"]
    payload = {
        "institute": {"name": "Dup", "type": "Branch", "code": code, "city": "X"},
        "branches": [],
        "admin": {"name": "x", "email": f"dup_{uuid.uuid4().hex[:6]}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 409


def test_duplicate_admin_email_rejected(super_token, created_institute):
    email = created_institute["data"]["admin"]["email"]
    suffix = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"X_{suffix}", "type": "Branch", "code": f"XX{suffix}", "city": "X"},
        "branches": [],
        "admin": {"name": "x", "email": email},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 409


def test_non_super_admin_rejected(created_institute):
    creds = created_institute["data"]["admin"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]},
                      timeout=10)
    atok = r.json()["access_token"]
    suffix = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"X_{suffix}", "type": "Branch", "code": f"YY{suffix}", "city": "X"},
        "branches": [],
        "admin": {"name": "x", "email": f"bla_{suffix}@example.com"},
    }
    r2 = requests.post(f"{BASE}/api/branches/institute-with-branches",
                       json=payload, headers=_h(atok), timeout=10)
    assert r2.status_code == 403


def test_branches_tree_trust_first(super_token):
    """Tree must have Trust-level roots (level=0 with 'Trust' in type) before others."""
    r = requests.get(f"{BASE}/api/branches/tree", headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    roots = r.json()["roots"]
    if not roots:
        return  # skip if no roots
    # All Trust nodes should appear at the front of the roots list
    seen_non_trust = False
    for r_ in roots:
        is_trust = "trust" in (r_.get("type") or "").lower()
        if seen_non_trust and is_trust:
            pytest.fail(f"Trust root '{r_['name']}' came AFTER a non-trust root in the list")
        if not is_trust:
            seen_non_trust = True


def test_institute_admin_can_create_employee(created_institute):
    """The institute admin must be able to create a user inside their scope via /admin/create-user."""
    creds = created_institute["data"]["admin"]
    inst_id = created_institute["data"]["institute"]["entity_id"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]},
                      timeout=10)
    atok = r.json()["access_token"]
    new_email = f"emp_{uuid.uuid4().hex[:6]}@example.com"
    r2 = requests.post(f"{BASE}/api/admin/create-user",
                       json={"email": new_email, "password": "TempPass@123", "name": "Test Emp",
                             "role": "employee", "entity_id": inst_id, "department": "Admin",
                             "custom_permissions": ["leaves.apply", "attendance.view"]},
                       headers=_h(atok), timeout=15)
    assert r2.status_code == 200, r2.text
    assert r2.json().get("user_id")


def test_institute_admin_cannot_create_outside_scope(created_institute, super_token):
    """Institute admin cannot create a user in some unrelated entity."""
    # Find a totally separate entity (the existing Trust root or any sibling)
    rr = requests.get(f"{BASE}/api/entities", headers=_h(super_token), timeout=10)
    all_ent = rr.json()
    own_id = created_institute["data"]["institute"]["entity_id"]
    own_branches = {b["entity_id"] for b in created_institute["data"]["branches"]}
    outside = next((e for e in all_ent if e["entity_id"] != own_id and e["entity_id"] not in own_branches), None)
    if not outside:
        return
    creds = created_institute["data"]["admin"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]},
                      timeout=10)
    atok = r.json()["access_token"]
    new_email = f"out_{uuid.uuid4().hex[:6]}@example.com"
    r2 = requests.post(f"{BASE}/api/admin/create-user",
                       json={"email": new_email, "password": "TempPass@123", "name": "Outsider",
                             "role": "employee", "entity_id": outside["entity_id"]},
                       headers=_h(atok), timeout=10)
    assert r2.status_code == 403
