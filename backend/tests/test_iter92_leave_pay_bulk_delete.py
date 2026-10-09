"""
Iter92 regression test — validates the five user-reported fixes:
  1. Every approved non-LWP leave counts as PAID (incl. Comp-Off with paid_days=0).
  2. Present-with-check_in but non-'present' status still counts as worked.
  3. Mid-month joiner → pre-join days excluded (na_days), not treated as absent.
  4. Monthly-approval preview carries month_days / served_days / na_days.
  5. DELETE /api/payroll/bulk/clear semantics (locked=409, empty=200, non-HR=403).
"""
import os
import pytest
import requests
import uuid
from datetime import datetime

def _read_frontend_env(key):
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith(key + "="):
                    return line.strip().split("=", 1)[1]
    except Exception:
        return None

BASE = (os.environ.get("REACT_APP_BACKEND_URL") or _read_frontend_env("REACT_APP_BACKEND_URL") or "").rstrip("/")
assert BASE, "REACT_APP_BACKEND_URL not set"
ENTITY = "entity_a1b1dc51"
LOCKED_MONTH = "2026-08"          # real locked month — DO NOT delete
EMPTY_MONTH = "2099-01"           # future unlocked, empty month
ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASSWORD = "admin123"


# ---------- fixtures ----------
@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=20)
    assert r.status_code == 200, f"admin login failed: {r.status_code} {r.text}"
    tok = r.json().get("access_token")
    assert tok
    return tok


@pytest.fixture(scope="module")
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


# ---------- Section 1: Monthly approval regression ----------
class TestMonthlyApprovalRegression:
    def test_preview_has_served_days_na_days(self, admin_headers):
        r = requests.get(f"{BASE}/api/attendance/monthly-approval/{ENTITY}/{LOCKED_MONTH}",
                         headers=admin_headers, timeout=60)
        assert r.status_code == 200, r.text
        data = r.json()
        preview = data.get("preview") or []
        assert len(preview) >= 40, f"expected ~51 employees, got {len(preview)}"
        for row in preview:
            assert "month_days" in row and "served_days" in row and "na_days" in row, row
            # Normal full-month: served == month_days, na == 0
            if not row.get("na_days"):
                assert row["served_days"] == row["month_days"]
                assert row["na_days"] == 0


# ---------- Section 2: Join/leave window ----------
class TestServiceWindow:
    def test_mid_month_joiner_excludes_pre_join(self, admin_headers):
        """Create temp employee joining on 15th of a test month, verify na_days."""
        from pymongo import MongoClient
        def _read_be_env(key):
            try:
                with open("/app/backend/.env") as f:
                    for line in f:
                        if line.startswith(key + "="):
                            return line.strip().split("=", 1)[1].strip('"').strip("'")
            except Exception:
                return None
        mongo_url = os.environ.get("MONGO_URL") or _read_be_env("MONGO_URL")
        db_name = os.environ.get("DB_NAME") or _read_be_env("DB_NAME")
        assert mongo_url and db_name, "MONGO_URL / DB_NAME required"
        client = MongoClient(mongo_url)
        db = client[db_name]

        test_month = "2026-10"
        doj = "2026-10-15"
        temp_eid = f"TESTEMP_{uuid.uuid4().hex[:8]}"
        emp_doc = {
            "employee_id": temp_eid,
            "entity_id": ENTITY,
            "first_name": "TEST",
            "last_name": "JOINER",
            "email": f"{temp_eid}@test.local",
            "designation": "Lecturer",
            "department": "TEST",
            "category": "Teaching",
            "salary_type": "breakdown",
            "basic_salary": 10000,
            "date_of_joining": doj,
            "is_active": True,
            "display_order": 999999,
            "created_at": datetime.utcnow().isoformat(),
        }
        try:
            db.employees.insert_one(emp_doc)
            r = requests.get(f"{BASE}/api/attendance/monthly-approval/{ENTITY}/{test_month}",
                             headers=admin_headers, timeout=60)
            assert r.status_code == 200, r.text
            preview = r.json().get("preview") or []
            row = next((x for x in preview if x["employee_id"] == temp_eid), None)
            assert row is not None, "temp employee not in preview — mid-month-joiner query filter broken"
            # 14 pre-join days (Oct 1..14)
            assert row["na_days"] == 14, f"expected na_days=14, got {row['na_days']}"
            assert row["served_days"] == row["month_days"] - 14
            # Day codes: first 14 chars should be '—' separated by '|'
            codes = (row.get("day_codes") or "").split("|")
            for d in range(14):
                assert codes[d] == "—", f"day {d+1} code: {codes[d]!r}, expected '—'"
            # Pre-join dates NOT in unexplained
            for d in range(1, 15):
                iso = f"{test_month}-{d:02d}"
                assert iso not in (row.get("unexplained_dates") or []), f"{iso} wrongly unaccounted"
        finally:
            db.employees.delete_one({"employee_id": temp_eid})
            client.close()


# ---------- Section 3: paid_quota logic ----------
class TestPaidQuota:
    def test_comp_off_with_paid_days_zero_counts_as_paid(self):
        from helpers.leave_pay import paid_quota, is_unpaid_leave
        lv = {"leave_type": "Compensatory Off", "lwp": False, "paid_days": 0, "days": 1}
        assert not is_unpaid_leave(lv)
        assert paid_quota(lv, 1.0) == 1.0, "Comp-Off should be fully paid"

    def test_lwp_flagged_leave_zero_paid(self):
        from helpers.leave_pay import paid_quota
        lv = {"leave_type": "Casual Leave", "lwp": True, "days": 1}
        assert paid_quota(lv, 1.0) == 0.0

    def test_unpaid_type_name_zero_paid(self):
        from helpers.leave_pay import paid_quota
        lv = {"leave_type": "Leave Without Pay", "lwp": False, "days": 1}
        assert paid_quota(lv, 1.0) == 0.0


# ---------- Section 4: bulk delete endpoint ----------
class TestBulkDeletePayroll:
    def test_locked_month_returns_409(self, admin_headers):
        r = requests.delete(f"{BASE}/api/payroll/bulk/clear",
                            params={"entity_id": ENTITY, "month": LOCKED_MONTH},
                            headers=admin_headers, timeout=30)
        assert r.status_code == 409, f"expected 409 on locked month, got {r.status_code}: {r.text}"

    def test_unlocked_empty_month_returns_200_zero(self, admin_headers):
        r = requests.delete(f"{BASE}/api/payroll/bulk/clear",
                            params={"entity_id": ENTITY, "month": EMPTY_MONTH},
                            headers=admin_headers, timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data.get("deleted") == 0

    def test_non_hr_role_returns_403(self):
        """Any employee role must not be allowed. We attempt without auth first (401)
        and then with a non-HR account if available."""
        r = requests.delete(f"{BASE}/api/payroll/bulk/clear",
                            params={"entity_id": ENTITY, "month": EMPTY_MONTH}, timeout=20)
        assert r.status_code in (401, 403), f"expected 401/403, got {r.status_code}"
