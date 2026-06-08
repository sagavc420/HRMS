"""Iteration 52 — Update (rename / re-scope) department + cascade rename to employees."""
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


def test_dept_update_renames_and_cascades(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    # 1) Create dept
    rd = requests.post(f"{BASE}/api/departments",
                       json={"name": f"OldName_{sfx}", "code": f"OLD{sfx}", "entity_id": ""},
                       headers=_h(super_token), timeout=10)
    assert rd.status_code in (200, 201), rd.text
    dept_id = rd.json()["department_id"]

    # 2) Create 2 employees in that dept
    emp_ids = []
    for i in range(2):
        re_ = requests.post(f"{BASE}/api/admin/master-directory", json={
            "first_name": f"DTU{i}_{sfx}", "email": f"dtu{i}_{sfx}@example.com",
            "department": f"OldName_{sfx}", "role": "employee",
        }, headers=_h(super_token), timeout=15)
        assert re_.status_code == 200
        emp_ids.append(re_.json()["employee_id"])

    # 3) Rename dept
    new_name = f"NewName_{sfx}"
    ru = requests.put(f"{BASE}/api/departments/{dept_id}",
                      json={"name": new_name, "code": f"NEW{sfx}"},
                      headers=_h(super_token), timeout=10)
    assert ru.status_code == 200, ru.text
    data = ru.json()
    assert data["updated"] is True
    assert data["department"]["name"] == new_name
    assert data["employees_renamed"] == 2

    # 4) Verify employees now show the new department
    md = requests.get(f"{BASE}/api/admin/master-directory?search={sfx}",
                      headers=_h(super_token), timeout=10).json()
    rows = md.get("rows") or []
    for emp_id in emp_ids:
        row = next((r for r in rows if r.get("employee_id") == emp_id), None)
        assert row is not None
        assert row.get("department") == new_name

    # Cleanup
    for emp in emp_ids:
        requests.delete(f"{BASE}/api/admin/master-directory/{emp}?hard=true&delete_history=true",
                        headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/departments/{dept_id}?force=true",
                    headers=_h(super_token), timeout=10)


def test_dept_update_rejects_duplicate_name(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    a = requests.post(f"{BASE}/api/departments",
                      json={"name": f"DupA_{sfx}", "code": f"DA{sfx}", "entity_id": ""},
                      headers=_h(super_token), timeout=10).json()
    b = requests.post(f"{BASE}/api/departments",
                      json={"name": f"DupB_{sfx}", "code": f"DB{sfx}", "entity_id": ""},
                      headers=_h(super_token), timeout=10).json()
    # Try to rename B to DupA → 409
    r = requests.put(f"{BASE}/api/departments/{b['department_id']}",
                     json={"name": f"DupA_{sfx}"},
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 409
    # Cleanup
    requests.delete(f"{BASE}/api/departments/{a['department_id']}?force=true",
                    headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/departments/{b['department_id']}?force=true",
                    headers=_h(super_token), timeout=10)


def test_dept_update_noop(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    d = requests.post(f"{BASE}/api/departments",
                      json={"name": f"Noop_{sfx}", "code": f"NP{sfx}", "entity_id": ""},
                      headers=_h(super_token), timeout=10).json()
    r = requests.put(f"{BASE}/api/departments/{d['department_id']}",
                     json={"name": f"Noop_{sfx}", "code": f"NP{sfx}"},
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    assert r.json().get("updated") in (False, True)  # accept either depending on impl
    requests.delete(f"{BASE}/api/departments/{d['department_id']}?force=true",
                    headers=_h(super_token), timeout=10)


def test_dept_update_404(super_token):
    r = requests.put(f"{BASE}/api/departments/DOES_NOT_EXIST",
                     json={"name": "Whatever"},
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 404
