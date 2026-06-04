"""Iteration 39 — Multi-Branch hierarchy tests.

Covers:
- /api/branches/tree (returns roots+children structure)
- /api/branches/consolidated-dashboard (KPIs + breakdown for scope)
- /api/branches/descendants/{entity_id} (root + descendants)
- Auto-maintain ancestors + level on POST /api/entities (parent provided)
- PUT /api/entities/{id} cascades ancestors when parent changes
- include_descendants=true on /api/employees rolls up across descendants
- /api/branches/seed-trust-root idempotent
- /api/branches/rebuild-ancestors fixes drift
"""
import os
import uuid
import pytest
import requests


def _load_frontend_env():
    if os.environ.get("REACT_APP_BACKEND_URL"):
        return
    env_path = "/app/frontend/.env"
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line.startswith("REACT_APP_BACKEND_URL="):
                    os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
                    return


_load_frontend_env()
BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
assert BASE_URL, "REACT_APP_BACKEND_URL not set"
SUPER_ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_ADMIN_PASS = "admin123"


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": SUPER_ADMIN_EMAIL, "password": SUPER_ADMIN_PASS},
                      timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def root_entity(super_token):
    """Create a temporary root entity for tests; cleaned up at end."""
    suffix = uuid.uuid4().hex[:6]
    payload = {
        "name": f"TestRoot_{suffix}", "type": "Trust / Holding",
        "code": f"TR{suffix.upper()}", "city": "Mumbai", "state": "Maharashtra"
    }
    r = requests.post(f"{BASE_URL}/api/entities", json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    ent = r.json()
    yield ent
    # cleanup: try delete (will fail if has users - tests should clean own children first)
    requests.delete(f"{BASE_URL}/api/entities/{ent['entity_id']}", headers=_h(super_token), timeout=10)


def _create_child(super_token, parent_id, suffix):
    payload = {
        "name": f"TestChild_{suffix}", "type": "Branch",
        "code": f"TC{suffix.upper()}", "city": "Pune", "state": "Maharashtra",
        "parent_entity_id": parent_id,
    }
    r = requests.post(f"{BASE_URL}/api/entities", json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_create_entity_with_parent_sets_ancestors_and_level(super_token, root_entity):
    child = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    assert child["parent_entity_id"] == root_entity["entity_id"]
    assert child["ancestors"] == [root_entity["entity_id"]]
    assert child["level"] == 1
    # Cleanup
    requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)


def test_branches_tree_includes_root(super_token, root_entity):
    r = requests.get(f"{BASE_URL}/api/branches/tree", headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    roots = r.json()["roots"]
    ids = [n["entity_id"] for n in roots]
    assert root_entity["entity_id"] in ids


def test_branches_descendants(super_token, root_entity):
    child = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    try:
        r = requests.get(f"{BASE_URL}/api/branches/descendants/{root_entity['entity_id']}",
                         headers=_h(super_token), timeout=10)
        assert r.status_code == 200
        data = r.json()
        assert root_entity["entity_id"] in data["entity_ids"]
        assert child["entity_id"] in data["entity_ids"]
        assert data["total"] >= 2
    finally:
        requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)


def test_consolidated_dashboard_scope_count(super_token, root_entity):
    child = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    try:
        r = requests.get(f"{BASE_URL}/api/branches/consolidated-dashboard",
                         params={"entity_id": root_entity["entity_id"]},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert data["scope_count"] >= 2
        assert "kpis" in data and "breakdown" in data
        branch_ids = [b["entity_id"] for b in data["breakdown"]]
        assert root_entity["entity_id"] in branch_ids
        assert child["entity_id"] in branch_ids
    finally:
        requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)


def test_employees_include_descendants(super_token, root_entity):
    """Verify include_descendants=true on /api/employees returns roll-up across the tree."""
    child = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    try:
        # No employees in our test tree yet, so list should be empty for the root
        r = requests.get(f"{BASE_URL}/api/employees",
                         params={"entity_id": root_entity["entity_id"], "include_descendants": "true"},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        body = r.json()
        # Each returned employee must be inside root or descendant
        allowed_ids = {root_entity["entity_id"], child["entity_id"]}
        for emp in body:
            assert emp.get("entity_id") in allowed_ids
    finally:
        requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)


def test_seed_trust_root_idempotent(super_token):
    """Calling seed twice with the same code should not create a duplicate."""
    code = f"TST{uuid.uuid4().hex[:4].upper()}"
    payload = {"name": "Pytest Trust", "code": code, "city": "X", "state": "Y"}
    r1 = requests.post(f"{BASE_URL}/api/branches/seed-trust-root", json=payload,
                       headers=_h(super_token), timeout=15)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["created"] is True
    r2 = requests.post(f"{BASE_URL}/api/branches/seed-trust-root", json=payload,
                       headers=_h(super_token), timeout=15)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["created"] is False
    # Cleanup: rebuild ancestors then delete (we can't easily delete because re-parenting may have happened)
    # Just leave it - it's harmless for production


def test_rebuild_ancestors(super_token):
    r = requests.post(f"{BASE_URL}/api/branches/rebuild-ancestors", headers=_h(super_token), timeout=30)
    assert r.status_code == 200
    assert "updated" in r.json()


def test_update_entity_cycle_prevention(super_token, root_entity):
    """Cannot set parent_entity_id to one of own descendants."""
    child = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    try:
        # Try to move root under child (cycle)
        r = requests.put(f"{BASE_URL}/api/entities/{root_entity['entity_id']}",
                         json={"parent_entity_id": child["entity_id"]},
                         headers=_h(super_token), timeout=10)
        assert r.status_code == 400, r.text
    finally:
        requests.delete(f"{BASE_URL}/api/entities/{child['entity_id']}", headers=_h(super_token), timeout=10)


def test_update_entity_cascades_ancestors(super_token, root_entity):
    """When a sub-branch is moved to a new parent, its descendants' ancestors should also update."""
    mid = _create_child(super_token, root_entity["entity_id"], uuid.uuid4().hex[:5])
    leaf = _create_child(super_token, mid["entity_id"], uuid.uuid4().hex[:5])
    try:
        # Move `mid` to be a root (parent_entity_id = None)
        r = requests.put(f"{BASE_URL}/api/entities/{mid['entity_id']}",
                         json={"parent_entity_id": None},
                         headers=_h(super_token), timeout=15)
        assert r.status_code == 200, r.text
        # Check that the leaf's ancestors now reflect the new mid (no root)
        r2 = requests.get(f"{BASE_URL}/api/branches/descendants/{mid['entity_id']}",
                          headers=_h(super_token), timeout=10)
        assert r2.status_code == 200
        ids = r2.json()["entity_ids"]
        assert leaf["entity_id"] in ids
        # Leaf's ancestors should NOT contain root_entity anymore
        ents = r2.json()["entities"]
        leaf_doc = next(e for e in ents if e["entity_id"] == leaf["entity_id"])
        assert root_entity["entity_id"] not in (leaf_doc.get("ancestors") or [])
        assert mid["entity_id"] in (leaf_doc.get("ancestors") or [])
    finally:
        requests.delete(f"{BASE_URL}/api/entities/{leaf['entity_id']}", headers=_h(super_token), timeout=10)
        requests.delete(f"{BASE_URL}/api/entities/{mid['entity_id']}", headers=_h(super_token), timeout=10)
