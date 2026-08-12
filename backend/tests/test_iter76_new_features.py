"""Iter 76 tests: (1) Leave Records Report, (2) Salary Revision full cycle."""
import os
import pytest
import requests
from dotenv import dotenv_values
from pymongo import MongoClient

frontend_env = dotenv_values("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")).rstrip("/")
backend_env = dotenv_values("/app/backend/.env")
MONGO_URL = backend_env.get("MONGO_URL")
DB_NAME = backend_env.get("DB_NAME")

ADMIN = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
EMP = {"email": "test_emp_bd_8d06f5@example.com", "password": "emp123"}
EMP_CONS = "EMP8F72FB17"   # consolidated staff, current=15000
EMP_BD = "EMP2F99DE90"     # breakdown staff, current basic=30000 agp=0


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def emp_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json=EMP)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def mdb():
    client = MongoClient(MONGO_URL)
    yield client[DB_NAME]
    client.close()


# ---------------------- 1. Leave Records Report ----------------------
class TestLeaveRecordsReport:
    def test_default_approved(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/leaves/records-report", headers=_h(admin_token))
        assert r.status_code == 200, r.text
        data = r.json()
        assert "rows" in data and "departments" in data and "categories" in data
        assert isinstance(data["rows"], list)
        for row in data["rows"][:5]:
            assert row.get("status") == "approved"
            assert "employee_name" in row
            assert "department" in row
            assert "category" in row
            assert "leave_type" in row

    def test_all_statuses_more_rows(self, admin_token):
        r_app = requests.get(f"{BASE_URL}/api/leaves/records-report?status=approved", headers=_h(admin_token))
        r_all = requests.get(f"{BASE_URL}/api/leaves/records-report?status=all", headers=_h(admin_token))
        assert r_app.status_code == 200 and r_all.status_code == 200
        assert len(r_all.json()["rows"]) >= len(r_app.json()["rows"])

    def test_month_filter(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/leaves/records-report?status=all&month=2026-07",
                         headers=_h(admin_token))
        assert r.status_code == 200
        for row in r.json()["rows"]:
            # Overlap with 2026-07
            assert row["start_date"] <= "2026-07-31"
            assert row["end_date"] >= "2026-07-01"

    def test_employee_forbidden(self, emp_token):
        r = requests.get(f"{BASE_URL}/api/leaves/records-report", headers=_h(emp_token))
        assert r.status_code == 403


# ---------------------- 2. Salary Revision staff ----------------------
class TestSalaryRevisionStaff:
    def test_staff_breakdown(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/salary-revisions/staff?salary_type=breakdown",
                         headers=_h(admin_token))
        assert r.status_code == 200, r.text
        rows = r.json()
        assert isinstance(rows, list) and len(rows) > 0
        sample = rows[0]
        for key in ("employee_id", "employee_name", "basic_salary", "agp",
                    "has_active_revision", "department"):
            assert key in sample, f"missing {key} in breakdown row"

    def test_staff_consolidated(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/salary-revisions/staff?salary_type=consolidated",
                         headers=_h(admin_token))
        assert r.status_code == 200
        rows = r.json()
        target = next((x for x in rows if x["employee_id"] == EMP_CONS), None)
        assert target
        assert float(target["consolidated_salary"]) == 15000.0
        assert "has_active_revision" in target

    def test_staff_employee_forbidden(self, emp_token):
        r = requests.get(f"{BASE_URL}/api/salary-revisions/staff?salary_type=consolidated",
                         headers=_h(emp_token))
        assert r.status_code == 403


# ---------------------- 3. Full cycle: bulk → verify → finalize ----------------------
class TestSalaryRevisionCycle:
    revision_id = None

    def test_finalize_before_verify_fails(self, admin_token):
        # First create the revision
        body = {"effective_month": "2026-09",
                "revisions": [{"employee_id": EMP_CONS, "revised_consolidated": 17000}]}
        r = requests.post(f"{BASE_URL}/api/salary-revisions/bulk",
                          headers=_h(admin_token), json=body)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["created"] == 1, data
        rev = data["revisions"][0]
        assert rev["status"] == "pending_verification"
        assert float(rev["old_consolidated"]) == 15000.0
        assert float(rev["new_consolidated"]) == 17000.0
        TestSalaryRevisionCycle.revision_id = rev["revision_id"]

        # Try to finalize without verify → should fail
        r2 = requests.post(f"{BASE_URL}/api/salary-revisions/finalize",
                           headers=_h(admin_token),
                           json={"revision_ids": [rev["revision_id"]]})
        assert r2.status_code == 400
        assert "verif" in r2.text.lower()

    def test_duplicate_skipped(self, admin_token):
        body = {"effective_month": "2026-10",
                "revisions": [{"employee_id": EMP_CONS, "revised_consolidated": 18000}]}
        r = requests.post(f"{BASE_URL}/api/salary-revisions/bulk",
                          headers=_h(admin_token), json=body)
        assert r.status_code == 200
        data = r.json()
        assert data["created"] == 0
        assert data["skipped"] and "pending" in data["skipped"][0]["reason"].lower()

    def test_verify_then_finalize_future_month(self, admin_token, mdb):
        rid = TestSalaryRevisionCycle.revision_id
        assert rid, "revision missing from prior test"
        # Verify
        r = requests.post(f"{BASE_URL}/api/salary-revisions/verify",
                          headers=_h(admin_token), json={"revision_ids": [rid]})
        assert r.status_code == 200, r.text
        assert r.json().get("verified") == 1

        # Finalize (future 2026-09 vs current 2026-08)
        r = requests.post(f"{BASE_URL}/api/salary-revisions/finalize",
                          headers=_h(admin_token), json={"revision_ids": [rid]})
        assert r.status_code == 200, r.text
        payload = r.json()
        assert payload.get("finalized") == 1
        assert payload.get("applied_now") == 0
        assert "apply automatically" in payload.get("message", "").lower()

        # Employee still 15000
        emp = mdb.employees.find_one({"employee_id": EMP_CONS}, {"_id": 0, "consolidated_salary": 1})
        assert float(emp["consolidated_salary"]) == 15000.0

    def test_delete_finalized_locked(self, admin_token):
        rid = TestSalaryRevisionCycle.revision_id
        r = requests.delete(f"{BASE_URL}/api/salary-revisions/{rid}", headers=_h(admin_token))
        assert r.status_code == 400
        assert "lock" in r.text.lower()

    def test_cleanup(self, mdb):
        # Remove test revision doc(s) directly and confirm master salary unchanged
        mdb.salary_revisions.delete_many({"employee_id": EMP_CONS,
                                          "effective_month": {"$in": ["2026-09", "2026-10"]}})
        emp = mdb.employees.find_one({"employee_id": EMP_CONS}, {"_id": 0, "consolidated_salary": 1})
        assert float(emp["consolidated_salary"]) == 15000.0
        # Ensure no active revisions leaked
        remaining = list(mdb.salary_revisions.find(
            {"employee_id": EMP_CONS,
             "status": {"$in": ["pending_verification", "verified", "finalized"]}}))
        assert not remaining, f"Leftover revisions: {remaining}"
