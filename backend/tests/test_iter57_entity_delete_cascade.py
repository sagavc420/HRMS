"""
Iter57 regression — entity delete with cascade.

Tests both safe-delete (no force) and force=true cascade.
"""
import os, re
import pytest
import requests

API_BASE = os.environ.get("API_BASE") or os.environ.get("REACT_APP_BACKEND_URL")
if not API_BASE:
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                m = re.match(r"REACT_APP_BACKEND_URL=(.*)", line.strip())
                if m: API_BASE = m.group(1).strip().strip('"').strip("'"); break
    except FileNotFoundError: pass

pytestmark = pytest.mark.skipif(not API_BASE, reason="No API base configured")


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{API_BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def _hdr(t):
    return {"Authorization": f"Bearer {t}", "Content-Type": "application/json"}


def _create(token, name, code, parent=None):
    r = requests.post(f"{API_BASE}/api/entities", headers=_hdr(token),
                      json={"name": name, "type": "Branch", "code": code, "city": "Test",
                            "parent_entity_id": parent})
    r.raise_for_status()
    return r.json()["entity_id"]


def test_safe_delete_leaf_entity(admin_token):
    """Deleting a leaf entity (no children, no users, no employees) succeeds without force."""
    eid = _create(admin_token, "ITER57-LEAF", "ITR57L01")
    r = requests.delete(f"{API_BASE}/api/entities/{eid}", headers=_hdr(admin_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["force"] is False


def test_delete_with_children_requires_force(admin_token):
    """Deleting a parent with a child must return 400 WITHOUT force."""
    parent = _create(admin_token, "ITER57-PARENT-A", "ITR57PA1")
    child = _create(admin_token, "ITER57-CHILD-A", "ITR57CA1", parent=parent)
    try:
        r = requests.delete(f"{API_BASE}/api/entities/{parent}", headers=_hdr(admin_token))
        assert r.status_code == 400
        assert "child" in r.json()["detail"].lower()
    finally:
        # Cleanup with force
        requests.delete(f"{API_BASE}/api/entities/{parent}?force=true", headers=_hdr(admin_token))


def test_force_cascade_delete(admin_token):
    """force=true must cascade: parent + all descendants are deleted in one shot."""
    parent = _create(admin_token, "ITER57-PARENT-B", "ITR57PB1")
    child1 = _create(admin_token, "ITER57-CHILD-B1", "ITR57CB1", parent=parent)
    grandchild = _create(admin_token, "ITER57-GC", "ITR57GC1", parent=child1)
    r = requests.delete(f"{API_BASE}/api/entities/{parent}?force=true", headers=_hdr(admin_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["force"] is True
    assert body["deleted_entities"] == 3
    # Verify all three are gone
    for eid in (parent, child1, grandchild):
        r2 = requests.delete(f"{API_BASE}/api/entities/{eid}", headers=_hdr(admin_token))
        assert r2.status_code == 404


def test_delete_nonexistent_returns_404(admin_token):
    r = requests.delete(f"{API_BASE}/api/entities/nope_xyz_123", headers=_hdr(admin_token))
    assert r.status_code == 404
