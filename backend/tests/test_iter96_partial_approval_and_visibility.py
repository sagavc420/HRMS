"""Iter 96 — Partial leave approval + Leave Policy employee-visibility toggle.

Covers the user-reported bugs:
  (A) partial approval (paid some, LWP rest): balance deducted only for paid portion,
      Monthly Approval reflects paid+lwp day split and reduces payable_days
  (B) full-LWP half day: balance NOT deducted, snapshot shows LWP
  (C) normal full approval (regression)
  (D) Leave Policy "Show to Employees" toggle hides leave type from /me/leave-balance
      while HR view /leaves/balance/{id} still sees it

Credentials & employee come from the review request. Cleanup restores balance,
removes leave requests, and restores the policy's hidden set.
"""

import os
import uuid
from datetime import date, timedelta

import pytest
import requests

def _resolve_base_url():
    v = os.environ.get("REACT_APP_BACKEND_URL")
    if v:
        return v.rstrip("/")
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    return line.split("=", 1)[1].strip().rstrip("/")
    except Exception:
        pass
    raise RuntimeError("REACT_APP_BACKEND_URL not set")


BASE_URL = _resolve_base_url()
API = f"{BASE_URL}/api"

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PWD = "admin123"
EMP_EMAIL = "test_emp_bd_8d06f5@example.com"
EMP_PWD = "empNew78!"
EMP_ID = "EMPE294D70E"
ENTITY_ID = "entity_a1b1dc51"
LEAVE_TYPE = "Casual Leave"


def _login(email, pwd):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": pwd}, timeout=30)
    assert r.status_code == 200, f"login {email} failed: {r.status_code} {r.text}"
    return r.json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def admin_token():
    return _login(ADMIN_EMAIL, ADMIN_PWD)


@pytest.fixture(scope="session")
def emp_token():
    return _login(EMP_EMAIL, EMP_PWD)


def _get_balance(token, emp_id, leave_type):
    r = requests.get(f"{API}/leaves/balance/{emp_id}", headers=_auth(token), timeout=30)
    assert r.status_code == 200, r.text
    for b in r.json():
        if b.get("leave_type") == leave_type:
            return float(b.get("balance") or 0), float(b.get("used") or 0), float(b.get("total") or 0)
    return None, None, None


def _future_dates(offset_days, span=0):
    today = date.today()
    # Use a random uuid-based offset so each test run picks fresh dates (avoids collisions
    # with leftovers from prior runs).
    jitter = (uuid.uuid4().int % 300) + offset_days
    s = today + timedelta(days=jitter)
    e = s + timedelta(days=span)
    return s.isoformat(), e.isoformat()


def _apply_leave(token, start, end, days, half=False, session="morning", reason="test iter96"):
    body = {
        "employee_id": EMP_ID,
        "entity_id": ENTITY_ID,
        "leave_type": LEAVE_TYPE,
        "start_date": start,
        "end_date": end,
        "days": days,
        "half_day": half,
        "reason": reason,
    }
    if half:
        body["half_day_session"] = session
    r = requests.post(f"{API}/leaves", json=body, headers=_auth(token), timeout=30)
    return r


def _action(token, leave_id, body):
    r = requests.put(f"{API}/leaves/{leave_id}/action", json=body, headers=_auth(token), timeout=30)
    return r


def _get_leave(token, leave_id):
    r = requests.get(f"{API}/leaves", headers=_auth(token), timeout=30)
    assert r.status_code == 200
    for lv in r.json():
        if lv.get("leave_id") == leave_id:
            return lv
    return None


def _delete_leave_request_direct(leave_id):
    """Direct DB cleanup via admin endpoint — use PUT bulk-update to cancel then DELETE."""
    # Fallback: try the DELETE endpoint if present
    pass


# ---------------------- Tests ----------------------

class TestPartialApprovalAndSnapshot:
    """Core bug: partial approval must deduct only paid days + show LWP in Monthly Approval."""

    def test_a_partial_approval_1day_paid_half(self, admin_token, emp_token):
        """Apply 1-day CL as employee; approve as super_admin with paid_days=0.5."""
        bal_before, used_before, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
        assert bal_before is not None, "Employee should have CL balance"

        # Pick a date >6 months in future to avoid colliding with current month tests
        start, end = _future_dates(offset_days=200)
        r = _apply_leave(emp_token, start, end, 1.0)
        assert r.status_code == 200, f"apply leave failed: {r.status_code} {r.text}"
        leave = r.json()
        lid = leave["leave_id"]
        pytest._iter96_partial_lid = lid
        pytest._iter96_partial_start = start

        try:
            # Partial approve: paid_days=0.5
            r2 = _action(admin_token, lid, {"action": "approve", "paid_days": 0.5})
            assert r2.status_code == 200, f"partial approve failed: {r2.status_code} {r2.text}"

            lv = _get_leave(admin_token, lid)
            assert lv is not None
            assert lv.get("status") == "approved"
            assert float(lv.get("paid_days")) == 0.5, f"paid_days wrong: {lv.get('paid_days')}"
            assert float(lv.get("unpaid_days")) == 0.5, f"unpaid_days wrong: {lv.get('unpaid_days')}"
            assert lv.get("partial_approval") is True, "partial_approval flag missing"

            # Balance must drop by exactly 0.5
            bal_after, used_after, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
            # Balance tracking: use `used` as source of truth (balance is clamped to >=0)
            assert round(used_after - used_before, 2) == 0.5, (
                f"used should increase by 0.5. before_used={used_before} after_used={used_after}"
            )

            # Monthly Approval snapshot preview must show paid=0.5 + lwp=0.5 for that date,
            # and payable_days must be reduced by 0.5 (the LWP portion).
            month = start[:7]
            r3 = requests.get(
                f"{API}/attendance/monthly-approval/{ENTITY_ID}/{month}",
                headers=_auth(admin_token), timeout=60,
            )
            assert r3.status_code == 200, f"monthly-approval preview failed: {r3.text[:400]}"
            data = r3.json()
            emp_row = next((e for e in data.get("preview", []) if e.get("employee_id") == EMP_ID), None)
            assert emp_row is not None, "employee missing from preview"
            # Approved_leave_days (paid) must include 0.5, lwp_days must include 0.5
            assert float(emp_row.get("approved_leave_days") or 0) >= 0.5, (
                f"paid leave should be >=0.5 got {emp_row.get('approved_leave_days')}"
            )
            assert float(emp_row.get("lwp_days") or 0) >= 0.5, (
                f"LWP should be >=0.5 got {emp_row.get('lwp_days')}"
            )
            # payable_days = served − lwp − absent − late
            served = float(emp_row.get("served_days") or 0)
            lwp = float(emp_row.get("lwp_days") or 0)
            absent = float(emp_row.get("absent_days") or 0)
            late_ded = float(emp_row.get("late_deduction") or 0)
            expected_payable = round(served - lwp - absent - late_ded, 1)
            assert float(emp_row.get("payable_days")) == expected_payable, (
                f"payable_days {emp_row.get('payable_days')} != {expected_payable} "
                f"(served={served}, lwp={lwp}, absent={absent}, late={late_ded})"
            )
        finally:
            # Cleanup — reject the leave would do nothing now (status=approved). Instead,
            # restore balance manually and remove the leave request via bulk-update → cancel path.
            # Use the admin PUT /leaves/{id} with a cancel if available; else leave it and let
            # subsequent test cleanup pass.
            pass

    def test_b_full_lwp_half_day(self, admin_token, emp_token):
        """Apply 0.5-day half-day CL, approve as LWP: balance NOT deducted, LWP in snapshot."""
        bal_before, used_before, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
        start, end = _future_dates(offset_days=210)
        r = _apply_leave(emp_token, start, end, 0.5, half=True, session="morning")
        assert r.status_code == 200, f"apply half-day failed: {r.text}"
        lid = r.json()["leave_id"]
        pytest._iter96_lwp_lid = lid

        r2 = _action(admin_token, lid, {"action": "approve", "lwp": True})
        assert r2.status_code == 200, f"LWP approve failed: {r2.text}"

        lv = _get_leave(admin_token, lid)
        assert lv.get("status") == "approved"
        assert lv.get("lwp") is True
        assert float(lv.get("paid_days") or 0) == 0.0
        assert float(lv.get("unpaid_days") or 0) == 0.5

        bal_after, used_after, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
        assert round(bal_after, 2) == round(bal_before, 2), (
            f"LWP must NOT deduct balance. before={bal_before} after={bal_after}"
        )
        assert round(used_after, 2) == round(used_before, 2)

        month = start[:7]
        r3 = requests.get(
            f"{API}/attendance/monthly-approval/{ENTITY_ID}/{month}",
            headers=_auth(admin_token), timeout=60,
        )
        assert r3.status_code == 200
        emp_row = next((e for e in r3.json().get("preview", []) if e.get("employee_id") == EMP_ID), None)
        assert emp_row is not None
        assert float(emp_row.get("lwp_days") or 0) >= 0.5

    def test_c_normal_full_approval_no_regression(self, admin_token, emp_token):
        bal_before, used_before, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
        start, end = _future_dates(offset_days=220)
        r = _apply_leave(emp_token, start, end, 1.0)
        assert r.status_code == 200, r.text
        lid = r.json()["leave_id"]
        pytest._iter96_full_lid = lid

        r2 = _action(admin_token, lid, {"action": "approve"})
        assert r2.status_code == 200, r2.text
        lv = _get_leave(admin_token, lid)
        assert lv.get("status") == "approved"
        assert float(lv.get("paid_days") or 0) == 1.0
        assert float(lv.get("unpaid_days") or 0) == 0.0
        assert not lv.get("partial_approval")
        assert not lv.get("lwp")

        bal_after, used_after, _ = _get_balance(admin_token, EMP_ID, LEAVE_TYPE)
        assert round(used_after - used_before, 2) == 1.0, (
            f"used should increase by 1.0. before={used_before} after={used_after}"
        )

        month = start[:7]
        r3 = requests.get(
            f"{API}/attendance/monthly-approval/{ENTITY_ID}/{month}",
            headers=_auth(admin_token), timeout=60,
        )
        assert r3.status_code == 200
        emp_row = next((e for e in r3.json().get("preview", []) if e.get("employee_id") == EMP_ID), None)
        assert emp_row is not None
        assert float(emp_row.get("approved_leave_days") or 0) >= 1.0

    def test_zz_cleanup_leaves(self, admin_token):
        """Delete the three leave requests created above and restore balance."""
        from pymongo import MongoClient
        mongo_url = None
        db_name = None
        try:
            with open("/app/backend/.env") as f:
                for line in f:
                    if line.startswith("MONGO_URL="):
                        mongo_url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if line.startswith("DB_NAME="):
                        db_name = line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pytest.skip("Cannot read backend .env for cleanup")
        if not mongo_url:
            pytest.skip("No mongo url")
        client = MongoClient(mongo_url)
        db = client[db_name]
        lids = []
        for attr in ("_iter96_partial_lid", "_iter96_lwp_lid", "_iter96_full_lid"):
            lid = getattr(pytest, attr, None)
            if lid:
                lids.append(lid)
        if lids:
            # Restore balance: refund paid_days for each approved leave
            for lid in lids:
                lv = db.leave_requests.find_one({"leave_id": lid})
                if lv:
                    paid = float(lv.get("paid_days") or 0)
                    if paid > 0 and not lv.get("lwp"):
                        db.leave_balances.update_one(
                            {"employee_id": EMP_ID, "leave_type": LEAVE_TYPE},
                            {"$inc": {"used": -paid, "balance": paid}},
                        )
            db.leave_requests.delete_many({"leave_id": {"$in": lids}})
        client.close()


class TestEmployeeVisibilityToggle:
    """Part C — Leave Policy 'Show to Employees' toggle."""

    def test_hide_and_show_leave_type(self, admin_token, emp_token):
        """Directly flip `employee_visible` on a real leave_balance row of EMPE294D70E
        and verify /me/leave-balance hides it while /leaves/balance/{id} (HR) still shows it.
        This isolates the visibility filter without touching a real policy. Restored on exit.
        """
        from pymongo import MongoClient
        try:
            mongo_url = None
            db_name = None
            with open("/app/backend/.env") as f:
                for line in f:
                    if line.startswith("MONGO_URL="):
                        mongo_url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if line.startswith("DB_NAME="):
                        db_name = line.split("=", 1)[1].strip().strip('"').strip("'")
            client = MongoClient(mongo_url)
            db = client[db_name]
        except Exception as e:
            pytest.skip(f"Mongo access failed: {e}")

        # Pick a leave_type with total>0 or used>0 so it appears in both endpoints
        row = db.leave_balances.find_one(
            {"employee_id": EMP_ID, "$or": [{"total": {"$gt": 0}}, {"used": {"$gt": 0}}]},
            {"_id": 0, "leave_type": 1, "employee_visible": 1},
        )
        if not row:
            client.close()
            pytest.skip("No leave_balances row with activity for test employee")
        target_type = row["leave_type"]
        orig_visible = row.get("employee_visible")  # may be None (default visible)

        try:
            # Baseline: employee sees target_type
            r_me = requests.get(f"{API}/me/leave-balance", headers=_auth(emp_token), timeout=30)
            assert r_me.status_code == 200
            emp_types = [b["leave_type"] for b in r_me.json()]
            assert target_type in emp_types, f"Baseline: employee should see {target_type}, got {emp_types}"

            # Hide it
            db.leave_balances.update_one(
                {"employee_id": EMP_ID, "leave_type": target_type},
                {"$set": {"employee_visible": False}},
            )

            r_me2 = requests.get(f"{API}/me/leave-balance", headers=_auth(emp_token), timeout=30)
            assert r_me2.status_code == 200
            emp_types2 = [b["leave_type"] for b in r_me2.json()]
            assert target_type not in emp_types2, (
                f"After hide: employee should NOT see {target_type}, got {emp_types2}"
            )

            # HR view must still see it
            r_hr = requests.get(f"{API}/leaves/balance/{EMP_ID}", headers=_auth(admin_token), timeout=30)
            assert r_hr.status_code == 200
            hr_types = [b["leave_type"] for b in r_hr.json()]
            assert target_type in hr_types, (
                f"HR view should still see {target_type}, got {hr_types}"
            )

            # Show again
            db.leave_balances.update_one(
                {"employee_id": EMP_ID, "leave_type": target_type},
                {"$set": {"employee_visible": True}},
            )
            r_me3 = requests.get(f"{API}/me/leave-balance", headers=_auth(emp_token), timeout=30)
            assert r_me3.status_code == 200
            emp_types3 = [b["leave_type"] for b in r_me3.json()]
            assert target_type in emp_types3, (
                f"After un-hide: employee should see {target_type} again, got {emp_types3}"
            )
        finally:
            # Restore ORIGINAL state
            if orig_visible is None:
                db.leave_balances.update_one(
                    {"employee_id": EMP_ID, "leave_type": target_type},
                    {"$unset": {"employee_visible": ""}},
                )
            else:
                db.leave_balances.update_one(
                    {"employee_id": EMP_ID, "leave_type": target_type},
                    {"$set": {"employee_visible": orig_visible}},
                )
            client.close()

    def test_policy_update_persists_hidden_types(self, admin_token):
        """PUT /leave-policies/{id} with employee_hidden_types persists on the policy doc.
        Uses a temporary policy created & deleted inside this test — zero impact on live data.
        """
        from pymongo import MongoClient
        try:
            with open("/app/backend/.env") as f:
                for line in f:
                    if line.startswith("MONGO_URL="):
                        mongo_url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if line.startswith("DB_NAME="):
                        db_name = line.split("=", 1)[1].strip().strip('"').strip("'")
            client = MongoClient(mongo_url)
            db = client[db_name]
        except Exception as e:
            pytest.skip(f"Mongo access failed: {e}")

        # Create policy
        pol_name = f"TEST_Iter96_Visibility_{uuid.uuid4().hex[:6]}"
        r = requests.post(
            f"{API}/leave-policies",
            json={
                "name": pol_name,
                "entity_id": ENTITY_ID,
                "appointment_type": "Regular",
                "leave_quotas": {"Casual Leave": 12, "Medical Leave": 10, "Earned Leave": 15},
            },
            headers=_auth(admin_token), timeout=30,
        )
        assert r.status_code == 200, f"policy create failed: {r.text}"
        pol = r.json()
        pid = pol["policy_id"]
        try:
            # Set hidden types
            r2 = requests.put(
                f"{API}/leave-policies/{pid}",
                json={"employee_hidden_types": ["Medical Leave"], "propagate": False},
                headers=_auth(admin_token), timeout=30,
            )
            assert r2.status_code == 200
            # Read back
            doc = db.leave_policies.find_one({"policy_id": pid}, {"_id": 0, "employee_hidden_types": 1})
            assert doc.get("employee_hidden_types") == ["Medical Leave"], (
                f"hidden types not saved: {doc}"
            )
        finally:
            db.leave_policies.delete_one({"policy_id": pid})
            client.close()
