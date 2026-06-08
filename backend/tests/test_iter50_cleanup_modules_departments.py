"""Iteration 50 — Test-data cleanup, Real Trust seed, per-institute modules, Department delete."""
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


def test_cleanup_dry_run_does_not_delete(super_token):
    """Dry-run should return the match list WITHOUT touching the DB."""
    sfx = uuid.uuid4().hex[:5].upper()
    # Create an entity that matches the pattern
    e = requests.post(f"{BASE}/api/entities", json={
        "name": f"TEST_ENT_DRY_{sfx}", "type": "Branch", "code": f"TDRY{sfx}",
    }, headers=_h(super_token), timeout=10)
    assert e.status_code == 200
    eid = e.json()["entity_id"]

    r = requests.post(f"{BASE}/api/branches/cleanup-test-data", json={"dry_run": True},
                      headers=_h(super_token), timeout=15)
    assert r.status_code == 200
    data = r.json()
    assert data["dry_run"] is True
    assert data["would_delete"] >= 1
    eids = {x["entity_id"] for x in data["entities"]}
    assert eid in eids
    # Entity should still exist
    chk = requests.get(f"{BASE}/api/entities", headers=_h(super_token), timeout=10).json()
    assert any(x["entity_id"] == eid for x in chk)
    # Cleanup
    requests.delete(f"{BASE}/api/entities/{eid}", headers=_h(super_token), timeout=10)


def test_seed_real_trust_is_idempotent(super_token):
    """Calling seed-real-trust twice returns the same trust entity_id."""
    p1 = requests.post(f"{BASE}/api/branches/seed-real-trust",
                       json={"name": "Sou. Sushila Dhanchand Ghodawat Charitable Trust", "code": "SSDGCT"},
                       headers=_h(super_token), timeout=15)
    assert p1.status_code == 200
    p2 = requests.post(f"{BASE}/api/branches/seed-real-trust",
                       json={"name": "Sou. Sushila Dhanchand Ghodawat Charitable Trust", "code": "SSDGCT"},
                       headers=_h(super_token), timeout=15)
    assert p2.status_code == 200
    assert p1.json()["trust"]["entity_id"] == p2.json()["trust"]["entity_id"]
    assert p2.json()["created"] is False


def test_institute_wizard_stores_enabled_modules(super_token):
    sfx = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"ModInst_{sfx}", "type": "Engineering (AICTE)", "code": f"MOD{sfx}",
                      "city": "Kolhapur", "enabled_modules": ["attendance", "leaves", "payroll"]},
        "branches": [{"name": f"ModBr_{sfx}", "code": f"MBR{sfx}", "city": "Kolhapur"}],
        "admin": {"name": f"ModAdmin_{sfx}", "email": f"modadmin_{sfx.lower()}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    inst = data["institute"]
    assert inst.get("enabled_modules") == ["attendance", "leaves", "payroll"]
    # Branches inherit the institute's modules
    br = data["branches"][0]
    assert br.get("enabled_modules") == ["attendance", "leaves", "payroll"]

    # Cleanup
    for b in data["branches"]:
        requests.delete(f"{BASE}/api/entities/{b['entity_id']}", headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/entities/{inst['entity_id']}", headers=_h(super_token), timeout=10)


def test_department_delete_blocks_when_in_use(super_token):
    """Creating a dept, assigning an employee to it, deleting → 409."""
    sfx = uuid.uuid4().hex[:5].lower()
    # Create dept
    rd = requests.post(f"{BASE}/api/departments", json={"name": f"DeptTest_{sfx}", "code": f"DT{sfx}", "entity_id": ""},
                       headers=_h(super_token), timeout=10)
    assert rd.status_code in (200, 201), rd.text
    dept_id = rd.json()["department_id"]
    dept_name = rd.json()["name"]

    # Create an employee in that department
    re_ = requests.post(f"{BASE}/api/admin/master-directory", json={
        "first_name": f"DT_Emp_{sfx}", "email": f"dt_emp_{sfx}@example.com",
        "department": dept_name, "role": "employee",
    }, headers=_h(super_token), timeout=15)
    assert re_.status_code == 200
    emp_id = re_.json()["employee_id"]

    # Try to delete dept → expect 409
    r = requests.delete(f"{BASE}/api/departments/{dept_id}", headers=_h(super_token), timeout=10)
    assert r.status_code == 409, r.text

    # Force-delete works
    rf = requests.delete(f"{BASE}/api/departments/{dept_id}?force=true", headers=_h(super_token), timeout=10)
    assert rf.status_code == 200

    # Cleanup employee
    requests.delete(f"{BASE}/api/admin/master-directory/{emp_id}?hard=true&delete_history=true",
                    headers=_h(super_token), timeout=10)


def test_cleanup_unused_departments(super_token):
    """Bulk-delete every department with zero employees."""
    sfx = uuid.uuid4().hex[:5].lower()
    # Create 2 unused departments
    d1 = requests.post(f"{BASE}/api/departments", json={"name": f"Unused1_{sfx}", "code": f"U1{sfx}", "entity_id": ""},
                       headers=_h(super_token), timeout=10).json()
    d2 = requests.post(f"{BASE}/api/departments", json={"name": f"Unused2_{sfx}", "code": f"U2{sfx}", "entity_id": ""},
                       headers=_h(super_token), timeout=10).json()
    r = requests.post(f"{BASE}/api/departments/cleanup-unused", headers=_h(super_token), timeout=15)
    assert r.status_code == 200
    assert r.json()["deleted"] >= 2
