"""
Iter 85 — Monthly Approval decomposition + Leave policy allotment propagation.

Covers the five items from the review request:
 1. 0.5-day mismatch explanation on EMP_TESTMIS (Sep 2026)
 2. Monthly Report tab still shows present=23 for same employee
 3. Leave type decomposition + Week Off / Holiday / LWP separation in snapshot
 4. Leave policy edit propagation (leave_quotas_replace + propagate=true)
 5. Regression smoke on existing flows
"""
import os
import pytest
import requests
import uuid

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
ENTITY = "entity_a1b1dc51"
MONTH = "2026-09"
EMP = "EMP_TESTMIS"

SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{API}/auth/login", json=SUPER)
    assert r.status_code == 200, r.text
    tok = r.json().get("token") or r.json().get("access_token")
    if tok:
        s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


# ---------- 1. Monthly Approval snapshot decomposition ----------
@pytest.mark.skip(reason="Superseded by test_iter86_day_tally.py — the snapshot now uses the full month day tally (present+leave+LWP+holiday+weekoff+absent = month days) and the attendance_present_raw / report_match / adjustments fields were replaced.")
class TestMonthlyApprovalDecomposition:
    def test_snapshot_fields_and_mismatch_explained(self, admin):
        r = admin.get(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}")
        assert r.status_code == 200, r.text
        data = r.json()
        preview = data.get("preview") or data.get("rows") or []
        row = next((p for p in preview if p.get("employee_id") == EMP), None)
        assert row is not None, f"EMP_TESTMIS not found. Got {len(preview)} rows."
        # Core mismatch fields
        assert round(float(row["present_days"]), 2) == 22.5, row
        assert round(float(row["attendance_present_raw"]), 2) == 23.0, row
        assert round(float(row["approved_leave_days"]), 2) == 0.5, row
        assert round(float(row["payable_days"]), 2) == 23.0, row
        assert row.get("report_match") is False
        # No day lost
        assert round(float(row["present_days"]) + float(row["approved_leave_days"]), 2) == 23.0

        # Adjustments contain the Sep-15 explanation
        adjs = row.get("adjustments") or []
        found = [a for a in adjs if "2026-09-15" in str(a.get("date", a))]
        assert found, f"Expected an adjustment entry on 2026-09-15, got {adjs}"

    def test_decomposition_fields_present(self, admin):
        r = admin.get(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}")
        row = next(p for p in r.json()["preview"] if p.get("employee_id") == EMP)
        for key in ("leave_by_type", "week_off_days", "absent_days", "lwp_days", "paid_holidays"):
            assert key in row, f"missing field {key}"
        assert isinstance(row["leave_by_type"], dict)
        # Casual Leave: 0.5 is the seeded split
        assert round(float(row["leave_by_type"].get("Casual Leave", 0)), 2) == 0.5


# ---------- 2. Monthly Report tab figure ----------
@pytest.mark.skip(reason="Depends on the retired EMP_TESTMIS seed; covered by test_iter86_day_tally.py")
class TestMonthlyReportFigure:
    def test_report_shows_23_present(self, admin):
        r = admin.get(f"{API}/attendance/monthly-report",
                      params={"employee_id": EMP, "month": MONTH})
        assert r.status_code == 200, r.text
        body = r.json()
        summary = body.get("summary") or body
        present = summary.get("present")
        assert present is not None, body
        assert round(float(present), 2) == 23.0, f"expected 23, got {present}"


# ---------- 3. Leave policy edits propagate ----------
class TestLeavePolicyAllotment:
    def test_policies_return_staff_count(self, admin):
        r = admin.get(f"{API}/leave-policies")
        assert r.status_code == 200
        pols = r.json()
        assert isinstance(pols, list) and pols
        assert any("staff_count" in p for p in pols), "staff_count missing on policies"

    def test_update_propagates_and_preserves_used(self, admin):
        # Create a dedicated test policy + attach ourselves to it via a test employee
        pol_name = f"TEST_POL_{uuid.uuid4().hex[:6]}"
        r = admin.post(f"{API}/leave-policies", json={
            "name": pol_name,
            "leave_quotas": {"Casual Leave": 10, "Earned Leave": 5}
        })
        assert r.status_code in (200, 201), r.text
        policy_id = r.json().get("policy_id") or r.json().get("id")
        assert policy_id

        # Create a staff member on this policy — seed directly in Mongo
        # to avoid Pydantic Employee validator churn.
        from pymongo import MongoClient
        mc = MongoClient(os.environ.get("MONGO_URL"))
        db = mc[os.environ.get("DB_NAME")]
        emp_id = f"TEST_EMP_{uuid.uuid4().hex[:6].upper()}"
        db.employees.insert_one({
            "employee_id": emp_id, "first_name": "TEST", "last_name": "Propagate",
            "email": f"{emp_id.lower()}@example.com", "department": "ITI",
            "designation": "Instructor", "entity_id": ENTITY,
            "leave_policy_id": policy_id, "is_active": True,
            "date_of_joining": "2024-01-01",
        })

        # Seed used=1 on Casual Leave so we can verify "used" is preserved,
        # and seed an Earned Leave balance so we can verify "removed-type" switch-off.
        db.leave_balances.update_one(
            {"employee_id": emp_id, "leave_type": "Casual Leave"},
            {"$set": {"total": 10, "used": 1, "balance": 9, "is_applicable": True}},
            upsert=True)
        db.leave_balances.update_one(
            {"employee_id": emp_id, "leave_type": "Earned Leave"},
            {"$set": {"total": 5, "used": 0, "balance": 5, "is_applicable": True}},
            upsert=True)

        try:
            # Now PUT with leave_quotas_replace + propagate=True.
            # - Casual Leave -> 15 (should keep used=1, balance=14)
            # - Earned Leave removed (should flip to total=0, is_applicable=False)
            # - Medical Leave -> 6 (new)
            r = admin.put(f"{API}/leave-policies/{policy_id}", json={
                "leave_quotas_replace": {"Casual Leave": 15, "Medical Leave": 6},
                "propagate": True
            })
            assert r.status_code == 200, r.text
            body = r.json()
            assert body.get("employees_updated", 0) >= 1, body

            # Verify balances
            cl = db.leave_balances.find_one({"employee_id": emp_id, "leave_type": "Casual Leave"})
            assert cl and float(cl["total"]) == 15 and float(cl["used"]) == 1
            assert float(cl["balance"]) == 14

            el = db.leave_balances.find_one({"employee_id": emp_id, "leave_type": "Earned Leave"})
            assert el and float(el.get("total") or 0) == 0
            assert el.get("is_applicable") is False

            ml = db.leave_balances.find_one({"employee_id": emp_id, "leave_type": "Medical Leave"})
            assert ml and float(ml["total"]) == 6
        finally:
            # Cleanup
            db.employees.delete_one({"employee_id": emp_id})
            db.leave_balances.delete_many({"employee_id": emp_id})
            db.leave_policies.delete_one({"policy_id": policy_id})


# ---------- 4. Regression smoke ----------
class TestRegressionSmoke:
    @pytest.mark.parametrize("path", [
        "/leaves", "/leaves/my-approvals", "/leaves/balances/all",
        "/leaves/balances/audit", "/payroll",
    ])
    def test_endpoints_200(self, admin, path):
        r = admin.get(f"{API}{path}")
        assert r.status_code == 200, f"{path} -> {r.status_code}: {r.text[:200]}"

    def test_status_report(self, admin):
        r = admin.get(f"{API}/attendance/status-report",
                      params={"month": MONTH, "entity_id": ENTITY})
        assert r.status_code == 200, r.text

    def test_monthly_approval_get(self, admin):
        r = admin.get(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}")
        assert r.status_code == 200
        body = r.json()
        assert "preview" in body or "rows" in body or "locked" in body
