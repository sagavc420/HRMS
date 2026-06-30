"""Iter63 - Bulk credentials Excel + Leave Type CRUD tests."""
import os
import io
import pytest
import requests
from openpyxl import load_workbook

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
ADMIN = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
INST_ADMIN = {"email": "inst.admin@sginstitute.in", "password": "admin123"}
ENTITY_A = "entity_a1b1dc51"


def _login(creds):
    r = requests.post(f"{BASE_URL}/api/auth/login", json=creds, timeout=20)
    assert r.status_code == 200, f"login failed {creds['email']}: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_token():
    return _login(ADMIN)


@pytest.fixture(scope="module")
def inst_token():
    return _login(INST_ADMIN)


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


# ---------------- LEAVE TYPES ----------------

class TestLeaveTypes:
    created_ids = []

    def test_list_returns_builtins(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/leaves/types", headers=_h(admin_token), timeout=20)
        assert r.status_code == 200
        data = r.json()
        builtins = [t for t in data if t.get("scope") == "builtin"]
        assert len(builtins) >= 11, f"expected >=11 builtins, got {len(builtins)}"
        names = {t["name"] for t in builtins}
        assert "Casual Leave" in names and "Earned Leave" in names

    def test_create_global_as_admin(self, admin_token):
        r = requests.post(
            f"{BASE_URL}/api/leaves/types",
            params={"name": "TEST_Sabbatical", "scope": "global", "default_quota": 30},
            headers=_h(admin_token), timeout=20,
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["scope"] == "global"
        assert data["default_quota"] == 30
        TestLeaveTypes.created_ids.append(data["id"])

    def test_create_entity_as_admin(self, admin_token):
        r = requests.post(
            f"{BASE_URL}/api/leaves/types",
            params={"name": "TEST_Religious", "scope": "entity",
                    "entity_id": ENTITY_A, "default_quota": 2},
            headers=_h(admin_token), timeout=20,
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["scope"] == "entity"
        assert data["entity_id"] == ENTITY_A
        TestLeaveTypes.created_ids.append(data["id"])

    def test_duplicate_builtin_name_409(self, admin_token):
        r = requests.post(
            f"{BASE_URL}/api/leaves/types",
            params={"name": "Casual Leave", "scope": "global"},
            headers=_h(admin_token), timeout=20,
        )
        assert r.status_code == 409, r.text

    def test_duplicate_same_scope_409(self, admin_token):
        # TEST_Sabbatical already exists global
        r = requests.post(
            f"{BASE_URL}/api/leaves/types",
            params={"name": "TEST_Sabbatical", "scope": "global"},
            headers=_h(admin_token), timeout=20,
        )
        assert r.status_code == 409, r.text

    def test_update_leave_type(self, admin_token):
        assert TestLeaveTypes.created_ids
        lt_id = TestLeaveTypes.created_ids[0]
        r = requests.put(
            f"{BASE_URL}/api/leaves/types/{lt_id}",
            params={"default_quota": 35, "name": "TEST_Sabbatical_Updated"},
            headers=_h(admin_token), timeout=20,
        )
        assert r.status_code == 200, r.text
        assert r.json()["default_quota"] == 35
        assert r.json()["name"] == "TEST_Sabbatical_Updated"

    def test_inst_admin_cannot_create_global(self, inst_token):
        r = requests.post(
            f"{BASE_URL}/api/leaves/types",
            params={"name": "TEST_ShouldFail", "scope": "global"},
            headers=_h(inst_token), timeout=20,
        )
        assert r.status_code == 403, r.text

    def test_scoping_inst_admin_sees_entity_a(self, inst_token):
        r = requests.get(f"{BASE_URL}/api/leaves/types",
                         headers=_h(inst_token), timeout=20)
        assert r.status_code == 200
        names = {t["name"] for t in r.json()}
        # Should see global TEST_Sabbatical (now renamed) + entity TEST_Religious
        assert "TEST_Religious" in names
        assert "TEST_Sabbatical_Updated" in names

    def test_soft_delete(self, admin_token):
        # Delete the global one (soft)
        lt_id = TestLeaveTypes.created_ids[0]
        r = requests.delete(f"{BASE_URL}/api/leaves/types/{lt_id}",
                            headers=_h(admin_token), timeout=20)
        assert r.status_code == 200
        # Verify is_active false
        r2 = requests.get(f"{BASE_URL}/api/leaves/types",
                          params={"include_inactive": True},
                          headers=_h(admin_token), timeout=20)
        item = next((t for t in r2.json() if t.get("id") == lt_id), None)
        assert item is not None
        assert item["is_active"] is False

    def test_hard_delete_cleanup(self, admin_token):
        # Hard-delete both created types
        for lt_id in TestLeaveTypes.created_ids:
            r = requests.delete(
                f"{BASE_URL}/api/leaves/types/{lt_id}",
                params={"hard": True},
                headers=_h(admin_token), timeout=20,
            )
            # 200 (deleted) or 409 (used by leaves) both acceptable for cleanup
            assert r.status_code in (200, 409), r.text


# ---------------- BULK CREDENTIALS ----------------

class TestBulkCredentials:
    def test_non_hr_forbidden(self):
        # Try to find an employee account; fall back to skip
        # We'll use inst.admin (which IS branch_admin/hr-eq) — endpoint allows that.
        # So instead test by hitting the endpoint without auth.
        r = requests.post(
            f"{BASE_URL}/api/employees/bulk-generate-credentials",
            params={"only_missing": True}, timeout=20,
        )
        assert r.status_code in (401, 403), r.text

    def test_bulk_generate_only_missing(self, inst_token):
        # Scope = entity_a1b1dc51 (caller's entity). only_missing=True is SAFE.
        r = requests.post(
            f"{BASE_URL}/api/employees/bulk-generate-credentials",
            params={"only_missing": True, "entity_id": ENTITY_A},
            headers=_h(inst_token), timeout=60,
        )
        if r.status_code == 404:
            # Already no missing employees - acceptable
            pytest.skip("No employees without user accounts in scope (expected after prior runs)")
        assert r.status_code == 200, r.text
        ct = r.headers.get("content-type", "")
        assert "spreadsheetml.sheet" in ct, f"Wrong content-type: {ct}"
        # Headers
        created = int(r.headers.get("X-Created", "0"))
        reset = int(r.headers.get("X-Reset", "0"))
        skipped = int(r.headers.get("X-Skipped-No-Email", "0"))
        errors = int(r.headers.get("X-Errors", "0"))
        assert (created + reset + skipped + errors) >= 1
        # Validate xlsx structure
        wb = load_workbook(io.BytesIO(r.content))
        assert "Credentials" in wb.sheetnames
        assert "Summary" in wb.sheetnames
        headers_row = [c.value for c in wb["Credentials"][1]]
        for expected in ["Employee ID", "Name", "Department",
                         "Designation", "Email (Username)", "Password", "Action"]:
            assert expected in headers_row, f"Missing column {expected}; got {headers_row}"

    def test_only_missing_repeat_returns_404(self, inst_token):
        # Immediately re-call only_missing — should now have nothing left
        r = requests.post(
            f"{BASE_URL}/api/employees/bulk-generate-credentials",
            params={"only_missing": True, "entity_id": ENTITY_A},
            headers=_h(inst_token), timeout=60,
        )
        assert r.status_code == 404, f"expected 404 after first run; got {r.status_code}: {r.text[:200]}"
