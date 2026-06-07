"""Iteration 47 — Settings inheritance + Staff-wise Leave Analytics filter.

Two new capabilities:
1. POST /api/branches/{entity_id}/inherit-settings — copies leave_policies,
   approval_hierarchies and geofence_configs from the nearest configured ancestor.
   Also auto-triggered on /api/branches/institute-with-branches and /api/entities.
2. GET /api/leaves/analytics?employee_id=... — narrows analytics to a single staff.
"""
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
def parent_with_settings(super_token):
    """Create a parent entity, seed it with a leave policy + approval hierarchy + geofence,
    then yield the entity_id. Cleans up at the end."""
    sfx = uuid.uuid4().hex[:5].upper()
    # 1) create a parent entity
    parent_payload = {
        "name": f"InhParent_{sfx}", "type": "University (UGC)", "code": f"INH{sfx}",
        "city": "Kolhapur", "state": "Maharashtra",
    }
    r = requests.post(f"{BASE}/api/entities", json=parent_payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    parent_id = r.json()["entity_id"]

    # 2) seed a leave_policy for this parent
    policy_payload = {
        "name": f"InhPolicy_{sfx}",
        "entity_id": parent_id,
        "quotas": {"Casual Leave": 12, "Earned Leave": 21},
        "is_active": True,
    }
    rp = requests.post(f"{BASE}/api/leave-policies", json=policy_payload, headers=_h(super_token), timeout=10)
    assert rp.status_code in (200, 201), rp.text
    policy_id = rp.json().get("policy_id")

    # 3) seed approval_hierarchy for this parent
    hier_payload = {
        "entity_id": parent_id,
        "department": "ALL",
        "L1": ["hod"], "L2": ["hr"], "L3": ["principal"],
        "is_active": True,
    }
    requests.post(f"{BASE}/api/approval-hierarchies", json=hier_payload, headers=_h(super_token), timeout=10)

    # 4) seed geofence_config for this parent
    geo_payload = {
        "latitude": 16.7, "longitude": 74.2, "radius": 350,
        "enabled": True, "strict_mode": False, "grace_period": 15,
        "work_start_time": "09:30", "work_end_time": "17:30",
    }
    requests.put(f"{BASE}/api/geofence/{parent_id}", json=geo_payload, headers=_h(super_token), timeout=10)

    yield {"entity_id": parent_id, "policy_id": policy_id, "sfx": sfx}

    # Cleanup
    requests.delete(f"{BASE}/api/entities/{parent_id}", headers=_h(super_token), timeout=10)
    if policy_id:
        try:
            requests.delete(f"{BASE}/api/leave-policies/{policy_id}", headers=_h(super_token), timeout=10)
        except Exception:
            pass


def test_create_child_entity_auto_inherits(super_token, parent_with_settings):
    """A new entity created under a configured parent inherits all three settings."""
    parent_id = parent_with_settings["entity_id"]
    sfx = parent_with_settings["sfx"]
    child_payload = {
        "name": f"InhChild_{sfx}",
        "type": "Branch",
        "code": f"CHL{sfx}",
        "city": "Kolhapur",
        "state": "Maharashtra",
        "parent_entity_id": parent_id,
    }
    r = requests.post(f"{BASE}/api/entities", json=child_payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    child = r.json()
    child_id = child["entity_id"]
    inh = child.get("_inheritance") or {}
    assert inh.get("source_entity_id") == parent_id
    assert inh.get("leave_policies", 0) >= 1
    assert inh.get("geofence_config") is True

    # Verify the child now has its own copy of the geofence (separate doc)
    rg = requests.get(f"{BASE}/api/geofence/{child_id}", headers=_h(super_token), timeout=10)
    assert rg.status_code == 200
    child_geo = rg.json()
    assert child_geo.get("radius") == 350
    assert child_geo.get("work_start_time") == "09:30"

    # And the child has at least one leave_policy
    rp = requests.get(f"{BASE}/api/leave-policies?entity_id={child_id}", headers=_h(super_token), timeout=10)
    assert rp.status_code == 200
    assert len(rp.json()) >= 1

    requests.delete(f"{BASE}/api/entities/{child_id}", headers=_h(super_token), timeout=10)


def test_institute_wizard_inherits_for_each_branch(super_token, parent_with_settings):
    """Create-institute-with-branches uses the new helper for the institute AND each branch."""
    parent_id = parent_with_settings["entity_id"]
    sfx = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"WizInst_{sfx}", "type": "University (UGC)", "code": f"WI{sfx}",
                      "city": "Atigre", "state": "Maharashtra", "parent_entity_id": parent_id},
        "branches": [
            {"name": f"WBr1_{sfx}", "code": f"WB1{sfx}", "city": "Atigre"},
            {"name": f"WBr2_{sfx}", "code": f"WB2{sfx}", "city": "Atigre"},
        ],
        "admin": {"name": f"WizAdmin_{sfx}", "email": f"wiz_{sfx.lower()}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=20)
    assert r.status_code == 200, r.text
    data = r.json()
    inh = data.get("inheritance") or {}
    # Institute inherits from parent
    assert (inh.get("institute") or {}).get("source_entity_id") == parent_id
    # Both branches inherit (from the institute which now has the settings)
    branch_inh = inh.get("branches") or []
    assert len(branch_inh) == 2
    for b in branch_inh:
        assert b.get("source_entity_id") is not None
        # branches should have inherited at least the geofence
        assert b.get("geofence_config") is True

    # Cleanup
    for b in data["branches"]:
        requests.delete(f"{BASE}/api/entities/{b['entity_id']}", headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/entities/{data['institute']['entity_id']}", headers=_h(super_token), timeout=10)


def test_manual_inherit_endpoint(super_token, parent_with_settings):
    """A child created BEFORE inheritance (or with no settings) can manually inherit."""
    parent_id = parent_with_settings["entity_id"]
    sfx = parent_with_settings["sfx"]
    child_payload = {
        "name": f"BareChild_{sfx}",
        "type": "Branch",
        "code": f"BCH{sfx}",
        "city": "Atigre",
        "parent_entity_id": parent_id,
    }
    r = requests.post(f"{BASE}/api/entities", json=child_payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    child_id = r.json()["entity_id"]

    # Re-invoking inherit-settings on a fully-inherited child is a no-op (returns 0 for everything)
    r2 = requests.post(f"{BASE}/api/branches/{child_id}/inherit-settings",
                       headers=_h(super_token), timeout=10)
    assert r2.status_code == 200
    s = r2.json()
    # Source should still be parent
    assert s.get("source_entity_id") == parent_id
    # But the leave_policies / hierarchies / geofence are already present so nothing new is copied
    assert s.get("leave_policies") == 0
    assert s.get("approval_hierarchies") == 0
    assert s.get("geofence_config") is False

    requests.delete(f"{BASE}/api/entities/{child_id}", headers=_h(super_token), timeout=10)


def test_inherit_endpoint_requires_auth(parent_with_settings):
    r = requests.post(f"{BASE}/api/branches/{parent_with_settings['entity_id']}/inherit-settings", timeout=10)
    assert r.status_code in (401, 403)


def test_leave_analytics_accepts_employee_id(super_token):
    """employee_id filter narrows analytics. With a bogus id, total should be 0."""
    r = requests.get(f"{BASE}/api/leaves/analytics?employee_id=EMP_DOES_NOT_EXIST_XYZ",
                     headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data.get("total") == 0
    assert data.get("by_status") == {}


def test_leave_analytics_employee_id_isolates_one_staff(super_token):
    """Pick an existing employee with leaves; analytics with their id must be a subset of all."""
    # Fetch some leaves to find a real employee_id
    rl = requests.get(f"{BASE}/api/leaves?limit=50", headers=_h(super_token), timeout=10)
    assert rl.status_code == 200
    leaves = rl.json()
    target_emp = None
    for lv in (leaves if isinstance(leaves, list) else leaves.get("data", [])):
        if lv.get("employee_id"):
            target_emp = lv["employee_id"]
            break
    if not target_emp:
        pytest.skip("No leaves with employee_id in DB to test isolation")
    r_all = requests.get(f"{BASE}/api/leaves/analytics", headers=_h(super_token), timeout=10)
    r_one = requests.get(f"{BASE}/api/leaves/analytics?employee_id={target_emp}",
                         headers=_h(super_token), timeout=10)
    assert r_all.status_code == 200 and r_one.status_code == 200
    all_total = r_all.json().get("total", 0)
    one_total = r_one.json().get("total", 0)
    assert one_total >= 1
    assert one_total <= all_total
