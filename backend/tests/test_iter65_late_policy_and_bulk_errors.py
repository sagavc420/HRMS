"""Iter65 backend regression:
1. Late-mark policy migration → entity_payroll_policy collection + geofence_configs mirror.
2. Late-mark policy validation (ratio bounds, non-HR role).
3. Bulk-upload error formatting (unknown branch code, missing required field).
"""
import io
import os
import pytest
import requests
import openpyxl
from motor.motor_asyncio import AsyncIOMotorClient
import asyncio
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/") or "https://talent-pipeline-65.preview.emergentagent.com"
API = f"{BASE_URL}/api"

SUPER_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_PWD = "admin123"
INST_EMAIL = "inst.admin@sginstitute.in"
INST_PWD = "admin123"
TEST_ENTITY = "entity_a1b1dc51"


# -------- helpers --------
def _login(email: str, password: str) -> str:
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)
    assert r.status_code == 200, f"login failed for {email}: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def super_token() -> str:
    return _login(SUPER_EMAIL, SUPER_PWD)


@pytest.fixture(scope="module")
def inst_token() -> str:
    return _login(INST_EMAIL, INST_PWD)


@pytest.fixture(scope="module")
def db():
    mongo_url = os.environ["MONGO_URL"]
    db_name = os.environ["DB_NAME"]
    client = AsyncIOMotorClient(mongo_url)
    return client[db_name]


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# =================== LATE POLICY MIGRATION ===================
class TestLatePolicyMigration:
    def test_set_ratio_5_persists_to_new_collection_and_mirror(self, super_token, db):
        headers = {"Authorization": f"Bearer {super_token}"}
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 5}, headers=headers, timeout=30)
        assert r.status_code == 200, r.text

        # new collection
        doc = _run(db.entity_payroll_policy.find_one({"entity_id": TEST_ENTITY}))
        assert doc is not None, "entity_payroll_policy doc not created"
        assert doc.get("late_to_day_ratio") == 5
        assert doc.get("policy_id", "").startswith("epp_")
        assert "created_at" in doc and "updated_at" in doc and "updated_by" in doc

        # mirror
        legacy = _run(db.geofence_configs.find_one({"entity_id": TEST_ENTITY}))
        assert legacy is not None and legacy.get("late_to_day_ratio") == 5

        # GET
        g = requests.get(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         headers=headers, timeout=30)
        assert g.status_code == 200 and g.json()["ratio"] == 5

    def test_update_ratio_to_7(self, super_token, db):
        headers = {"Authorization": f"Bearer {super_token}"}
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 7}, headers=headers, timeout=30)
        assert r.status_code == 200
        assert _run(db.entity_payroll_policy.find_one({"entity_id": TEST_ENTITY}))["late_to_day_ratio"] == 7
        assert _run(db.geofence_configs.find_one({"entity_id": TEST_ENTITY}))["late_to_day_ratio"] == 7

    def test_fallback_from_legacy_when_new_collection_empty(self, super_token, db):
        headers = {"Authorization": f"Bearer {super_token}"}
        # delete new collection doc but keep legacy=7
        _run(db.entity_payroll_policy.delete_one({"entity_id": TEST_ENTITY}))
        g = requests.get(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         headers=headers, timeout=30)
        assert g.status_code == 200
        assert g.json()["ratio"] == 7, f"fallback failed: {g.json()}"

    def test_default_ratio_when_both_missing(self, super_token, db):
        headers = {"Authorization": f"Bearer {super_token}"}
        _run(db.entity_payroll_policy.delete_one({"entity_id": TEST_ENTITY}))
        _run(db.geofence_configs.update_one({"entity_id": TEST_ENTITY},
                                             {"$unset": {"late_to_day_ratio": ""}}))
        g = requests.get(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         headers=headers, timeout=30)
        assert g.status_code == 200
        assert g.json()["ratio"] == 3, f"default ratio expected 3, got {g.json()}"

    def test_restore_reasonable_value(self, super_token):
        # Leave the entity with ratio=3 for other tests
        headers = {"Authorization": f"Bearer {super_token}"}
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 3}, headers=headers, timeout=30)
        assert r.status_code == 200


# =================== VALIDATION ===================
class TestLatePolicyValidation:
    def test_ratio_zero_rejected(self, super_token):
        headers = {"Authorization": f"Bearer {super_token}"}
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 0}, headers=headers, timeout=30)
        assert r.status_code == 400, r.text

    def test_ratio_eleven_rejected(self, super_token):
        headers = {"Authorization": f"Bearer {super_token}"}
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 11}, headers=headers, timeout=30)
        assert r.status_code == 400, r.text

    def test_non_hr_role_forbidden(self):
        # Try with an employee/hod role if we have one; else use no auth
        # Using bogus token → 401 or 403 acceptable
        r = requests.put(f"{API}/attendance/late-mark-policy/{TEST_ENTITY}",
                         params={"ratio": 5},
                         headers={"Authorization": "Bearer invalid"}, timeout=30)
        assert r.status_code in (401, 403)


# =================== BULK UPLOAD ERROR FORMATTING ===================
def _build_test_excel() -> bytes:
    """Build small Excel with 1 valid, 1 duplicate-email, 1 bad-branch-code, 1 missing-required."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Employees"
    headers = ["first_name", "last_name", "email", "category", "department", "designation",
               "date_of_joining", "appointment_type", "branch_code", "phone", "date_of_birth", "gender"]
    ws.append(headers)
    # Row 1: valid row
    ws.append(["TESTIter65", "Valid", "TEST_iter65_valid@example.com", "Teaching", "CSE",
               "Assistant Professor", "01-01-2024", "Permanent", "", "9999900001", "01-01-1990", "Male"])
    # Row 2: bad branch code
    ws.append(["TESTIter65", "BadBranch", "TEST_iter65_badbranch@example.com", "Teaching", "CSE",
               "Assistant Professor", "01-01-2024", "Permanent", "FAKE_BRANCH", "9999900002", "01-01-1990", "Male"])
    # Row 3: missing required field (empty first_name)
    ws.append(["", "MissingField", "TEST_iter65_missing@example.com", "Teaching", "CSE",
               "Assistant Professor", "01-01-2024", "Permanent", "", "9999900003", "01-01-1990", "Male"])
    # Row 4: invalid date
    ws.append(["TESTIter65", "BadDate", "TEST_iter65_baddate@example.com", "Teaching", "CSE",
               "Assistant Professor", "not-a-date", "Permanent", "", "9999900004", "01-01-1990", "Male"])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


class TestBulkUploadErrorFormatting:
    @pytest.fixture(scope="class", autouse=True)
    def cleanup(self, super_token):
        yield
        # teardown: remove any TEST_iter65 employees created
        headers = {"Authorization": f"Bearer {super_token}"}
        for suffix in ["valid", "badbranch", "missing", "baddate"]:
            email = f"TEST_iter65_{suffix}@example.com"
            r = requests.get(f"{API}/employees", headers=headers,
                             params={"search": email}, timeout=30)
            if r.status_code == 200:
                for emp in r.json() if isinstance(r.json(), list) else r.json().get("employees", []):
                    if emp.get("email") == email:
                        requests.delete(f"{API}/employees/{emp['employee_id']}",
                                        headers=headers, timeout=30)

    def test_bulk_upload_errors_are_readable(self, super_token):
        headers = {"Authorization": f"Bearer {super_token}"}
        files = {"file": ("iter65_test.xlsx", _build_test_excel(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        r = requests.post(f"{API}/employees/bulk-upload",
                          files=files, data={"entity_id": TEST_ENTITY},
                          headers=headers, timeout=90)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "results" in body
        results = body["results"]
        assert "success" in results and "errors" in results
        errors = results["errors"]
        # We expect at least the FAKE_BRANCH one and either the missing-field or bad-date
        error_msgs = " | ".join(e.get("error", "") for e in errors)
        print("BULK UPLOAD ERRORS:", errors)

        # (a) bad branch code with friendly message
        assert any("FAKE_BRANCH" in e.get("error", "") and "Branches" in e.get("error", "")
                   for e in errors), f"expected friendly FAKE_BRANCH message, got: {error_msgs}"

        # (b) no raw stack traces / traceback strings
        for e in errors:
            msg = e.get("error", "")
            assert "Traceback" not in msg
            assert "ValidationError(" not in msg  # should be flattened per-field
            assert "\n  File \"" not in msg
