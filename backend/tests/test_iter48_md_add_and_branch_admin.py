"""Iteration 48 — Master Directory Add Employee + extra filters + branch_admin can add children.

New capabilities:
- POST /api/admin/master-directory creates employee + user atomically (super admin).
- GET /api/admin/master-directory accepts designation, category, appointment_type filters.
- POST /api/entities now allows branch_admin to create entities inside their subtree.
  Cross-scope creation returns 403.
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


def test_md_create_employee_returns_temp_password(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    payload = {
        "first_name": f"MDTest{sfx}",
        "last_name": "Auto",
        "email": f"mdtest_{sfx}@example.com",
        "department": "CSE",
        "designation": "Assistant Professor",
        "category": "Teaching",
        "appointment_type": "Permanent",
        "role": "employee",
    }
    r = requests.post(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token), json=payload, timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["employee_id"].startswith("EMP")
    assert data["email"] == payload["email"]
    assert data["temp_password"]
    # Login with the temp password works
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": payload["email"], "password": data["temp_password"]}, timeout=10)
    assert rl.status_code == 200, rl.text
    # Cleanup — soft delete
    requests.delete(f"{BASE}/api/admin/master-directory/{data['employee_id']}?hard=true&delete_history=true",
                    headers=_h(super_token), timeout=10)


def test_md_create_rejects_duplicate_email(super_token):
    r = requests.post(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token),
                      json={"first_name": "Dup", "email": "sagar.chavan@sginstitute.in"}, timeout=10)
    assert r.status_code == 409


def test_md_create_requires_email_and_name(super_token):
    r = requests.post(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token), json={"first_name": "OnlyName"}, timeout=10)
    assert r.status_code == 400


def test_md_filters_designation(super_token):
    # Make sure the endpoint accepts the new filters without crashing
    for f in ("designation", "category", "appointment_type"):
        r = requests.get(f"{BASE}/api/admin/master-directory?{f}=NONEXISTENT_XYZ",
                         headers=_h(super_token), timeout=10)
        assert r.status_code == 200, r.text
        assert r.json().get("count") == 0


def test_branch_admin_can_create_child_entity(super_token):
    sfx = uuid.uuid4().hex[:5].upper()
    # 1) Super admin creates an institute + branch_admin
    payload = {
        "institute": {"name": f"BAInst_{sfx}", "type": "University (UGC)", "code": f"BA{sfx}",
                      "city": "Kolhapur", "state": "Maharashtra"},
        "branches": [],
        "admin": {"name": f"BAAdmin_{sfx}", "email": f"baadmin_{sfx.lower()}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    inst_id = data["institute"]["entity_id"]
    creds = data["admin"]

    # 2) Branch admin logs in
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": creds["email"], "password": creds["temp_password"]}, timeout=10)
    assert rl.status_code == 200
    ba_tok = rl.json()["access_token"]

    # 3) Branch admin creates a child branch under their institute — SHOULD succeed
    r2 = requests.post(f"{BASE}/api/entities", headers=_h(ba_tok),
                       json={"name": f"CHBR_{sfx}", "type": "Branch", "code": f"CB{sfx}",
                             "city": "Atigre", "parent_entity_id": inst_id}, timeout=10)
    assert r2.status_code == 200, r2.text
    child_id = r2.json()["entity_id"]

    # 4) Branch admin tries to create a branch OUTSIDE their subtree (under root/None) — SHOULD 403
    r3 = requests.post(f"{BASE}/api/entities", headers=_h(ba_tok),
                       json={"name": f"OUT_{sfx}", "type": "Branch", "code": f"OUT{sfx}", "city": "X"}, timeout=10)
    assert r3.status_code == 403

    # 5) Cleanup
    requests.delete(f"{BASE}/api/entities/{child_id}", headers=_h(super_token), timeout=10)
    for b in data.get("branches", []):
        requests.delete(f"{BASE}/api/entities/{b['entity_id']}", headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/entities/{inst_id}", headers=_h(super_token), timeout=10)


def test_non_super_cannot_call_md_create(super_token):
    """Plain employee cannot create via Master Directory."""
    # Create a throwaway employee
    sfx = uuid.uuid4().hex[:6].lower()
    cr = requests.post(f"{BASE}/api/admin/master-directory",
                       headers=_h(super_token),
                       json={"first_name": f"Plain{sfx}", "email": f"plain_{sfx}@example.com",
                             "role": "employee"}, timeout=10)
    assert cr.status_code == 200
    creds_email = f"plain_{sfx}@example.com"
    creds_pw = cr.json()["temp_password"]
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": creds_email, "password": creds_pw}, timeout=10)
    assert rl.status_code == 200
    tok = rl.json()["access_token"]
    r = requests.post(f"{BASE}/api/admin/master-directory",
                      headers=_h(tok),
                      json={"first_name": "Nope", "email": f"nope_{sfx}@example.com"}, timeout=10)
    assert r.status_code == 403
    # cleanup
    requests.delete(f"{BASE}/api/admin/master-directory/{cr.json()['employee_id']}?hard=true&delete_history=true",
                    headers=_h(super_token), timeout=10)
