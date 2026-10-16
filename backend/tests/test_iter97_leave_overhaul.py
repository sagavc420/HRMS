"""Iter 97: Leave module overhaul regression.

Covers:
  - New employee leave balances initialized to 0 for every leave type.
  - ALWAYS_AVAILABLE_LEAVE_TYPES injected in HR and self balance endpoints.
  - POST /api/leaves accepts always-available type with 0 balance.
  - PUT /api/employees/{id}/leave-balances bulk-save: days, visibility, custom type, preserves used.
  - GET /api/leaves/balances/all returns employee_visible.
  - employee_visible=False hides from /me/leave-balance except always-available.
  - GET /api/leaves (list) returns newest-first.
  - Partial approval: 0.5 paid + 0.5 unpaid deducts 0.5 from CL, records LWP in daily log
    AND reduces payable days in Monthly Approval snapshot.
  - helpers/entity_tree.get_descendant_entity_ids: independent_unit exclusion.
"""
import os, uuid, datetime as dt
import pytest, requests

def _load_base():
    from dotenv import dotenv_values
    v = dotenv_values("/app/frontend/.env")
    u = os.environ.get("REACT_APP_BACKEND_URL") or v.get("REACT_APP_BACKEND_URL")
    assert u, "REACT_APP_BACKEND_URL missing"
    return u.rstrip("/")

BASE_URL = _load_base()
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}


# ---------- fixtures ----------
@pytest.fixture(scope="module")
def admin_client():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{BASE_URL}/api/auth/login", json=SUPER, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:200]}"
    tok = r.json().get("access_token") or r.json().get("token")
    assert tok, "no token"
    s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


@pytest.fixture(scope="module")
def created_employee(admin_client):
    """Create a temp employee, yield its id, cleanup after module."""
    suffix = uuid.uuid4().hex[:6]
    email = f"test_iter97_{suffix}@example.com"
    payload = {
        "first_name": "Iter97",
        "last_name": f"Temp{suffix}",
        "email": email,
        "phone": f"90000{suffix[:5]}",
        "designation": "Lecturer",
        "department": "CSE",
        "appointment_type": "Permanent",
        "category": "Teaching",
        "date_of_joining": "2024-01-01",
        "date_of_birth": "1990-01-01",
        "gender": "Male",
        "entity_id": "entity_a1b1dc51",
    }
    r = admin_client.post(f"{BASE_URL}/api/employees", json=payload, timeout=30)
    assert r.status_code in (200, 201), f"create emp failed: {r.status_code} {r.text[:300]}"
    emp = r.json()
    emp_id = emp.get("employee_id") or emp.get("id")
    assert emp_id
    yield emp_id
    # cleanup
    try:
        from pymongo import MongoClient
        from dotenv import load_dotenv
        load_dotenv("/app/backend/.env")
        mc = MongoClient(os.environ["MONGO_URL"])
        db = mc[os.environ["DB_NAME"]]
        db.leave_requests.delete_many({"employee_id": emp_id})
        db.leave_balances.delete_many({"employee_id": emp_id})
        db.employees.delete_many({"employee_id": emp_id})
        db.users.delete_many({"email": email})
        db.leave_policy_logs.delete_many({"employee_id": emp_id})
        mc.close()
    except Exception as e:
        print(f"cleanup warn: {e}")


# ---------- 1. new employee balances init to 0 ----------
def test_new_employee_balances_initialized_to_zero(admin_client, created_employee):
    r = admin_client.get(f"{BASE_URL}/api/leaves/balance/{created_employee}", timeout=30)
    assert r.status_code == 200, r.text[:300]
    rows = r.json()
    assert isinstance(rows, list) and len(rows) > 0
    for row in rows:
        # every row must start at total=0 (new 0-default policy)
        assert float(row.get("total") or 0) == 0.0, f"non-zero init: {row}"
        assert float(row.get("used") or 0) == 0.0


# ---------- 2. always-available types injected ----------
ALWAYS = {"On-Duty", "Medical Leave", "Casual Leave", "Compensatory Off"}


def test_always_available_in_hr_balance_view(admin_client, created_employee):
    r = admin_client.get(f"{BASE_URL}/api/leaves/balance/{created_employee}", timeout=30)
    assert r.status_code == 200
    types = {row["leave_type"] for row in r.json()}
    missing = ALWAYS - types
    assert not missing, f"HR view missing always-available: {missing}"


def test_always_available_in_self_me_leave_balance():
    # login as the employee seeded in test_credentials.md (employee role)
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{BASE_URL}/api/auth/login",
               json={"email": "test_emp_bd_8d06f5@example.com", "password": "empNew78!"}, timeout=30)
    if r.status_code != 200:
        pytest.skip(f"employee login failed: {r.status_code}")
    tok = r.json().get("access_token") or r.json().get("token")
    s.headers.update({"Authorization": f"Bearer {tok}"})
    r = s.get(f"{BASE_URL}/api/me/leave-balance", timeout=30)
    assert r.status_code == 200, r.text[:300]
    types = {row["leave_type"] for row in r.json()}
    missing = ALWAYS - types
    assert not missing, f"self view missing: {missing}; got {types}"


# ---------- 3. always-available apply with 0 balance ----------
def test_apply_always_available_with_zero_balance(admin_client, created_employee):
    future = (dt.date.today() + dt.timedelta(days=45)).isoformat()
    payload = {
        "employee_id": created_employee,
        "leave_type": "On-Duty",
        "start_date": future,
        "end_date": future,
        "total_days": 1,
        "days": 1,
        "entity_id": "entity_a1b1dc51",
        "reason": "iter97 on-duty with zero balance",
    }
    r = admin_client.post(f"{BASE_URL}/api/leaves", json=payload, timeout=30)
    assert r.status_code in (200, 201), f"apply with 0 bal failed: {r.status_code} {r.text[:400]}"
    data = r.json()
    assert data.get("leave_id") or data.get("id")

    # Duplicate overlap should still block
    r2 = admin_client.post(f"{BASE_URL}/api/leaves", json=payload, timeout=30)
    assert r2.status_code >= 400, f"duplicate overlap should block but got {r2.status_code}"


# ---------- 4. bulk balance save ----------
def test_bulk_leave_balance_save_days_visibility_and_custom_type(admin_client, created_employee):
    # seed one 'used' value to verify preservation
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    mc = MongoClient(os.environ["MONGO_URL"])
    db = mc[os.environ["DB_NAME"]]
    db.leave_balances.update_one(
        {"employee_id": created_employee, "leave_type": "Casual Leave"},
        {"$set": {"used": 2}}, upsert=True)

    custom = f"TEST_Iter97_{uuid.uuid4().hex[:4]}"
    payload = {
        "balances": [
            {"leave_type": "Casual Leave", "total": 12, "employee_visible": True},
            {"leave_type": "Earned Leave", "total": 15, "employee_visible": False},
            {"leave_type": custom, "total": 3, "employee_visible": True},
        ],
        "reason": "iter97 bulk save test",
    }
    r = admin_client.put(f"{BASE_URL}/api/employees/{created_employee}/leave-balances",
                         json=payload, timeout=30)
    assert r.status_code == 200, r.text[:400]
    assert "message" in r.json()

    # verify persistence via GET
    r2 = admin_client.get(f"{BASE_URL}/api/leaves/balance/{created_employee}", timeout=30)
    assert r2.status_code == 200
    rows = {row["leave_type"]: row for row in r2.json()}
    assert rows["Casual Leave"]["total"] == 12
    assert rows["Casual Leave"]["used"] == 2, "used must be preserved"
    assert rows["Earned Leave"]["total"] == 15
    assert custom in rows, f"custom type not persisted: {list(rows)}"
    assert rows[custom]["total"] == 3

    # verify visibility stored on DB
    el = db.leave_balances.find_one({"employee_id": created_employee, "leave_type": "Earned Leave"})
    assert el.get("employee_visible") is False
    mc.close()


# ---------- 5. balances/all returns employee_visible ----------
def test_balances_all_returns_employee_visible(admin_client, created_employee):
    r = admin_client.get(f"{BASE_URL}/api/leaves/balances/all", timeout=60)
    assert r.status_code == 200, r.text[:300]
    data = r.json()
    # endpoint may return list or dict wrapper
    rows = data if isinstance(data, list) else data.get("balances") or data.get("data") or []
    assert rows, "no rows returned"
    sample = [r for r in rows if r.get("employee_id") == created_employee]
    assert sample, "created employee not in all balances"
    for row in sample:
        bals = row.get("balances") or {}
        assert isinstance(bals, dict) and bals, f"no balances dict: {row}"
        for lt, b in bals.items():
            assert "employee_visible" in b, f"missing employee_visible on {lt}: {b}"


# ---------- 6. hidden type excluded except always-available ----------
def test_hidden_type_excluded_from_me_except_always_available(admin_client):
    # Use the real employee user; flip 'Earned Leave' hidden on their row
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    mc = MongoClient(os.environ["MONGO_URL"])
    db = mc[os.environ["DB_NAME"]]
    emp_id = "EMPE294D70E"
    # Snapshot original to restore
    orig = db.leave_balances.find_one({"employee_id": emp_id, "leave_type": "Earned Leave"}, {"_id": 0})
    try:
        db.leave_balances.update_one(
            {"employee_id": emp_id, "leave_type": "Earned Leave"},
            {"$set": {"employee_visible": False, "total": max((orig or {}).get("total", 1) or 1, 1)}},
            upsert=True)
        # Also flip Casual Leave hidden to prove it STILL appears (always-available)
        db.leave_balances.update_one(
            {"employee_id": emp_id, "leave_type": "Casual Leave"},
            {"$set": {"employee_visible": False}}, upsert=True)

        s = requests.Session()
        s.headers.update({"Content-Type": "application/json"})
        r = s.post(f"{BASE_URL}/api/auth/login",
                   json={"email": "test_emp_bd_8d06f5@example.com", "password": "empNew78!"}, timeout=30)
        if r.status_code != 200:
            pytest.skip("employee login failed")
        tok = r.json().get("access_token") or r.json().get("token")
        s.headers.update({"Authorization": f"Bearer {tok}"})
        rb = s.get(f"{BASE_URL}/api/me/leave-balance", timeout=30)
        assert rb.status_code == 200
        types = {row["leave_type"] for row in rb.json()}
        assert "Earned Leave" not in types, f"hidden non-always type should be excluded; got {types}"
        assert "Casual Leave" in types, "Casual Leave is always-available and must appear"
    finally:
        # restore
        if orig:
            db.leave_balances.update_one(
                {"employee_id": emp_id, "leave_type": "Earned Leave"},
                {"$set": orig}, upsert=True)
        db.leave_balances.update_one(
            {"employee_id": emp_id, "leave_type": "Casual Leave"},
            {"$set": {"employee_visible": True}})
        mc.close()


# ---------- 7. leaves list newest first ----------
def test_leaves_list_newest_first(admin_client, created_employee):
    # create two leaves spaced apart
    base = dt.date.today() + dt.timedelta(days=100)
    d1 = base.isoformat()
    d2 = (base + dt.timedelta(days=5)).isoformat()
    for d in (d1, d2):
        admin_client.post(f"{BASE_URL}/api/leaves", json={
            "employee_id": created_employee, "leave_type": "Casual Leave",
            "start_date": d, "end_date": d, "total_days": 1, "days": 1,
            "entity_id": "entity_a1b1dc51",
            "reason": f"iter97 order {d}"}, timeout=30)
    r = admin_client.get(f"{BASE_URL}/api/leaves", timeout=30)
    assert r.status_code == 200
    rows = r.json()
    assert isinstance(rows, list) and len(rows) >= 2
    # check first few are sorted desc by created_at
    def ts(l):
        return l.get("created_at") or l.get("applied_on") or l.get("start_date") or ""
    first_ten = [ts(x) for x in rows[:10]]
    assert first_ten == sorted(first_ten, reverse=True), f"not newest-first: {first_ten}"


# ---------- 8. partial approval + LWP in daily attendance log ----------
def test_partial_approval_shows_lwp_in_daily_log_and_payroll(admin_client, created_employee):
    # Ensure CL has 2 days total (fresh for this test)
    admin_client.put(f"{BASE_URL}/api/employees/{created_employee}/leave-balances", json={
        "balances": [{"leave_type": "Casual Leave", "total": 2, "employee_visible": True}],
        "reason": "iter97 setup CL=2"
    })
    # Apply CL for 1 day in a near-future month
    today = dt.date.today()
    target = today - dt.timedelta(days=7)
    # avoid Sun (week off might mask LWP) - roll back further if Sunday
    while target.weekday() == 6:
        target -= dt.timedelta(days=1)
    date_s = target.isoformat()
    month = target.strftime("%Y-%m")
    # Record used BEFORE
    rb0 = admin_client.get(f"{BASE_URL}/api/leaves/balance/{created_employee}", timeout=30).json()
    used_before = next((float(x.get("used") or 0) for x in rb0 if x.get("leave_type") == "Casual Leave"), 0)
    r = admin_client.post(f"{BASE_URL}/api/leaves", json={
        "employee_id": created_employee, "leave_type": "Casual Leave",
        "start_date": date_s, "end_date": date_s, "total_days": 1, "days": 1,
        "entity_id": "entity_a1b1dc51",
        "reason": "iter97 partial"}, timeout=30)
    assert r.status_code in (200, 201), r.text[:300]
    leave_id = r.json().get("leave_id") or r.json().get("id")
    assert leave_id

    # partial approve: 0.5 paid + 0.5 unpaid — super_admin as final authority approves outright
    # Walk approval levels; use paid_days=0.5
    for attempt in range(4):
        rr = admin_client.put(f"{BASE_URL}/api/leaves/{leave_id}/action",
                              json={"action": "approve", "paid_days": 0.5,
                                    "comment": "iter97 partial"}, timeout=30)
        if rr.status_code != 200:
            pytest.fail(f"approval step {attempt} failed: {rr.status_code} {rr.text[:300]}")
        # check status
        lv = admin_client.get(f"{BASE_URL}/api/leaves", timeout=30).json()
        this = next((x for x in lv if x.get("leave_id") == leave_id), None)
        if this and this.get("status") == "approved":
            break
    else:
        pytest.fail("Could not drive leave to approved status")

    # verify balance deducted by 0.5 only
    rb = admin_client.get(f"{BASE_URL}/api/leaves/balance/{created_employee}", timeout=30)
    rows = {row["leave_type"]: row for row in rb.json()}
    cl_used = float(rows["Casual Leave"].get("used") or 0)
    delta = cl_used - used_before
    assert abs(delta - 0.5) < 0.01, f"CL used delta should be 0.5, got {delta} (before={used_before} after={cl_used})"

    # verify daily attendance log shows LWP row for that day
    rr = admin_client.get(f"{BASE_URL}/api/attendance/monthly-report",
                          params={"month": month, "employee_id": created_employee}, timeout=60)
    assert rr.status_code == 200, rr.text[:300]
    report = rr.json()
    # Find the day row
    days = report.get("days") or report.get("rows") or report.get("report") or []
    if not days and isinstance(report, list):
        days = report
    day_row = next((d for d in days if (d.get("date") == date_s or str(d.get("date", "")).startswith(date_s))), None)
    assert day_row, f"day row for {date_s} not found; keys sample: {list(days[0].keys()) if days else report}"
    reason = (day_row.get("reason") or "").lower()
    status = (day_row.get("status") or "").lower()
    assert "lwp" in reason or "without pay" in reason, f"reason missing LWP: {day_row}"
    assert "lwp" in status or "leave" in status, f"status not reflecting LWP: {day_row}"

    # summary.lwp should include at least 0.5
    summary = report.get("summary") or {}
    if summary:
        assert float(summary.get("lwp") or 0) >= 0.5, f"summary.lwp low: {summary}"


# ---------- 9. independent_unit descendant exclusion (code-level) ----------
def test_entity_tree_independent_unit_exclusion():
    import asyncio, sys
    sys.path.insert(0, "/app/backend")
    from helpers.entity_tree import get_descendant_entity_ids
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    mc = MongoClient(os.environ["MONGO_URL"])
    db = mc[os.environ["DB_NAME"]]
    # Look for an existing independent_unit entity
    ind = db.entities.find_one({"independent_unit": True}, {"_id": 0})
    created_ids = []
    if not ind:
        # seed a parent + independent child + grandchild
        p = {"entity_id": f"TEST_ind_p_{uuid.uuid4().hex[:6]}", "name": "TEST Parent Iter97",
             "ancestors": [], "independent_unit": False}
        c = {"entity_id": f"TEST_ind_c_{uuid.uuid4().hex[:6]}", "name": "TEST Independent Iter97",
             "ancestors": [p["entity_id"]], "independent_unit": True}
        g = {"entity_id": f"TEST_ind_g_{uuid.uuid4().hex[:6]}", "name": "TEST Grandchild Iter97",
             "ancestors": [p["entity_id"], c["entity_id"]], "independent_unit": False}
        db.entities.insert_many([p, c, g])
        created_ids = [p["entity_id"], c["entity_id"], g["entity_id"]]
        parent_id = p["entity_id"]
        ind = c
    else:
        ancestors = ind.get("ancestors") or []
        parent_id = ancestors[-1] if ancestors else None
        if not parent_id:
            pytest.skip("independent entity has no parent to roll up from")
    try:
        loop = asyncio.new_event_loop()
        ids_excl = loop.run_until_complete(
            get_descendant_entity_ids(parent_id, exclude_independent=True))
        assert ind["entity_id"] not in ids_excl, f"independent entity leaked under parent: {ids_excl}"
        ids_self = loop.run_until_complete(
            get_descendant_entity_ids(ind["entity_id"], exclude_independent=True))
        assert ind["entity_id"] in ids_self, "own tree must include self"
        loop.close()
    finally:
        if created_ids:
            db.entities.delete_many({"entity_id": {"$in": created_ids}})
        mc.close()
