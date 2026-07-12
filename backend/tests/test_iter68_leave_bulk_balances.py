"""Iteration 68 — Leave Policy: bulk-assign, balances/all, bulk-delete, name-backfill, RBAC."""
import os
import uuid
import pytest
import requests
from datetime import date, timedelta

BASE = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE}/api"
ENTITY = "entity_a1b1dc51"

ADMIN = ("sagar.chavan@sginstitute.in", "admin123")
HOD = ("hod.cse@sginstitute.in", "hod123")


def _login(email, pwd):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": pwd}, timeout=30)
    assert r.status_code == 200, f"login failed for {email}: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_headers():
    return {"Authorization": f"Bearer {_login(*ADMIN)}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def hod_headers():
    return {"Authorization": f"Bearer {_login(*HOD)}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def two_emp_ids(admin_headers):
    r = requests.get(f"{API}/employees?entity_id={ENTITY}", headers=admin_headers, timeout=30)
    assert r.status_code == 200
    emps = r.json()
    assert len(emps) >= 2, "need at least 2 employees in entity"
    return [emps[0]["employee_id"], emps[1]["employee_id"]], emps[0]


# ---- 1. Bulk assign ----
def test_bulk_assign(admin_headers, two_emp_ids):
    ids, _ = two_emp_ids
    r = requests.post(
        f"{API}/leaves/balance/bulk-assign",
        json={"employee_ids": ids, "leave_type": "Casual Leave", "total": 12, "reason": "iter68 test"},
        headers=admin_headers, timeout=30,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data.get("updated") == 2, data

    # Verify each balance total=12 balance=12-used
    for eid in ids:
        g = requests.get(f"{API}/leaves/balance/{eid}", headers=admin_headers, timeout=30)
        assert g.status_code == 200, g.text
        bals = g.json()
        # response could be list or dict
        found = None
        if isinstance(bals, list):
            found = next((b for b in bals if b.get("leave_type") == "Casual Leave"), None)
        elif isinstance(bals, dict):
            found = bals.get("Casual Leave") or bals.get("balances", {}).get("Casual Leave")
        assert found is not None, f"Casual Leave balance not found for {eid}: {bals}"
        total = found.get("total") if isinstance(found, dict) else None
        assert total == 12, f"expected total=12, got {found}"


def test_bulk_assign_preserves_used(admin_headers, two_emp_ids):
    from pymongo import MongoClient
    ids, _ = two_emp_ids
    eid = ids[0]
    # Directly set used=3 via db
    client = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"))
    dbname = os.environ.get("DB_NAME", "sgi_hrms")
    client[dbname].leave_balances.update_one(
        {"employee_id": eid, "leave_type": "Casual Leave"},
        {"$set": {"used": 3}},
    )
    # Re-assign total=10
    r = requests.post(
        f"{API}/leaves/balance/bulk-assign",
        json={"employee_ids": [eid], "leave_type": "Casual Leave", "total": 10, "reason": "used-preserve"},
        headers=admin_headers, timeout=30,
    )
    assert r.status_code == 200
    doc = client[dbname].leave_balances.find_one({"employee_id": eid, "leave_type": "Casual Leave"})
    assert doc["total"] == 10
    assert doc["used"] == 3, f"used lost: {doc}"
    assert doc["balance"] == 7, f"balance should be total-used=7, got {doc}"


def test_policy_log_created(admin_headers, two_emp_ids):
    ids, _ = two_emp_ids
    r = requests.get(f"{API}/leave-policy-logs?employee_id={ids[0]}", headers=admin_headers, timeout=30)
    assert r.status_code == 200
    logs = r.json()
    assert any(l.get("action") == "bulk_assignment" for l in logs), "no bulk_assignment log"


# ---- 2. balances/all ----
def test_balances_all(admin_headers):
    r = requests.get(f"{API}/leaves/balances/all?entity_id={ENTITY}", headers=admin_headers, timeout=30)
    assert r.status_code == 200, r.text
    rows = r.json()
    assert isinstance(rows, list) and len(rows) > 0
    row = rows[0]
    for k in ("employee_id", "employee_name", "department", "designation", "balances"):
        assert k in row, f"missing key {k} in {row.keys()}"


def test_balances_all_filters(admin_headers, two_emp_ids):
    _, emp0 = two_emp_ids
    dept = emp0.get("department")
    desig = emp0.get("designation")
    if dept:
        r = requests.get(f"{API}/leaves/balances/all?entity_id={ENTITY}&department={dept}", headers=admin_headers, timeout=30)
        assert r.status_code == 200
        rows = r.json()
        assert all(row["department"] == dept for row in rows), "dept filter leak"
    if desig:
        r = requests.get(f"{API}/leaves/balances/all?entity_id={ENTITY}&designation={desig}", headers=admin_headers, timeout=30)
        assert r.status_code == 200
        rows = r.json()
        assert all(row["designation"] == desig for row in rows), "desig filter leak"


# ---- 3. Bulk delete ----
def test_bulk_delete_specific_type(admin_headers, two_emp_ids):
    ids, _ = two_emp_ids
    # Ensure both CL and EL exist
    requests.post(f"{API}/leaves/balance/bulk-assign",
                  json={"employee_ids": [ids[1]], "leave_type": "Casual Leave", "total": 8},
                  headers=admin_headers, timeout=30)
    requests.post(f"{API}/leaves/balance/bulk-assign",
                  json={"employee_ids": [ids[1]], "leave_type": "Earned Leave", "total": 15},
                  headers=admin_headers, timeout=30)

    r = requests.post(f"{API}/leaves/balances/bulk-delete",
                      json={"employee_ids": [ids[1]], "leave_type": "Casual Leave"},
                      headers=admin_headers, timeout=30)
    assert r.status_code == 200, r.text
    assert r.json().get("deleted") >= 1

    # Verify only CL removed, EL remains
    g = requests.get(f"{API}/leaves/balance/{ids[1]}", headers=admin_headers, timeout=30)
    bals = g.json()
    types = []
    if isinstance(bals, list):
        types = [b.get("leave_type") for b in bals]
    elif isinstance(bals, dict):
        types = list(bals.keys())
    assert "Casual Leave" not in types, f"Casual Leave still present: {types}"


def test_bulk_delete_all_types(admin_headers, two_emp_ids):
    ids, _ = two_emp_ids
    # Assign a fresh one
    requests.post(f"{API}/leaves/balance/bulk-assign",
                  json={"employee_ids": [ids[1]], "leave_type": "Medical Leave", "total": 5},
                  headers=admin_headers, timeout=30)
    r = requests.post(f"{API}/leaves/balances/bulk-delete",
                      json={"employee_ids": [ids[1]]},
                      headers=admin_headers, timeout=30)
    assert r.status_code == 200, r.text
    from pymongo import MongoClient
    client = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"))
    dbname = os.environ.get("DB_NAME", "sgi_hrms")
    remaining = list(client[dbname].leave_balances.find({"employee_id": ids[1]}))
    assert len(remaining) == 0, f"expected all deleted; remaining: {remaining}"


# ---- 4. RBAC ----
def test_rbac_bulk_assign_403(hod_headers, two_emp_ids):
    ids, _ = two_emp_ids
    r = requests.post(f"{API}/leaves/balance/bulk-assign",
                      json={"employee_ids": ids, "leave_type": "Casual Leave", "total": 5},
                      headers=hod_headers, timeout=30)
    assert r.status_code == 403, r.text


def test_rbac_bulk_delete_403(hod_headers, two_emp_ids):
    ids, _ = two_emp_ids
    r = requests.post(f"{API}/leaves/balances/bulk-delete",
                      json={"employee_ids": ids, "leave_type": "Casual Leave"},
                      headers=hod_headers, timeout=30)
    assert r.status_code == 403, r.text


# ---- 5. Blank name backfill ----
def test_leave_create_backfills_name(admin_headers, two_emp_ids):
    ids, emp0 = two_emp_ids
    today = date.today()
    payload = {
        "employee_id": emp0["employee_id"],
        "employee_name": "",  # blank!
        "entity_id": ENTITY,
        "leave_type": "Casual Leave",
        "start_date": today.isoformat(),
        "end_date": today.isoformat(),
        "days": 1,
        "reason": "iter68 backfill test",
    }
    r = requests.post(f"{API}/leaves", json=payload, headers=admin_headers, timeout=30)
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert (body.get("employee_name") or "").strip(), f"employee_name not backfilled: {body}"

    # Cleanup
    leave_id = body.get("leave_id")
    if leave_id:
        requests.delete(f"{API}/leaves/{leave_id}", headers=admin_headers, timeout=30)


def test_get_leaves_backfills_blank_names(admin_headers, two_emp_ids):
    """Insert a leave doc directly with blank name and confirm GET backfills."""
    from pymongo import MongoClient
    ids, emp0 = two_emp_ids
    client = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"))
    dbname = os.environ.get("DB_NAME", "sgi_hrms")
    leave_id = f"lv_iter68_{uuid.uuid4().hex[:8]}"
    client[dbname].leave_requests.insert_one({
        "leave_id": leave_id,
        "employee_id": emp0["employee_id"],
        "employee_name": "",
        "entity_id": ENTITY,
        "leave_type": "Casual Leave",
        "start_date": date.today().isoformat(),
        "end_date": date.today().isoformat(),
        "days": 1,
        "reason": "blank name",
        "status": "pending",
        "current_approval_level": "L1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    try:
        r = requests.get(f"{API}/leaves?entity_id={ENTITY}", headers=admin_headers, timeout=30)
        assert r.status_code == 200
        leaves = r.json()
        # Find the seeded one
        seeded = next((l for l in leaves if l.get("leave_id") == leave_id), None)
        assert seeded is not None, "seeded leave not returned"
        assert (seeded.get("employee_name") or "").strip(), f"name not backfilled: {seeded}"
        # And check no blank names in response overall
        blanks = [l for l in leaves if not (l.get("employee_name") or "").strip()]
        assert len(blanks) == 0, f"{len(blanks)} leaves still have blank name"
        # Verify persistence in DB
        persisted = client[dbname].leave_requests.find_one({"leave_id": leave_id})
        assert (persisted.get("employee_name") or "").strip(), "DB not updated"
    finally:
        client[dbname].leave_requests.delete_one({"leave_id": leave_id})
