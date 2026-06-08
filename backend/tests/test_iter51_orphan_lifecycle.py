"""Iteration 51 — Orphan-user lifecycle in Data Integrity."""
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


@pytest.fixture
def orphan_user(super_token):
    """Create a user with no matching Employee record."""
    sfx = uuid.uuid4().hex[:6].lower()
    email = f"orph_{sfx}@example.com"
    pw = f"Orph@{sfx}A1"
    payload = {
        "name": f"Orphan_{sfx}",
        "email": email,
        "password": pw,
        "role": "employee",
        "create_employee_record": False,  # the key — no employee record
    }
    r = requests.post(f"{BASE}/api/admin/create-user", json=payload, headers=_h(super_token), timeout=15)
    assert r.status_code == 200, r.text
    yield {"user_id": r.json().get("user_id"), "email": email, "name": payload["name"]}
    # Cleanup if still exists
    try:
        requests.delete(f"{BASE}/api/data-integrity/orphan-users/{r.json().get('user_id')}",
                        headers=_h(super_token), timeout=10)
    except Exception:
        pass


def test_orphan_appears_in_list(super_token, orphan_user):
    r = requests.get(f"{BASE}/api/data-integrity/orphan-users", headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    emails = {(u.get("email") or "").lower() for u in r.json().get("users", [])}
    assert orphan_user["email"] in emails


def test_match_suggestions_endpoint(super_token, orphan_user):
    r = requests.get(f"{BASE}/api/data-integrity/orphan-users/{orphan_user['user_id']}/suggestions",
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    data = r.json()
    assert data.get("user", {}).get("user_id") == orphan_user["user_id"]
    assert isinstance(data.get("matches"), list)


def test_change_department_on_orphan(super_token, orphan_user):
    r = requests.put(f"{BASE}/api/data-integrity/orphan-users/{orphan_user['user_id']}/change-department",
                     json={"department": "Civil Engineering"}, headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    assert r.json().get("department") == "Civil Engineering"


def test_delete_orphan_user(super_token, orphan_user):
    r = requests.delete(f"{BASE}/api/data-integrity/orphan-users/{orphan_user['user_id']}",
                        headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    assert r.json().get("deleted") is True
    # Should no longer appear
    r2 = requests.get(f"{BASE}/api/data-integrity/orphan-users", headers=_h(super_token), timeout=10)
    emails = {(u.get("email") or "").lower() for u in r2.json().get("users", [])}
    assert orphan_user["email"] not in emails


def test_delete_refuses_when_employee_exists(super_token):
    """If the user actually has an Employee record (i.e. NOT an orphan), the orphan-delete
    endpoint should refuse with 409 to prevent accidental data loss."""
    sfx = uuid.uuid4().hex[:6].lower()
    cr = requests.post(f"{BASE}/api/admin/master-directory", json={
        "first_name": f"Linked_{sfx}", "email": f"linked_{sfx}@example.com",
    }, headers=_h(super_token), timeout=15)
    assert cr.status_code == 200
    user_id = cr.json()["user_id"]
    r = requests.delete(f"{BASE}/api/data-integrity/orphan-users/{user_id}",
                        headers=_h(super_token), timeout=10)
    assert r.status_code == 409, r.text
    # Cleanup
    requests.delete(f"{BASE}/api/admin/master-directory/{cr.json()['employee_id']}?hard=true&delete_history=true",
                    headers=_h(super_token), timeout=10)


def test_merge_orphan_into_employee(super_token):
    """End-to-end: create real employee A + orphan B with same name. Merge B into A."""
    sfx = uuid.uuid4().hex[:6].lower()
    # Real employee A
    a = requests.post(f"{BASE}/api/admin/master-directory", json={
        "first_name": "Sagar", "last_name": f"Test_{sfx}", "email": f"sagar_a_{sfx}@example.com",
    }, headers=_h(super_token), timeout=15)
    assert a.status_code == 200, a.text
    emp_id = a.json()["employee_id"]

    # Orphan B (same name, different email — typical duplicate)
    b = requests.post(f"{BASE}/api/admin/create-user", json={
        "name": f"Sagar Test_{sfx}", "email": f"sagar_b_{sfx}@example.com",
        "password": "DummyPwd@1234", "role": "employee", "create_employee_record": False,
    }, headers=_h(super_token), timeout=15)
    assert b.status_code == 200
    orphan_uid = b.json()["user_id"]

    # Match suggestions should surface A as a top match
    sm = requests.get(f"{BASE}/api/data-integrity/orphan-users/{orphan_uid}/suggestions",
                      headers=_h(super_token), timeout=10)
    assert sm.status_code == 200
    top_ids = [m["employee_id"] for m in sm.json().get("matches", [])]
    assert emp_id in top_ids

    # Merge
    r = requests.post(f"{BASE}/api/data-integrity/orphan-users/{orphan_uid}/merge-into/{emp_id}",
                      headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    assert r.json().get("merged") is True

    # Orphan user should be gone
    olist = requests.get(f"{BASE}/api/data-integrity/orphan-users", headers=_h(super_token), timeout=10).json()
    oids = {u.get("user_id") for u in olist.get("users", [])}
    assert orphan_uid not in oids

    # Cleanup employee
    requests.delete(f"{BASE}/api/admin/master-directory/{emp_id}?hard=true&delete_history=true",
                    headers=_h(super_token), timeout=10)
