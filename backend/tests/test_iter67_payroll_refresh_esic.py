"""Iter 67 tests — payable-days refresh, ESIC, category bulk generate, branch move."""
import os
import uuid
import io
import pytest
import requests
from datetime import datetime, timezone

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
API = f"{BASE_URL}/api"

SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{API}/auth/login", json=SUPER, timeout=30)
    assert r.status_code == 200, r.text
    tok = r.json().get("access_token")
    assert tok
    return tok


@pytest.fixture(scope="module")
def H(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture(scope="module")
def scope(H):
    """Pick an entity + create a test employee. Lock a fresh month for that entity."""
    ents = requests.get(f"{API}/entities", headers=H, timeout=30).json()
    assert isinstance(ents, list) and ents
    # Prefer an entity that has some employees already
    entity_id = None
    for e in ents:
        eid = e.get("entity_id") or e.get("id")
        emps = requests.get(f"{API}/employees", headers=H, params={"entity_id": eid}, timeout=30).json()
        if isinstance(emps, list) and len(emps) >= 1:
            entity_id = eid
            break
    assert entity_id, "No entity with employees found"

    # Pick a month unused for approval. Try 2019-01 (unlikely used)
    month = "2019-01"

    # Ensure our test employee exists
    tag = uuid.uuid4().hex[:6]
    payload = {
        "first_name": "TEST", "last_name": f"Iter67_{tag}",
        "email": f"test_iter67_{tag}@example.com",
        "employee_code": f"TEST67{tag.upper()}",
        "entity_id": entity_id,
        "designation": "Assistant Professor",
        "department": "TEST",
        "category": "Teaching",
        "salary_type": "breakdown",
        "basic_salary": 20000,
        "agp": 5000,
        "da": 6000,
        "hra": 3000,
        "cla": 0,
        "pf_applicable": False,
        "pt_applicable": False,
        "local_mart_applicable": False,
        "is_active": True,
        "joining_date": "2023-01-01",
        "date_of_joining": "2023-01-01",
        "appointment_type": "permanent",
    }
    r = requests.post(f"{API}/employees", headers=H, json=payload, timeout=30)
    assert r.status_code in (200, 201), r.text
    emp = r.json()
    employee_id = emp.get("employee_id") or emp.get("id")
    assert employee_id

    # Also create a Non-Teaching employee for category filter test
    payload_nt = dict(payload)
    payload_nt.update({
        "first_name": "TESTN", "last_name": f"Iter67NT_{tag}",
        "email": f"test_iter67nt_{tag}@example.com",
        "employee_code": f"TSTN67{tag.upper()}",
        "category": "Non-Teaching",
        "basic_salary": 15000, "agp": 0, "da": 4000, "hra": 2000,
    })
    r2 = requests.post(f"{API}/employees", headers=H, json=payload_nt, timeout=30)
    assert r2.status_code in (200, 201), r2.text
    emp_nt_id = (r2.json().get("employee_id") or r2.json().get("id"))

    # Lock month attendance (approve monthly attendance) — pass overrides so test emps
    # get 26 present days each (fresh months have zero attendance records → 0 payable)
    ov_body = {"overrides": [
        {"employee_id": employee_id, "present_days": 26, "approved_leave_days": 0, "late_marks": 0, "paid_holidays": 4, "working_days": 26},
        {"employee_id": emp_nt_id, "present_days": 26, "approved_leave_days": 0, "late_marks": 0, "paid_holidays": 4, "working_days": 26},
    ]}
    r = requests.post(
        f"{API}/attendance/monthly-approval/{entity_id}/{month}/approve",
        headers=H, params={"working_days": 26}, json=ov_body, timeout=60
    )
    # If already locked with payrolls, try another month
    if r.status_code == 409:
        month = "2019-02"
        r = requests.post(
            f"{API}/attendance/monthly-approval/{entity_id}/{month}/approve",
            headers=H, params={"working_days": 26}, json=ov_body, timeout=60
        )
    assert r.status_code == 200, f"lock failed: {r.status_code} {r.text}"

    yield {
        "entity_id": entity_id,
        "month": month,
        "employee_id": employee_id,
        "employee_id_nt": emp_nt_id,
        "tag": tag,
    }


def _login_ok():
    r = requests.post(f"{API}/auth/login", json=SUPER, timeout=30)
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_login():
    _login_ok()


def test_bulk_generate_category_teaching(H, scope):
    """Category=Teaching should include the teaching test employee and skip NT."""
    r = requests.post(
        f"{API}/payroll/generate-bulk",
        headers=H,
        params={"entity_id": scope["entity_id"], "month": scope["month"], "category": "Teaching"},
        timeout=120,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    print(f"BULK GEN RESULT: {data}")
    assert "generated" in data
    # Fetch payroll list for month; find our teaching + verify NT NOT generated
    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    ids = {p["employee_id"] for p in plist}
    assert scope["employee_id"] in ids, f"Teaching employee missing from generated payroll: {ids}"
    # NOTE: existing entity employees may not have category=Teaching, but our NT test emp shouldn't be in
    assert scope["employee_id_nt"] not in ids, "Non-teaching employee wrongly included when category=Teaching"


def test_payable_days_math_and_no_lop(H, scope):
    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    mine = next(p for p in plist if p["employee_id"] == scope["employee_id"])
    # Calendar days of the month
    y, m = int(scope["month"][:4]), int(scope["month"][5:7])
    import calendar
    month_days = calendar.monthrange(y, m)[1]
    assert mine.get("month_days") == month_days
    payable = mine.get("payable_days")
    assert payable is not None
    # basic_salary should be ~ (20000+5000) * payable / month_days
    expected = round((25000 * payable) / month_days, 2)
    assert abs(float(mine["basic_salary"]) - expected) < 1.0, f"basic {mine['basic_salary']} vs expected {expected}"
    assert float(mine.get("lop_amount") or 0) == 0
    # total_deductions should not include lop_amount (deductions are all zero for this emp)
    assert float(mine.get("total_deductions") or 0) < 1.0


def test_auto_refresh_on_master_change(H, scope):
    """Change master DA; GET payroll?month=.. should refresh non-edited record."""
    # bump DA from 6000 -> 8000
    r = requests.put(
        f"{API}/employees/{scope['employee_id']}",
        headers=H, json={"da": 8000}, timeout=30,
    )
    assert r.status_code == 200, r.text

    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    mine = next(p for p in plist if p["employee_id"] == scope["employee_id"])
    y, m = int(scope["month"][:4]), int(scope["month"][5:7])
    import calendar
    month_days = calendar.monthrange(y, m)[1]
    payable = mine["payable_days"]
    expected_da = round(8000 * payable / month_days, 2)
    assert abs(float(mine["da"]) - expected_da) < 1.0, f"refreshed DA {mine['da']} vs expected {expected_da}"
    assert mine.get("status") in ("processed", "verified", "approved")


def test_esi_edit_recomputes(H, scope):
    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    mine = next(p for p in plist if p["employee_id"] == scope["employee_id"])
    pid = mine["payroll_id"]
    old_total_ded = float(mine.get("total_deductions") or 0)
    old_net = float(mine.get("net_salary") or 0)

    r = requests.put(f"{API}/payroll/{pid}", headers=H, json={"esi": 150}, timeout=30)
    assert r.status_code == 200, r.text
    updated = r.json()
    # Some endpoints return message only — refetch if so
    if not isinstance(updated, dict) or "total_deductions" not in updated:
        updated = next(p for p in requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json() if p["payroll_id"] == pid)
    assert float(updated.get("esi") or 0) == 150
    assert abs(float(updated["total_deductions"]) - (old_total_ded + 150)) < 1.0
    assert abs(float(updated["net_salary"]) - (old_net - 150)) < 1.0


def test_refresh_skips_manually_edited(H, scope):
    """After manual edit (updated_by set), refresh should NOT overwrite."""
    # bump master DA once more; record should NOT change since updated_by is set
    r = requests.put(f"{API}/employees/{scope['employee_id']}", headers=H, json={"da": 12000}, timeout=30)
    assert r.status_code == 200

    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    mine = next(p for p in plist if p["employee_id"] == scope["employee_id"])
    y, m = int(scope["month"][:4]), int(scope["month"][5:7])
    import calendar
    month_days = calendar.monthrange(y, m)[1]
    payable = mine["payable_days"]
    # DA should still reflect prior value (8000-based prorate), NOT 12000
    da_if_refreshed = round(12000 * payable / month_days, 2)
    assert abs(float(mine["da"]) - da_if_refreshed) > 1.0, "record was refreshed despite manual-edit flag"


def test_persist_to_master(H, scope):
    plist = requests.get(f"{API}/payroll", headers=H, params={"month": scope["month"], "entity_id": scope["entity_id"]}, timeout=60).json()
    mine = next(p for p in plist if p["employee_id"] == scope["employee_id"])
    pid = mine["payroll_id"]
    r = requests.put(f"{API}/payroll/{pid}", headers=H, json={"da": 9999, "persist_to_master": True}, timeout=30)
    assert r.status_code == 200
    emp = requests.get(f"{API}/employees/{scope['employee_id']}", headers=H, timeout=30).json()
    assert abs(float(emp.get("da") or 0) - 9999) < 1.0


def test_branch_move_employee_and_users_sync(H, scope):
    """Move test employee to another entity; verify users collection entity_id synced."""
    ents = requests.get(f"{API}/entities", headers=H, timeout=30).json()
    other = next((e for e in ents if (e.get("entity_id") or e.get("id")) != scope["entity_id"]), None)
    if not other:
        pytest.skip("no other entity")
    other_id = other.get("entity_id") or other.get("id")
    r = requests.put(f"{API}/employees/{scope['employee_id']}", headers=H, json={"entity_id": other_id}, timeout=30)
    assert r.status_code == 200, r.text
    emp = requests.get(f"{API}/employees/{scope['employee_id']}", headers=H, timeout=30).json()
    assert emp.get("entity_id") == other_id
    # users collection: fetch via admin users endpoint
    users = requests.get(f"{API}/admin/users", headers=H, timeout=30).json()
    if isinstance(users, dict):
        users = users.get("users") or users.get("data") or []
    match = [u for u in users if (u.get("email") or "").lower() == emp["email"].lower()]
    if match:
        assert match[0].get("entity_id") == other_id, f"users.entity_id NOT synced: {match[0].get('entity_id')} vs {other_id}"


def test_statement_download_has_esic_column(H, scope):
    r = requests.get(
        f"{API}/payroll/statement/download",
        headers=H,
        params={"entity_id": scope["entity_id"], "month": scope["month"], "category": "Teaching"},
        timeout=60,
    )
    assert r.status_code == 200, r.text
    assert len(r.content) > 500
    # inspect xlsx for ESIC header
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    # Row 7 contains headers per code
    headers = [ws.cell(row=7, column=c).value for c in range(1, 34)]
    assert any(h and "ESIC" in str(h) for h in headers), f"ESIC column missing: {headers}"


def test_bulk_generate_no_category_covers_all(H, scope):
    # Second attempt without category on an already-generated month should skip existing
    r = requests.post(
        f"{API}/payroll/generate-bulk",
        headers=H,
        params={"entity_id": scope["entity_id"], "month": scope["month"]},
        timeout=120,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert "skipped" in data
