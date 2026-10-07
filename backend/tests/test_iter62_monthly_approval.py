"""Iter 62 — Monthly Attendance Approval enhancements.

Covers:
  - Holiday Calendar CRUD (GET/POST/DELETE /api/attendance/holidays)
  - Mark all Sundays shortcut
  - Late-mark policy GET/PUT with range validation
  - Preview with calendar_days / approved_holiday_count / default_working_days / late_to_day_ratio
  - Approve with JSON body { overrides: [...] } — payable_days recompute
  - Role guards (403 for non-HR)
  - Payroll gate continues to use locked snapshot's payable_days
"""
import os
import pytest
import requests
from dotenv import load_dotenv

load_dotenv("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or "").rstrip("/")
assert BASE_URL.startswith("http"), f"REACT_APP_BACKEND_URL not set: {BASE_URL!r}"
SUPER_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_PWD = "admin123"
INST_EMAIL = "inst.admin@sginstitute.in"
INST_PWD = "admin123"
ENTITY_ID = "entity_a1b1dc51"
TEST_MONTH = "2026-11"  # November 2026 has 5 Sundays: 1, 8, 15, 22, 29


def _login(email, pwd):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": pwd}, timeout=20)
    if r.status_code != 200:
        pytest.skip(f"Login failed for {email}: {r.status_code} {r.text[:200]}")
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def super_token():
    return _login(SUPER_EMAIL, SUPER_PWD)


@pytest.fixture(scope="module")
def super_headers(super_token):
    return {"Authorization": f"Bearer {super_token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module", autouse=True)
def cleanup(super_headers):
    """Wipe holidays for TEST_MONTH at the start AND end of the session."""
    def _wipe():
        try:
            r = requests.get(f"{BASE_URL}/api/attendance/holidays",
                             params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                             headers=super_headers, timeout=15)
            if r.status_code == 200:
                for h in r.json():
                    requests.delete(f"{BASE_URL}/api/attendance/holidays",
                                    params={"entity_id": ENTITY_ID, "holiday_date": h["date"]},
                                    headers=super_headers, timeout=10)
        except Exception:
            pass
        # Also remove any locked approval to keep working_days override deterministic
        try:
            requests.post(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                          headers=super_headers, timeout=10)
        except Exception:
            pass
    _wipe()
    yield
    _wipe()


# ============== HOLIDAY CRUD ==============
class TestHolidays:
    def test_post_holiday_then_list(self, super_headers):
        r = requests.post(f"{BASE_URL}/api/attendance/holidays",
                          params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-11",
                                  "label": "TEST_Diwali", "holiday_type": "public"},
                          headers=super_headers, timeout=15)
        assert r.status_code == 200, r.text
        # Verify list
        r2 = requests.get(f"{BASE_URL}/api/attendance/holidays",
                          params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                          headers=super_headers, timeout=15)
        assert r2.status_code == 200
        items = r2.json()
        assert any(h["date"] == f"{TEST_MONTH}-11" and h["label"] == "TEST_Diwali" for h in items)

    def test_post_holiday_idempotent(self, super_headers):
        for _ in range(2):
            r = requests.post(f"{BASE_URL}/api/attendance/holidays",
                              params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-12",
                                      "label": "TEST_Idemp", "holiday_type": "institute"},
                              headers=super_headers, timeout=15)
            assert r.status_code == 200
        r2 = requests.get(f"{BASE_URL}/api/attendance/holidays",
                          params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                          headers=super_headers, timeout=15)
        matches = [h for h in r2.json() if h["date"] == f"{TEST_MONTH}-12"]
        assert len(matches) == 1, f"expected 1 row after idempotent POST, got {len(matches)}"

    def test_post_holiday_bad_date(self, super_headers):
        r = requests.post(f"{BASE_URL}/api/attendance/holidays",
                          params={"entity_id": ENTITY_ID, "holiday_date": "2026/11/15",
                                  "label": "bad"}, headers=super_headers, timeout=15)
        assert r.status_code == 400

    def test_delete_holiday(self, super_headers):
        requests.post(f"{BASE_URL}/api/attendance/holidays",
                      params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-13",
                              "label": "TEST_del"}, headers=super_headers, timeout=15)
        r = requests.delete(f"{BASE_URL}/api/attendance/holidays",
                            params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-13"},
                            headers=super_headers, timeout=15)
        assert r.status_code == 200
        # Second delete -> 404
        r2 = requests.delete(f"{BASE_URL}/api/attendance/holidays",
                             params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-13"},
                             headers=super_headers, timeout=15)
        assert r2.status_code == 404


# ============== MARK SUNDAYS ==============
class TestMarkSundays:
    def test_mark_sundays_returns_5_then_0(self, super_headers):
        # First wipe any sundays
        for d in ("01", "08", "15", "22", "29"):
            requests.delete(f"{BASE_URL}/api/attendance/holidays",
                            params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-{d}"},
                            headers=super_headers, timeout=10)
        r = requests.post(f"{BASE_URL}/api/attendance/holidays/mark-sundays",
                          params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                          headers=super_headers, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json()["added"] == 5, r.json()
        # Re-call -> 0
        r2 = requests.post(f"{BASE_URL}/api/attendance/holidays/mark-sundays",
                           params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                           headers=super_headers, timeout=15)
        assert r2.json()["added"] == 0

    def test_mark_sundays_bad_month(self, super_headers):
        r = requests.post(f"{BASE_URL}/api/attendance/holidays/mark-sundays",
                          params={"entity_id": ENTITY_ID, "month": "2026-13"},
                          headers=super_headers, timeout=15)
        assert r.status_code == 400


# ============== LATE POLICY ==============
class TestLatePolicy:
    def test_get_default(self, super_headers):
        # Reset first (best effort) — we'll set to 3
        requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                     params={"ratio": 3}, headers=super_headers, timeout=15)
        r = requests.get(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                         headers=super_headers, timeout=15)
        assert r.status_code == 200
        assert r.json()["ratio"] == 3

    def test_put_valid_ratio(self, super_headers):
        r = requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                         params={"ratio": 5}, headers=super_headers, timeout=15)
        assert r.status_code == 200
        # Verify persistence
        r2 = requests.get(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                          headers=super_headers, timeout=15)
        assert r2.json()["ratio"] == 5
        # Reset back to 3
        requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                     params={"ratio": 3}, headers=super_headers, timeout=15)

    @pytest.mark.parametrize("bad", [0, 11, -1])
    def test_put_bad_ratio(self, super_headers, bad):
        r = requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                         params={"ratio": bad}, headers=super_headers, timeout=15)
        assert r.status_code == 400


# ============== PREVIEW WITH HOLIDAYS ==============
class TestPreviewWithHolidays:
    def test_preview_after_sundays(self, super_headers):
        # Ensure 5 sundays marked
        requests.post(f"{BASE_URL}/api/attendance/holidays/mark-sundays",
                      params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                      headers=super_headers, timeout=15)
        r = requests.get(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}",
                        headers=super_headers, timeout=20)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["calendar_days"] == 30, d  # November
        assert d["approved_holiday_count"] >= 5
        # Iter86: working days = month days - weekly offs - declared holidays. Sundays marked
        # via mark-sundays are classified as weekly offs, not holidays, so they are not
        # double-counted.
        assert d["week_off_count"] >= 5, d
        assert d["default_working_days"] == d["month_days"] - d["week_off_count"] - d["holiday_count"]
        assert d["late_to_day_ratio"] >= 1
        assert isinstance(d["preview"], list)
        row = next((x for x in d["preview"] if not x.get("has_override")), None)
        if row:
            for k in ("paid_holidays", "payable_days", "present_days", "approved_leave_days", "late_deduction"):
                assert k in row, f"missing {k}"
            # paid_holidays = declared holidays only; Sundays land in week_off_days
            assert row["paid_holidays"] == d["holiday_count"]
            assert row["week_off_days"] == d["week_off_count"]
            # every calendar day lands in exactly one bucket
            assert row["accounted_days"] == row["month_days"], row


# ============== OVERRIDES ==============
class TestOverrides:
    def test_approve_with_override(self, super_headers):
        # Need at least 5 sunday holidays present
        requests.post(f"{BASE_URL}/api/attendance/holidays/mark-sundays",
                      params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                      headers=super_headers, timeout=15)
        r0 = requests.get(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}",
                          headers=super_headers, timeout=20)
        assert r0.status_code == 200
        d0 = r0.json()
        if not d0["preview"]:
            pytest.skip("No employees in preview")
        emp_id = d0["preview"][0]["employee_id"]
        holiday_count = d0["holiday_count"]
        week_offs = d0["week_off_count"]
        month_days = d0["month_days"]
        # Ensure late ratio = 3
        requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                     params={"ratio": 3}, headers=super_headers, timeout=15)

        body = {"overrides": [{"employee_id": emp_id, "present_days": 25, "late_marks": 9,
                               "approved_leave_days": 0, "paid_holidays": holiday_count}]}
        r = requests.post(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve",
                          headers=super_headers, json=body, timeout=20)
        assert r.status_code == 200, r.text
        # Now read back
        r2 = requests.get(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}",
                          headers=super_headers, timeout=20)
        snap = r2.json()["locked"]["employees_snapshot"]
        row = next(x for x in snap if x["employee_id"] == emp_id)
        assert row["has_override"] is True, row
        assert row["present_days"] == 25
        assert row["late_marks"] == 9
        # Iter86: absent is the balancing figure, payable = month_days - LWP - absent - late
        absent = max(0, month_days - 25 - 0 - 0 - holiday_count - week_offs)
        expected = max(0, month_days - 0 - absent - 3)
        assert row["absent_days"] == absent, row
        assert row["payable_days"] == expected, f"got {row['payable_days']} expected {expected}"

    def test_approve_without_body_still_works(self, super_headers):
        # First unlock (clean up the lock from previous test). Need to unlock since payroll may not exist.
        requests.post(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                      headers=super_headers, timeout=15)
        r = requests.post(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve",
                         headers=super_headers, timeout=20)
        # 200 expected; will lock with defaults
        assert r.status_code == 200, r.text
        # Cleanup unlock
        requests.post(f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                      headers=super_headers, timeout=15)


# ============== ROLE GUARDS ==============
class TestRoleGuards:
    @pytest.fixture(scope="class")
    def emp_token(self):
        # Find any employee user. Search via users endpoint with super admin auth.
        try:
            super_h = {"Authorization": f"Bearer {_login(SUPER_EMAIL, SUPER_PWD)}"}
            r = requests.get(f"{BASE_URL}/api/users", headers=super_h, timeout=15)
            if r.status_code != 200:
                pytest.skip(f"Cannot list users: {r.status_code}")
            emp_users = [u for u in r.json() if (u.get("role") or "").lower() == "employee"]
            if not emp_users:
                pytest.skip("No employee users")
            # Try common test passwords; if not, skip
            for u in emp_users[:8]:
                for pwd in ("password123", "Test@123", "Welcome@123", "admin123"):
                    rr = requests.post(f"{BASE_URL}/api/auth/login",
                                       json={"email": u["email"], "password": pwd}, timeout=10)
                    if rr.status_code == 200:
                        return rr.json()["access_token"]
            pytest.skip("Could not authenticate any employee account")
        except Exception as e:
            pytest.skip(f"emp_token fixture: {e}")

    def test_employee_cannot_view_holidays(self, emp_token):
        h = {"Authorization": f"Bearer {emp_token}"}
        r = requests.get(f"{BASE_URL}/api/attendance/holidays",
                         params={"entity_id": ENTITY_ID, "month": TEST_MONTH},
                         headers=h, timeout=15)
        assert r.status_code == 403

    def test_employee_cannot_post_holiday(self, emp_token):
        h = {"Authorization": f"Bearer {emp_token}"}
        r = requests.post(f"{BASE_URL}/api/attendance/holidays",
                          params={"entity_id": ENTITY_ID, "holiday_date": f"{TEST_MONTH}-20",
                                  "label": "x"}, headers=h, timeout=15)
        assert r.status_code == 403

    def test_employee_cannot_set_late_policy(self, emp_token):
        h = {"Authorization": f"Bearer {emp_token}"}
        r = requests.put(f"{BASE_URL}/api/attendance/late-mark-policy/{ENTITY_ID}",
                         params={"ratio": 4}, headers=h, timeout=15)
        assert r.status_code == 403
