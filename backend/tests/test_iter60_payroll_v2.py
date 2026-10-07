"""Iter 60 — Monthly Attendance Approval gateway + Payroll restructure tests."""
import os
import uuid
import pytest
import requests

def _read_backend_url():
    url = os.environ.get("REACT_APP_BACKEND_URL")
    if not url:
        try:
            with open("/app/frontend/.env") as f:
                for line in f:
                    if line.startswith("REACT_APP_BACKEND_URL="):
                        url = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    assert url, "REACT_APP_BACKEND_URL not set"
    return url.rstrip("/")

BASE_URL = _read_backend_url()
API = f"{BASE_URL}/api"

ENTITY_ID = "entity_a1b1dc51"
TEST_MONTH = "2026-10"  # fresh, unused month

# ---------- session/auth helpers ----------

def _login(email, password):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)
    assert r.status_code == 200, f"login failed for {email}: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="session")
def admin_token():
    return _login("sagar.chavan@sginstitute.in", "admin123")


@pytest.fixture(scope="session")
def hod_token():
    return _login("hod.cse@sginstitute.in", "hod123")


def _h(tok):
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


# ---------- fresh test employees (breakdown + consolidated) ----------

@pytest.fixture(scope="session")
def breakdown_emp(admin_token):
    eid = f"TEST_BD_{uuid.uuid4().hex[:6]}"
    payload = {
        "employee_id": eid,
        "first_name": "TEST_Breakdown",
        "last_name": "Emp",
        "email": f"{eid.lower()}@example.com",
        "phone": "9000000001",
        "department": "CSE",
        "designation": "Professor",
        "category": "teaching",
        "appointment_type": "permanent",
        "entity_id": ENTITY_ID,
        "date_of_joining": "2024-01-01",
        "salary_type": "breakdown",
        "basic_salary": 61545,
        "agp": 10000,
        "da": 71545,
        "hra": 7155,
        "cla": 800,
        "other_allowance": 47005,
        "provident_fund": 1800,
        "profession_tax": 200,
    }
    r = requests.post(f"{API}/employees", json=payload, headers=_h(admin_token), timeout=30)
    assert r.status_code in (200, 201), f"create breakdown emp failed: {r.status_code} {r.text}"
    real_id = (r.json() or {}).get("employee_id") or eid
    yield real_id
    requests.delete(f"{API}/employees/{real_id}", headers=_h(admin_token), timeout=30)


@pytest.fixture(scope="session")
def consolidated_emp(admin_token):
    eid = f"TEST_CONS_{uuid.uuid4().hex[:6]}"
    payload = {
        "employee_id": eid,
        "first_name": "TEST_Consolidated",
        "last_name": "Emp",
        "email": f"{eid.lower()}@example.com",
        "phone": "9000000002",
        "department": "CSE",
        "designation": "Lecturer",
        "category": "teaching",
        "appointment_type": "contractual",
        "entity_id": ENTITY_ID,
        "date_of_joining": "2024-01-01",
        "salary_type": "consolidated",
        "consolidated_salary": 45000,
    }
    r = requests.post(f"{API}/employees", json=payload, headers=_h(admin_token), timeout=30)
    assert r.status_code in (200, 201), f"create consolidated emp failed: {r.status_code} {r.text}"
    real_id = (r.json() or {}).get("employee_id") or eid
    yield real_id
    requests.delete(f"{API}/employees/{real_id}", headers=_h(admin_token), timeout=30)


# Clean any pre-existing approval/payroll for the test month
@pytest.fixture(scope="session", autouse=True)
def cleanup_month(admin_token):
    # Pre-cleanup
    requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                  headers=_h(admin_token), timeout=30)
    # delete payroll for this month for this entity
    pr = requests.get(f"{API}/payroll?entity_id={ENTITY_ID}&month={TEST_MONTH}",
                      headers=_h(admin_token), timeout=30)
    if pr.status_code == 200:
        for p in pr.json():
            requests.delete(f"{API}/payroll/{p['payroll_id']}", headers=_h(admin_token), timeout=30)
    yield
    # Post-cleanup
    pr = requests.get(f"{API}/payroll?entity_id={ENTITY_ID}&month={TEST_MONTH}",
                      headers=_h(admin_token), timeout=30)
    if pr.status_code == 200:
        for p in pr.json():
            requests.delete(f"{API}/payroll/{p['payroll_id']}", headers=_h(admin_token), timeout=30)
    requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                  headers=_h(admin_token), timeout=30)


# ==================== MONTHLY APPROVAL GET ====================

class TestMonthlyApprovalGet:
    def test_get_returns_keys(self, admin_token):
        r = requests.get(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        body = r.json()
        for k in ["entity_id", "month", "default_working_days", "calendar_days",
                  "locked", "preview", "payroll_already_generated"]:
            assert k in body, f"missing key {k} in {body.keys()}"
        assert body["entity_id"] == ENTITY_ID
        assert body["month"] == TEST_MONTH
        assert isinstance(body["preview"], list)
        if body["preview"]:
            sample = body["preview"][0]
            for k in ["employee_id", "employee_name", "working_days", "present_days",
                      "approved_leave_days", "late_marks", "payable_days", "salary_type"]:
                assert k in sample, f"missing preview key {k}"

    def test_get_invalid_month_400(self, admin_token):
        r = requests.get(f"{API}/attendance/monthly-approval/{ENTITY_ID}/2026-13",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 400, r.text

    def test_get_non_hr_403(self, hod_token):
        r = requests.get(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}",
                         headers=_h(hod_token), timeout=30)
        assert r.status_code == 403, r.text


# ==================== APPROVE / UNLOCK ====================

class TestApprovalLockUnlock:
    def test_payroll_gate_412_when_not_approved(self, admin_token, breakdown_emp):
        body = {"employee_id": breakdown_emp, "entity_id": ENTITY_ID, "month": TEST_MONTH}
        r = requests.post(f"{API}/payroll/generate", json=body, headers=_h(admin_token), timeout=30)
        assert r.status_code == 412, f"expected 412 not {r.status_code}: {r.text}"
        assert "not been approved" in r.text.lower() or "approval" in r.text.lower()

    def test_approve_locks_with_working_days_override(self, admin_token):
        r = requests.post(
            f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve?working_days=31",
            headers=_h(admin_token), timeout=60)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["approval"]["locked"] is True
        assert body["approval"]["working_days"] == 31

    def test_non_hr_cannot_approve(self, hod_token):
        r = requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve",
                          headers=_h(hod_token), timeout=30)
        assert r.status_code == 403

    def test_non_hr_cannot_unlock(self, hod_token):
        r = requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/unlock",
                          headers=_h(hod_token), timeout=30)
        assert r.status_code == 403


# ==================== PAYROLL CALC: BREAKDOWN ====================

class TestBreakdownPayroll:
    def test_generate_after_lock_succeeds(self, admin_token, breakdown_emp):
        # ensure month is locked with working_days=31 (already done above) and snapshot includes our new emp.
        # Re-approve to include freshly created emp.
        r = requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve?working_days=31",
                          headers=_h(admin_token), timeout=60)
        assert r.status_code == 200, r.text

        # Mark 31 present days for the breakdown employee
        # First clear any existing attendance for this employee in TEST_MONTH
        for d in range(1, 32):
            date_str = f"{TEST_MONTH}-{d:02d}"
            # naive: directly post attendance via API if it exists; else rely on snapshot 0 days
            requests.post(f"{API}/attendance/mark-attendance",
                          json={"employee_id": breakdown_emp, "date": date_str, "status": "present"},
                          headers=_h(admin_token), timeout=10)

        # Re-approve to refresh snapshot
        r = requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve?working_days=31",
                          headers=_h(admin_token), timeout=60)
        assert r.status_code == 200, r.text

        # Generate payroll
        body = {"employee_id": breakdown_emp, "entity_id": ENTITY_ID, "month": TEST_MONTH}
        r = requests.post(f"{API}/payroll/generate", json=body, headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, f"generate failed: {r.status_code} {r.text}"
        rec = r.json()

        # New schema keys present
        for k in ["pay", "agp", "gross_basic", "basic_salary", "da", "hra", "cla", "allowance",
                  "special_allowance", "arrears", "gross_salary", "pf", "professional_tax",
                  "tds", "bus_charges", "advance", "staff_quarters", "electricity",
                  "local_mart_deduction", "total_deductions", "net_salary", "attendance_approval_id"]:
            assert k in rec, f"missing key {k}"

        # Earnings check (might be prorated if not all 31 days present)
        snap_present = rec.get("present_days", 0)
        proration = (snap_present + rec.get("approved_leave_days", 0)) / 31.0
        assert rec["pay"] == 61545
        assert rec["agp"] == 10000
        assert rec["gross_basic"] == 71545
        # When fully present (31/31), values should match raw
        if snap_present >= 31:
            assert abs(rec["basic_salary"] - 71545) < 1
            assert abs(rec["da"] - 71545) < 1
            assert abs(rec["hra"] - 7155) < 1
            assert abs(rec["cla"] - 800) < 1
            assert abs(rec["special_allowance"] - 47005) < 1
            assert abs(rec["gross_salary"] - 198050) < 1
        # Deductions include pf 1800 + profession tax 200
        assert rec["pf"] == 1800
        assert rec["professional_tax"] >= 200
        assert rec["total_deductions"] >= 2000
        assert abs(rec["net_salary"] - (rec["gross_salary"] - rec["total_deductions"])) < 1


# ==================== EDIT PAYROLL RECOMPUTE ====================

class TestEditPayroll:
    def test_put_recomputes(self, admin_token, breakdown_emp):
        # Get existing payroll
        pr = requests.get(f"{API}/payroll?employee_id={breakdown_emp}&month={TEST_MONTH}",
                          headers=_h(admin_token), timeout=30).json()
        assert pr, "no payroll found to edit"
        pid = pr[0]["payroll_id"]

        r = requests.put(f"{API}/payroll/{pid}",
                         json={"advance": 5000, "local_mart_deduction": 1500},
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        rec = r.json()
        assert rec["advance"] == 5000
        assert rec["local_mart_deduction"] == 1500
        assert abs(rec["net_salary"] - (rec["gross_salary"] - rec["total_deductions"])) < 1
        # The two values should be reflected in total_deductions
        # total_deductions must be at least 5000+1500+pf+pt = 6500+2000 = 8500
        assert rec["total_deductions"] >= 8500


# ==================== PAYROLL CALC: CONSOLIDATED ====================

class TestConsolidatedPayroll:
    def test_consolidated_generate(self, admin_token, consolidated_emp):
        # Mark 30 days present
        for d in range(1, 31):
            requests.post(f"{API}/attendance/mark-attendance",
                          json={"employee_id": consolidated_emp,
                                "date": f"{TEST_MONTH}-{d:02d}",
                                "status": "present"},
                          headers=_h(admin_token), timeout=10)

        # Delete ALL payroll for this month so we can re-approve and include this employee
        pr = requests.get(f"{API}/payroll?entity_id={ENTITY_ID}&month={TEST_MONTH}",
                          headers=_h(admin_token), timeout=30).json()
        for p in pr:
            requests.delete(f"{API}/payroll/{p['payroll_id']}", headers=_h(admin_token), timeout=30)

        # Re-approve with wd=31 to refresh & include consolidated_emp
        r = requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{TEST_MONTH}/approve?working_days=31",
                          headers=_h(admin_token), timeout=60)
        assert r.status_code == 200, r.text

        body = {"employee_id": consolidated_emp, "entity_id": ENTITY_ID, "month": TEST_MONTH}
        r = requests.post(f"{API}/payroll/generate", json=body, headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        rec = r.json()
        assert rec["salary_type"] == "consolidated"
        assert rec["pf"] == 0
        assert rec["da"] == 0
        assert rec["hra"] == 0
        assert rec["cla"] == 0
        # Iter86: earnings are prorated on payable days (= month days - LWP - absent - late)
        expected_gross = round(45000 * float(rec.get("payable_days") or 0) / 31.0, 2)
        assert abs(rec["gross_salary"] - expected_gross) < 1, f"got {rec['gross_salary']} expected {expected_gross}"
        # PT slab: 200 if gross > 15000, else 0 (consolidated has no employer-stored PT here)
        if rec["gross_salary"] > 15000:
            assert rec["professional_tax"] >= 200, f"expected PT >=200 for gross {rec['gross_salary']}, got {rec['professional_tax']}"


# ==================== DESIGNATION CLA ====================

class TestDesignationCLA:
    def test_crud(self, admin_token):
        r = requests.get(f"{API}/payroll/designation-cla?entity_id={ENTITY_ID}",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200

        r = requests.post(
            f"{API}/payroll/designation-cla?entity_id={ENTITY_ID}&designation=TEST_Director&cla=800",
            headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text

        r = requests.get(f"{API}/payroll/designation-cla?entity_id={ENTITY_ID}",
                         headers=_h(admin_token), timeout=30)
        assert any(row["designation"] == "TEST_Director" and row["cla"] == 800 for row in r.json())

        r = requests.delete(
            f"{API}/payroll/designation-cla?entity_id={ENTITY_ID}&designation=TEST_Director",
            headers=_h(admin_token), timeout=30)
        assert r.status_code == 200

    def test_non_hr_forbidden(self, hod_token):
        r = requests.get(f"{API}/payroll/designation-cla?entity_id={ENTITY_ID}",
                         headers=_h(hod_token), timeout=30)
        assert r.status_code == 403


# ==================== BULK GENERATE GATE ====================

class TestBulkGate:
    def test_bulk_412_when_not_approved(self, admin_token):
        month = "2026-11"
        # Ensure not approved
        requests.post(f"{API}/attendance/monthly-approval/{ENTITY_ID}/{month}/unlock",
                      headers=_h(admin_token), timeout=30)
        r = requests.post(f"{API}/payroll/generate-bulk?entity_id={ENTITY_ID}&month={month}",
                          headers=_h(admin_token), timeout=30)
        assert r.status_code == 412, r.text
