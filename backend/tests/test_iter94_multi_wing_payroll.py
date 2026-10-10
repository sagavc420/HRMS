"""
Iter94 — Multi-wing payroll generate + leaver + coverage diagnostic.

Verifies:
  1. POST /api/payroll/generate-bulk?include_descendants=true generates payroll
     for parent + child (sub-entity) employees + mid-month leaver,
     with auto_added reporting child-wing employee missing from locked snapshot.
  2. GET /api/payroll/coverage returns summary + employees + name_search.
  3. GET /api/employees?month=... includes month-leavers (inactive) while
     the plain call excludes them.
  4. DELETE /api/payroll/bulk/clear is lock-guarded (409) and works (200) unlocked.

Seeds ZTEST-prefixed entities/employees/attendance/approvals/payroll and
cleans up at the end.
"""
import os
import time
import uuid
import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
MONGO_URL = os.environ.get("MONGO_URL") or "mongodb://localhost:27017"
DB_NAME = os.environ.get("DB_NAME") or "test_database"

TEST_MONTH = "2026-10"
MONTH_YEAR, MONTH_NUM = TEST_MONTH.split("-")

PARENT_ID = f"ZTEST_PARENT_{uuid.uuid4().hex[:6]}"
CHILD_ID = f"ZTEST_CHILD_{uuid.uuid4().hex[:6]}"
EMP_ACTIVE = f"ZTEST_EACT_{uuid.uuid4().hex[:6]}"
EMP_LEAVER = f"ZTEST_ELV_{uuid.uuid4().hex[:6]}"
EMP_CHILD = f"ZTEST_ECH_{uuid.uuid4().hex[:6]}"


@pytest.fixture(scope="module")
def mongo():
    client = MongoClient(MONGO_URL)
    db = client[DB_NAME]
    yield db
    client.close()


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"},
                      timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def hdrs(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module", autouse=True)
def seed_and_cleanup(mongo, hdrs):
    db = mongo
    # --- Entities (parent + child with ancestors=[parent])
    db.entities.insert_many([
        {"entity_id": PARENT_ID, "name": "ZTEST Parent Institute",
         "type": "institute", "is_active": True, "ancestors": []},
        {"entity_id": CHILD_ID, "name": "ZTEST CSE Diploma Wing",
         "type": "wing", "is_active": True,
         "ancestors": [PARENT_ID], "parent_id": PARENT_ID},
    ])

    # --- Employees
    def _emp(eid, entity, first, last, active=True, extra=None):
        d = {
            "employee_id": eid, "entity_id": entity,
            "first_name": first, "last_name": last,
            "email": f"{eid.lower()}@ztest.local",
            "department": "CSE", "designation": "Lecturer",
            "category": "Teaching",
            "date_of_joining": "2024-01-01",
            "is_active": active,
            "salary_structure": "consolidated",
            "consolidated_amount": 30000.0,
            "basic_salary": 0, "hra": 0, "da": 0, "special_allowance": 0,
        }
        if extra:
            d.update(extra)
        return d

    db.employees.insert_many([
        _emp(EMP_ACTIVE, PARENT_ID, "ZTactive", "Parentman"),
        _emp(EMP_LEAVER, PARENT_ID, "ZTBepari", "Utkarsha", active=False,
             extra={"exit_date": f"{TEST_MONTH}-18", "exit_reason": "Resignation"}),
        _emp(EMP_CHILD, CHILD_ID, "ZTKomal", "Jadhav"),
    ])

    # --- Attendance records: present days 1..N
    import calendar
    year, mon = int(MONTH_YEAR), int(MONTH_NUM)
    _, last_day = calendar.monthrange(year, mon)

    recs = []
    # Leaver: days 1..18
    for d in range(1, 19):
        recs.append({"employee_id": EMP_LEAVER, "entity_id": PARENT_ID,
                     "date": f"{TEST_MONTH}-{d:02d}", "status": "present",
                     "check_in": "09:00", "check_out": "17:00"})
    # Active parent + child: full month
    for d in range(1, last_day + 1):
        recs.append({"employee_id": EMP_ACTIVE, "entity_id": PARENT_ID,
                     "date": f"{TEST_MONTH}-{d:02d}", "status": "present",
                     "check_in": "09:00", "check_out": "17:00"})
        recs.append({"employee_id": EMP_CHILD, "entity_id": CHILD_ID,
                     "date": f"{TEST_MONTH}-{d:02d}", "status": "present",
                     "check_in": "09:00", "check_out": "17:00"})
    db.attendance.insert_many(recs)

    yield

    # --- Cleanup
    db.payroll.delete_many({"employee_id": {"$in": [EMP_ACTIVE, EMP_LEAVER, EMP_CHILD]}})
    db.monthly_attendance_approvals.delete_many({"entity_id": {"$in": [PARENT_ID, CHILD_ID]}})
    db.attendance.delete_many({"employee_id": {"$in": [EMP_ACTIVE, EMP_LEAVER, EMP_CHILD]}})
    db.employees.delete_many({"employee_id": {"$in": [EMP_ACTIVE, EMP_LEAVER, EMP_CHILD]}})
    db.entities.delete_many({"entity_id": {"$in": [PARENT_ID, CHILD_ID]}})


# --- employees list behavior
def test_employees_without_month_excludes_leaver(hdrs):
    r = requests.get(f"{BASE_URL}/api/employees",
                     params={"entity_id": PARENT_ID, "include_descendants": "true"},
                     headers=hdrs, timeout=30)
    assert r.status_code == 200, r.text
    ids = {e["employee_id"] for e in r.json()}
    assert EMP_ACTIVE in ids
    assert EMP_CHILD in ids
    assert EMP_LEAVER not in ids, "Inactive leaver should NOT appear without month param"


def test_employees_with_month_includes_leaver(hdrs):
    r = requests.get(f"{BASE_URL}/api/employees",
                     params={"entity_id": PARENT_ID,
                             "include_descendants": "true", "month": TEST_MONTH},
                     headers=hdrs, timeout=30)
    assert r.status_code == 200, r.text
    ids = {e["employee_id"] for e in r.json()}
    assert EMP_LEAVER in ids, "Month-leaver must be visible when month passed"
    assert EMP_ACTIVE in ids
    assert EMP_CHILD in ids


# --- lock parent only, then generate at parent with include_descendants
def _lock_parent(hdrs):
    r = requests.post(
        f"{BASE_URL}/api/attendance/monthly-approval/{PARENT_ID}/{TEST_MONTH}/approve",
        headers=hdrs, timeout=60)
    assert r.status_code in (200, 201), r.text


def test_generate_bulk_multi_wing_and_leaver(hdrs, mongo):
    _lock_parent(hdrs)
    time.sleep(0.5)
    r = requests.post(f"{BASE_URL}/api/payroll/generate-bulk",
                      params={"entity_id": PARENT_ID, "month": TEST_MONTH,
                              "include_descendants": "true"},
                      headers=hdrs, timeout=120)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["generated"] == 3, f"expected 3 generated, got {data}"
    assert data["errors"] == [], f"errors not empty: {data['errors']}"
    # child-wing employee auto-added (not in parent's locked snapshot)
    added = " ".join(data.get("auto_added", []))
    assert "ZTKomal" in added or "Jadhav" in added, f"auto_added missing child-wing emp: {data}"

    # DB-level checks
    recs = list(mongo.payroll.find({"month": TEST_MONTH,
                                    "employee_id": {"$in": [EMP_ACTIVE, EMP_LEAVER, EMP_CHILD]}},
                                   {"_id": 0}))
    assert len(recs) == 3
    by_id = {r["employee_id"]: r for r in recs}

    # Child record carries child's entity_id, not parent
    assert by_id[EMP_CHILD]["entity_id"] == CHILD_ID, by_id[EMP_CHILD]

    # Leaver prorated to ~18 payable days
    leaver = by_id[EMP_LEAVER]
    payable = float(leaver.get("payable_days") or leaver.get("present_days") or 0)
    assert 15 <= payable <= 19, f"leaver payable_days not ~18: {leaver}"


def test_coverage_endpoint(hdrs):
    r = requests.get(f"{BASE_URL}/api/payroll/coverage",
                     params={"entity_id": PARENT_ID, "month": TEST_MONTH,
                             "include_descendants": "true", "q": "ZTBepari"},
                     headers=hdrs, timeout=60)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "summary" in data and "employees" in data and "name_search" in data
    assert len(data["employees"]) >= 3
    row = data["employees"][0]
    for k in ("name", "entity_name", "is_active", "served_days", "gross", "reason"):
        assert k in row, f"missing {k} in {row}"
    # name search located the leaver
    hits = data["name_search"]
    assert any("ZTBepari" in (h.get("name") or "") for h in hits), hits
    for h in hits:
        if "ZTBepari" in (h.get("name") or ""):
            assert "in_selected_scope" in h
            assert "entity_name" in h


def test_bulk_delete_locked_sheet_returns_409(hdrs):
    r = requests.post(f"{BASE_URL}/api/payroll/sheet-lock",
                      json={"entity_id": PARENT_ID, "month": TEST_MONTH, "action": "lock"},
                      headers=hdrs, timeout=30)
    assert r.status_code in (200, 201), f"lock failed: {r.status_code} {r.text}"

    r2 = requests.delete(f"{BASE_URL}/api/payroll/bulk/clear",
                        params={"entity_id": PARENT_ID, "month": TEST_MONTH,
                                "include_descendants": "true"},
                        headers=hdrs, timeout=30)
    assert r2.status_code == 409, f"expected 409 when locked, got {r2.status_code}: {r2.text}"


def test_bulk_delete_unlocked_sheet_deletes(hdrs, mongo):
    r = requests.post(f"{BASE_URL}/api/payroll/sheet-lock",
                     json={"entity_id": PARENT_ID, "month": TEST_MONTH, "action": "unlock"},
                     headers=hdrs, timeout=30)
    assert r.status_code in (200, 201, 204), f"unlock failed: {r.status_code} {r.text}"

    r2 = requests.delete(f"{BASE_URL}/api/payroll/bulk/clear",
                         params={"entity_id": PARENT_ID, "month": TEST_MONTH,
                                 "include_descendants": "true"},
                         headers=hdrs, timeout=30)
    assert r2.status_code == 200, r2.text
    remaining = mongo.payroll.count_documents(
        {"month": TEST_MONTH, "employee_id": {"$in": [EMP_ACTIVE, EMP_LEAVER, EMP_CHILD]}})
    assert remaining == 0, f"records still present after bulk clear: {remaining}"
