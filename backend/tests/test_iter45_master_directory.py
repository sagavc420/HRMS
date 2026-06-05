"""Iteration 45 — Master Employee Directory (Super Admin universal CRUD with propagation)."""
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


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def fresh_employee(super_token):
    suffix = uuid.uuid4().hex[:6]
    email = f"md_emp_{suffix}@example.com"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email, "password": "TempPass@123", "name": "Test Person",
                            "role": "employee", "department": "InitialDept",
                            "designation": "Junior Lecturer", "category": "Teaching"},
                      headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text
    # Look up the employee_id via master directory
    md = requests.get(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token), params={"search": email}, timeout=10).json()
    row = next(r for r in md["rows"] if r["email"].lower() == email)
    yield {"email": email, "row": row}
    # cleanup hard
    requests.delete(f"{BASE}/api/admin/master-directory/{row['employee_id']}",
                    headers=_h(super_token), params={"hard": "true", "delete_history": "true"}, timeout=10)


def test_master_directory_lists_with_enrichment(super_token, fresh_employee):
    r = requests.get(f"{BASE}/api/admin/master-directory",
                     headers=_h(super_token), params={"search": fresh_employee["email"]}, timeout=10)
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert any(x["email"].lower() == fresh_employee["email"] for x in rows)
    me = next(x for x in rows if x["email"].lower() == fresh_employee["email"])
    # Enrichment fields present
    for k in ("role", "department", "designation", "category", "entity_name", "is_active"):
        assert k in me


def test_update_employee_propagates_to_user(super_token, fresh_employee):
    emp_id = fresh_employee["row"]["employee_id"]
    payload = {
        "first_name": "Renamed",
        "last_name": "Person",
        "department": "PropagatedDept",
        "designation": "Senior Lecturer",
        "role": "hod",
    }
    r = requests.put(f"{BASE}/api/admin/master-directory/{emp_id}",
                     json=payload, headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text

    # Check that the linked user got role + department + name updates
    users = requests.get(f"{BASE}/api/users", headers=_h(super_token), timeout=10).json()
    me = next(u for u in users if u["email"].lower() == fresh_employee["email"])
    assert me["role"] == "hod"
    assert me["department"] == "PropagatedDept"
    assert "Renamed" in (me.get("name") or "")


def test_bulk_update_changes_many(super_token, fresh_employee):
    # Create a second employee
    sfx = uuid.uuid4().hex[:5]
    email2 = f"md_emp_{sfx}@example.com"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email2, "password": "TempPass@123", "name": "Other Person",
                            "role": "employee", "department": "Misc"},
                      headers=_h(super_token), timeout=15)
    assert r.status_code == 200
    md = requests.get(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token), params={"search": email2}, timeout=10).json()
    emp2 = next(x for x in md["rows"] if x["email"].lower() == email2)["employee_id"]
    emp1 = fresh_employee["row"]["employee_id"]
    try:
        r = requests.post(f"{BASE}/api/admin/master-directory/bulk-update",
                          json={"employee_ids": [emp1, emp2],
                                "changes": {"department": "BulkDept", "designation": "Bulk Role"}},
                          headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 2
        # Verify
        md2 = requests.get(f"{BASE}/api/admin/master-directory",
                           headers=_h(super_token), params={"department": "BulkDept"}, timeout=10).json()
        ids = {x["employee_id"] for x in md2["rows"]}
        assert emp1 in ids and emp2 in ids
    finally:
        requests.delete(f"{BASE}/api/admin/master-directory/{emp2}",
                        headers=_h(super_token), params={"hard": "true"}, timeout=10)


def test_soft_delete_then_hard_delete(super_token):
    sfx = uuid.uuid4().hex[:5]
    email = f"md_del_{sfx}@example.com"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email, "password": "TempPass@123", "name": "Del Me", "role": "employee"},
                      headers=_h(super_token), timeout=15)
    md = requests.get(f"{BASE}/api/admin/master-directory",
                      headers=_h(super_token), params={"search": email}, timeout=10).json()
    emp_id = next(x for x in md["rows"] if x["email"].lower() == email)["employee_id"]

    # Soft delete
    r = requests.delete(f"{BASE}/api/admin/master-directory/{emp_id}",
                        headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    assert r.json()["deleted"] == "soft"
    # The row should still exist but is_active=False; lookup with status=inactive
    md_inact = requests.get(f"{BASE}/api/admin/master-directory",
                            headers=_h(super_token), params={"search": email, "status": "inactive"}, timeout=10).json()
    me = next((x for x in md_inact["rows"] if x["email"].lower() == email), None)
    assert me is not None and me["is_active"] is False

    # Hard delete
    r = requests.delete(f"{BASE}/api/admin/master-directory/{emp_id}",
                        headers=_h(super_token), params={"hard": "true", "delete_history": "true"}, timeout=10)
    assert r.status_code == 200
    assert r.json()["deleted"] == "hard"
    md3 = requests.get(f"{BASE}/api/admin/master-directory",
                       headers=_h(super_token), params={"search": email, "status": "all"}, timeout=10).json()
    assert all(x["email"].lower() != email for x in md3["rows"])


def test_meta_endpoint(super_token):
    r = requests.get(f"{BASE}/api/admin/master-directory/meta",
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    data = r.json()
    for k in ("departments", "designations", "categories", "roles", "entities"):
        assert k in data


def test_non_super_admin_blocked(super_token):
    sfx = uuid.uuid4().hex[:5]
    email = f"md_block_{sfx}@example.com"
    requests.post(f"{BASE}/api/admin/create-user",
                  json={"email": email, "password": "TempPass@123", "name": "Block Me", "role": "employee"},
                  headers=_h(super_token), timeout=15)
    try:
        tok = requests.post(f"{BASE}/api/auth/login",
                            json={"email": email, "password": "TempPass@123"}, timeout=10).json()["access_token"]
        r = requests.get(f"{BASE}/api/admin/master-directory", headers=_h(tok), timeout=10)
        assert r.status_code == 403
    finally:
        # cleanup
        md = requests.get(f"{BASE}/api/admin/master-directory",
                          headers=_h(super_token), params={"search": email, "status": "all"}, timeout=10).json()
        if md["rows"]:
            requests.delete(f"{BASE}/api/admin/master-directory/{md['rows'][0]['employee_id']}",
                            headers=_h(super_token), params={"hard": "true"}, timeout=10)
