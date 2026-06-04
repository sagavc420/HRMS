"""Iteration 39 — Extra coverage: include_descendants on attendance/leaves/payroll, regression, role checks."""
import os
import uuid
import pytest
import requests


def _load_env():
    if os.environ.get("REACT_APP_BACKEND_URL"):
        return
    p = "/app/frontend/.env"
    if os.path.exists(p):
        with open(p) as f:
            for line in f:
                line = line.strip()
                if line.startswith("REACT_APP_BACKEND_URL="):
                    os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
                    return


_load_env()
BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
SUPER_ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_ADMIN_PASS = "admin123"


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": SUPER_ADMIN_EMAIL, "password": SUPER_ADMIN_PASS}, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def tree(super_token):
    """Create temporary root + child entities."""
    suffix = uuid.uuid4().hex[:6]
    root_payload = {"name": f"ExtraRoot_{suffix}", "type": "Trust / Holding",
                    "code": f"ER{suffix.upper()}", "city": "Mumbai", "state": "MH"}
    r = requests.post(f"{BASE_URL}/api/entities", json=root_payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    root = r.json()
    child_payload = {"name": f"ExtraChild_{suffix}", "type": "Branch",
                     "code": f"EC{suffix.upper()}", "city": "Pune", "state": "MH",
                     "parent_entity_id": root["entity_id"]}
    r2 = requests.post(f"{BASE_URL}/api/entities", json=child_payload, headers=_h(super_token), timeout=10)
    assert r2.status_code == 200, r2.text
    child = r2.json()
    yield root, child
    requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE_URL}/api/entities/{root['entity_id']}", headers=_h(super_token), timeout=10)


# --- include_descendants rollups on attendance / leaves / payroll ---
class TestIncludeDescendantsRollup:
    def test_attendance_rollup(self, super_token, tree):
        root, child = tree
        r = requests.get(f"{BASE_URL}/api/attendance",
                         params={"entity_id": root["entity_id"], "include_descendants": "true"},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        body = r.json()
        # Accept either list or dict envelope
        items = body if isinstance(body, list) else body.get("records", body.get("data", []))
        allowed = {root["entity_id"], child["entity_id"]}
        for rec in items:
            if rec.get("entity_id"):
                assert rec["entity_id"] in allowed

    def test_leaves_rollup(self, super_token, tree):
        root, child = tree
        r = requests.get(f"{BASE_URL}/api/leaves",
                         params={"entity_id": root["entity_id"], "include_descendants": "true"},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        items = r.json() if isinstance(r.json(), list) else r.json().get("requests", [])
        allowed = {root["entity_id"], child["entity_id"]}
        for rec in items:
            if rec.get("entity_id"):
                assert rec["entity_id"] in allowed

    def test_payroll_rollup(self, super_token, tree):
        root, child = tree
        r = requests.get(f"{BASE_URL}/api/payroll",
                         params={"entity_id": root["entity_id"], "include_descendants": "true"},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        items = r.json() if isinstance(r.json(), list) else r.json().get("records", [])
        allowed = {root["entity_id"], child["entity_id"]}
        for rec in items:
            if rec.get("entity_id"):
                assert rec["entity_id"] in allowed


# --- Tree node structure check ---
class TestTreeStructure:
    def test_tree_node_has_children(self, super_token):
        r = requests.get(f"{BASE_URL}/api/branches/tree", headers=_h(super_token), timeout=10)
        assert r.status_code == 200
        roots = r.json()["roots"]
        assert len(roots) >= 1
        for node in roots:
            assert "children" in node
            assert isinstance(node["children"], list)
            assert "entity_id" in node
            assert "name" in node

    def test_dashboard_no_entity_returns_all(self, super_token):
        r = requests.get(f"{BASE_URL}/api/branches/consolidated-dashboard",
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert data["scope_count"] >= 1
        assert "total_employees" in data["kpis"]
        assert "present_today" in data["kpis"]
        assert "pending_leaves" in data["kpis"]
        assert "monthly_payroll" in data["kpis"]


# --- Regression: existing endpoints still work ---
class TestRegression:
    def test_employees_no_entity_id(self, super_token):
        r = requests.get(f"{BASE_URL}/api/employees", headers=_h(super_token), timeout=15)
        assert r.status_code == 200

    def test_attendance_my_status(self, super_token):
        r = requests.get(f"{BASE_URL}/api/attendance/my-status", headers=_h(super_token), timeout=15)
        assert r.status_code == 200

    def test_leaves(self, super_token):
        r = requests.get(f"{BASE_URL}/api/leaves", headers=_h(super_token), timeout=15)
        assert r.status_code == 200

    def test_payroll(self, super_token):
        r = requests.get(f"{BASE_URL}/api/payroll", headers=_h(super_token), timeout=15)
        assert r.status_code == 200

    def test_recruitment_jobs(self, super_token):
        r = requests.get(f"{BASE_URL}/api/recruitment/jobs", headers=_h(super_token), timeout=15)
        assert r.status_code == 200

    def test_data_integrity_employees(self, super_token):
        r = requests.get(f"{BASE_URL}/api/data-integrity/employees", headers=_h(super_token), timeout=15)
        assert r.status_code == 200


# --- Auth / role checks ---
class TestAuthRoles:
    def test_unauthenticated_tree_blocked(self):
        r = requests.get(f"{BASE_URL}/api/branches/tree", timeout=10)
        assert r.status_code in (401, 403)

    def test_unauthenticated_dashboard_blocked(self):
        r = requests.get(f"{BASE_URL}/api/branches/consolidated-dashboard", timeout=10)
        assert r.status_code in (401, 403)
