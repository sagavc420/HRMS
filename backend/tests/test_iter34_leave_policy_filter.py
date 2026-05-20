"""Iter-34 backend tests: policy-aware leave-balance filtering + Half Day / Comp Off."""
import os, uuid, pytest, requests

BASE = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/") + "/api"
ADMIN = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE}/auth/login", json=ADMIN, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_h(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture(scope="module")
def entity_id(admin_h):
    r = requests.get(f"{BASE}/entities", headers=admin_h, timeout=10)
    assert r.status_code == 200
    return r.json()[0]["entity_id"]


# ---------- New policy with Half Day + Comp Off ----------
def test_create_policy_includes_half_day_and_comp_off(admin_h, entity_id):
    body = {
        "name": f"TEST_Iter34_Policy_{uuid.uuid4().hex[:6]}",
        "entity_id": entity_id,
        "appointment_type": "Permanent",
        "casual_leave": 12, "earned_leave": 15, "medical_leave": 10,
        "half_day": 12, "compensatory_off": 8,
        "disabled_categories": ["Maternity Leave", "Paternity Leave", "Study Leave",
                                "Academic Leave", "On-Duty", "Vacation Leave"]
    }
    r = requests.post(f"{BASE}/leave-policies", json=body, headers=admin_h, timeout=10)
    assert r.status_code == 200, r.text
    pol = r.json()
    quotas = pol["leave_quotas"]
    assert quotas.get("Half Day") == 12
    assert quotas.get("Compensatory Off") == 8
    assert quotas.get("Casual Leave") == 12
    pytest.policy_id = pol["policy_id"]


# ---------- Create test employee + user, then test balances ----------
@pytest.fixture(scope="module")
def test_employee(admin_h, entity_id):
    em = f"test_iter34_{uuid.uuid4().hex[:6]}@example.com"
    # Create user (auto-creates employee or we create both)
    user_payload = {
        "email": em, "password": "Pass@123", "name": "Iter34 Tester",
        "role": "employee", "entity_id": entity_id
    }
    ur = requests.post(f"{BASE}/admin/create-user", json=user_payload,
                       headers=admin_h, timeout=10)
    assert ur.status_code in (200, 201), ur.text

    emp_payload = {
        "entity_id": entity_id, "first_name": "Iter34", "last_name": "Tester",
        "email": em, "category": "Assistant Professor", "department": "CSE",
        "designation": "AP", "date_of_joining": "2024-01-01",
        "appointment_type": "Permanent"
    }
    er = requests.post(f"{BASE}/employees", json=emp_payload,
                       headers=admin_h, timeout=10)
    assert er.status_code in (200, 201), er.text
    emp = er.json()
    yield {"email": em, "employee_id": emp["employee_id"], "password": "Pass@123"}
    # Cleanup
    requests.delete(f"{BASE}/employees/{emp['employee_id']}", headers=admin_h, timeout=10)


def test_balance_no_policy_returns_core_only(admin_h, test_employee):
    # HR view of balance for new employee without policy
    r = requests.get(f"{BASE}/leaves/balance/{test_employee['employee_id']}",
                     headers=admin_h, timeout=10)
    assert r.status_code == 200, r.text
    balances = r.json()
    types = {b["leave_type"] for b in balances}
    # Must be subset of core (no policy yet, no used)
    allowed_core = {"Casual Leave", "Earned Leave", "Medical Leave"}
    assert types.issubset(allowed_core), f"Got extra leave types: {types - allowed_core}"
    assert len(balances) <= 3


def test_balance_with_policy_filters(admin_h, test_employee):
    # Apply policy created in earlier test
    policy_id = pytest.policy_id
    r = requests.post(
        f"{BASE}/employees/{test_employee['employee_id']}/apply-leave-policy",
        params={"policy_id": policy_id}, headers=admin_h, timeout=10
    )
    assert r.status_code == 200, r.text

    r = requests.get(f"{BASE}/leaves/balance/{test_employee['employee_id']}",
                     headers=admin_h, timeout=10)
    assert r.status_code == 200
    types = {b["leave_type"] for b in r.json()}
    # Must include Half Day + Comp Off, must exclude disabled categories
    assert "Half Day" in types
    assert "Compensatory Off" in types
    for blocked in ["Maternity Leave", "Paternity Leave", "Study Leave",
                    "Academic Leave", "On-Duty", "Vacation Leave"]:
        assert blocked not in types, f"{blocked} should be filtered out"


def test_me_leave_balance_filters(test_employee):
    r = requests.post(f"{BASE}/auth/login",
                      json={"email": test_employee["email"],
                            "password": test_employee["password"]}, timeout=10)
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = requests.get(f"{BASE}/me/leave-balance", headers=h, timeout=10)
    assert r.status_code == 200
    types = {b["leave_type"] for b in r.json()}
    assert "Half Day" in types and "Compensatory Off" in types
    for blocked in ["Maternity Leave", "Paternity Leave", "Study Leave"]:
        assert blocked not in types


# ---------- Apply Half Day leave (0.5 day) ----------
def test_apply_half_day_leave(admin_h, test_employee, entity_id):
    body = {
        "employee_id": test_employee["employee_id"], "entity_id": entity_id,
        "leave_type": "Half Day", "start_date": "2026-02-10",
        "end_date": "2026-02-10", "days": 0.5,
        "half_day": True, "half_day_session": "morning",
        "reason": "TEST_Iter34 half day"
    }
    r = requests.post(f"{BASE}/leaves", json=body, headers=admin_h, timeout=10)
    assert r.status_code == 200, r.text
    leave = r.json()
    assert leave["leave_type"] == "Half Day"
    assert leave["days"] == 0.5
    assert leave["half_day"] is True
    assert leave["half_day_session"] == "morning"
    pytest.half_day_id = leave["leave_id"]


def test_apply_comp_off_leave(admin_h, test_employee, entity_id):
    body = {
        "employee_id": test_employee["employee_id"], "entity_id": entity_id,
        "leave_type": "Compensatory Off", "start_date": "2026-02-15",
        "end_date": "2026-02-15", "days": 1,
        "reason": "TEST_Iter34 comp off"
    }
    r = requests.post(f"{BASE}/leaves", json=body, headers=admin_h, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["leave_type"] == "Compensatory Off"


# ---------- Cleanup module-level policy ----------
def test_zz_cleanup(admin_h):
    if hasattr(pytest, "policy_id"):
        requests.delete(f"{BASE}/leave-policies/{pytest.policy_id}",
                        headers=admin_h, timeout=10)
    if hasattr(pytest, "half_day_id"):
        requests.delete(f"{BASE}/leaves/{pytest.half_day_id}",
                        headers=admin_h, timeout=10)
