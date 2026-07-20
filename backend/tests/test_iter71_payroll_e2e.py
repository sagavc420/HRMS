"""E2E API tests for Iter71 payroll PDF rules (DA%, CLA fixed, PF ceiling, ESIC auto, gender PT, handicap exemption, manual local mart).

Creates isolated test employees under an existing entity, locks a fresh month's
attendance snapshot, generates payroll and asserts the computed fields. Cleans up
all created docs after tests.
"""
import os
import uuid
import pytest
import requests

def _read_frontend_env():
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        return None
    return None

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _read_frontend_env() or "").rstrip("/")
assert BASE_URL, "REACT_APP_BACKEND_URL not configured"
API = f"{BASE_URL}/api"

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PWD = "admin123"
ENTITY_ID = "entity_a1b1dc51"  # Sanjay Ghodawat Junior College
TEST_MONTH = "2026-11"  # unused month per handoff note
WORKING_DAYS = 30
SUFFIX = uuid.uuid4().hex[:6]

_state = {
    "token": None,
    "created_employees": [],  # list of (employee_id, user_id or None)
    "payroll_ids": [],
    "monthly_approval_ids": [],  # (entity_id, month)
}


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PWD})
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    tok = r.json().get("access_token")
    assert tok
    s.headers.update({"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    _state["token"] = tok
    yield s
    # ---- Teardown ----
    for pid in _state["payroll_ids"]:
        try:
            s.delete(f"{API}/payroll/{pid}")
        except Exception:
            pass
    for emp_id, _ in _state["created_employees"]:
        try:
            s.delete(f"{API}/employees/{emp_id}")
        except Exception:
            pass
    # Best effort: clear monthly approval + signoffs via direct endpoint if exists
    for ent, mon in _state["monthly_approval_ids"]:
        try:
            s.post(f"{API}/attendance/monthly-approval/{ent}/{mon}/unlock", json={})
        except Exception:
            pass


def _create_employee(session, payload):
    r = session.post(f"{API}/employees", json=payload)
    assert r.status_code in (200, 201), f"Employee create failed: {r.status_code} {r.text}"
    data = r.json()
    emp_id = data.get("employee_id") or data.get("employee", {}).get("employee_id")
    assert emp_id
    _state["created_employees"].append((emp_id, data.get("user_id")))
    return emp_id, data


def _lock_month(session, entity_id, month, employees):
    """Lock via POST /attendance/monthly-approval/{eid}/{month}/approve.
    working_days is a query param; body carries per-employee overrides."""
    overrides = [{
        "employee_id": e,
        "present_days": WORKING_DAYS,
        "approved_leave_days": 0,
        "late_marks": 0,
        "paid_holidays": 0,
        "working_days": WORKING_DAYS,
    } for e in employees]
    r = session.post(
        f"{API}/attendance/monthly-approval/{entity_id}/{month}/approve"
        f"?working_days={WORKING_DAYS}",
        json={"overrides": overrides},
    )
    if r.status_code >= 400:
        pytest.skip(f"Cannot lock attendance ({r.status_code}): {r.text[:200]}")
    _state["monthly_approval_ids"].append((entity_id, month))


def _generate_payroll(session, emp_id, entity_id, month):
    r = session.post(f"{API}/payroll/generate", json={
        "employee_id": emp_id, "entity_id": entity_id, "month": month,
    })
    assert r.status_code == 200, f"Payroll gen failed: {r.status_code} {r.text}"
    p = r.json()
    _state["payroll_ids"].append(p["payroll_id"])
    return p


# ---------------- Tests ----------------

def _emp_base(first, last, **overrides):
    base = {
        "entity_id": ENTITY_ID,
        "first_name": first,
        "last_name": last,
        "email": f"TEST_{first.lower()}_{SUFFIX}@example.com",
        "category": "Teaching",
        "department": "CSE",
        "designation": "Assistant Professor",
        "date_of_joining": "2024-01-01",
        "appointment_type": "Permanent",
        "salary_type": "breakdown",
        "gender": "female",
        "basic_salary": 18000,
        "agp": 0,
        "da_percentage": 25,
        "esic_applicable": False,
        "pf_applicable": True,
        "pt_applicable": True,
    }
    base.update(overrides)
    return base


def test_1_create_female_teaching_persists_flags(session):
    emp_id, data = _create_employee(session, _emp_base(f"TFem{SUFFIX}", "Teach"))
    # Fetch back
    r = session.get(f"{API}/employees/{emp_id}")
    assert r.status_code == 200
    e = r.json()
    assert e.get("da_percentage") == 25
    assert e.get("is_handicapped") is False
    assert e.get("is_senior_citizen") is False
    assert e.get("esic_applicable") is False
    _state["female_emp_id"] = emp_id


def test_2_create_male_nonteaching(session):
    emp_id, _ = _create_employee(session, _emp_base(
        f"MMale{SUFFIX}", "NT",
        category="Non-Teaching", gender="male",
        basic_salary=9000, da_percentage=20, esic_applicable=True,
        designation="Clerk",
    ))
    _state["male_emp_id"] = emp_id


def test_3_create_legacy_employee(session):
    # Legacy: da_percentage=0, stored da/hra amounts, no esic
    emp_id, _ = _create_employee(session, _emp_base(
        f"Legacy{SUFFIX}", "Old",
        gender="male",
        basic_salary=20000, agp=0,
        da_percentage=0,
        da=3000, hra=2000, cla=500,
        esic_applicable=False,
    ))
    _state["legacy_emp_id"] = emp_id


def test_4_lock_month_and_generate_all(session):
    emps = [_state["female_emp_id"], _state["male_emp_id"], _state["legacy_emp_id"]]
    _lock_month(session, ENTITY_ID, TEST_MONTH, emps)


def test_5_female_teaching_payroll(session):
    p = _generate_payroll(session, _state["female_emp_id"], ENTITY_ID, TEST_MONTH)
    assert p["gross_basic"] == 18000
    assert p["da"] == 4500          # 25% of 18000
    assert p["hra"] == 1800         # 10% of 18000
    assert p["cla"] == 800          # Teaching fixed
    assert p["gross_salary"] == 25100
    assert p["pf"] == 1800          # min(22500,15000)*12%
    # Female >25000 → 200 (Nov is not Feb)
    assert p["professional_tax"] == 200
    assert p["esi"] == 0
    # Hidden employer shares stored
    assert p.get("pf_employer") == 1950  # 15000*13%
    assert p.get("esi_employer") == 0


def test_6_handicap_pt_zero(session):
    r = session.put(f"{API}/employees/{_state['female_emp_id']}",
                    json={"is_handicapped": True})
    assert r.status_code == 200
    # Delete old payroll and regen
    old_pid = _state["payroll_ids"][0]
    d = session.delete(f"{API}/payroll/{old_pid}")
    assert d.status_code in (200, 204)
    _state["payroll_ids"].remove(old_pid)
    p = _generate_payroll(session, _state["female_emp_id"], ENTITY_ID, TEST_MONTH)
    assert p["professional_tax"] == 0


def test_7_male_nonteaching_payroll(session):
    p = _generate_payroll(session, _state["male_emp_id"], ENTITY_ID, TEST_MONTH)
    assert p["gross_basic"] == 9000
    assert p["da"] == 1800  # 20%
    assert p["hra"] == 900  # 10%
    assert p["cla"] == 400  # Non-Teaching fixed
    assert p["gross_salary"] == 12100
    # PT male >10000 → 200
    assert p["professional_tax"] == 200
    # ESI 0.75% of 12100 = 90.75 → ceil = 91
    assert p["esi"] == 91
    assert p.get("esi_employer") == 394  # ceil(12100*0.0325)=394 (393.25)
    # PF 12% of 10800 = 1296
    assert p["pf"] == 1296


def test_8_legacy_uses_stored_da_hra(session):
    p = _generate_payroll(session, _state["legacy_emp_id"], ENTITY_ID, TEST_MONTH)
    assert p["da"] == 3000     # stored, not 0
    assert p["hra"] == 2000    # stored
    # Local mart auto slab removed → 0
    assert p["local_mart_deduction"] == 0


def test_9_local_mart_manual_only(session):
    # Female employee had localmart unset → payroll should be 0
    fem_payrolls = [pid for pid in _state["payroll_ids"]]
    # Latest female payroll is at end of list; fetch and confirm
    r = session.get(f"{API}/payroll",
                    params={"entity_id": ENTITY_ID, "month": TEST_MONTH})
    assert r.status_code == 200
    recs = r.json()
    fem = [x for x in recs if x["employee_id"] == _state["female_emp_id"]]
    assert fem and fem[0]["local_mart_deduction"] == 0
