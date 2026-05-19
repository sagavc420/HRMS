"""
Iteration 33 — Backend tests for the 4 NEW capabilities:
1. PUT /api/payroll/{payroll_id}  — RBAC + breakdown recalc + consolidated salary support
2. POST /api/payroll/generate     — consolidated salary employee
3. PUT /api/leaves/bulk-update    — HR/SA-only bulk update + route-collision check
4. POST /api/employees/bulk-correct-dates + bulk-upload DOB Indian DD-MM-YYYY parsing
"""
import io
import os
import time
import uuid
import pytest
import requests
import pandas as pd

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
SA_EMAIL = "sagar.chavan@sginstitute.in"
SA_PASS = "admin123"
RUN_TAG = uuid.uuid4().hex[:6]
PASSWORD = "Pass@123"


def login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=20)
    if r.status_code != 200:
        return None
    return r.json().get("access_token") or r.json().get("token")


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------- Module-scoped seed ----------------
@pytest.fixture(scope="module")
def ctx():
    sa = login(SA_EMAIL, SA_PASS)
    assert sa, "Super admin login failed"
    h = auth(sa)

    # Pick (or create) an entity
    ents = requests.get(f"{BASE_URL}/api/entities", headers=h, timeout=20).json()
    entity_id = ents[0]["entity_id"] if ents else None
    if not entity_id:
        r = requests.post(f"{BASE_URL}/api/entities", headers=h,
                          json={"name": f"TEST_E_{RUN_TAG}", "code": f"TE{RUN_TAG}", "type": "institute"},
                          timeout=20)
        entity_id = r.json()["entity_id"]

    created_users = []
    created_emp_ids = []
    created_payroll_ids = []
    created_leave_ids = []

    def mk_user(role, label):
        email = f"test_{label}_{RUN_TAG}@example.com"
        body = {"email": email, "password": PASSWORD, "name": f"Test {label}",
                "role": role, "entity_id": entity_id}
        r = requests.post(f"{BASE_URL}/api/admin/create-user", headers=h, json=body, timeout=20)
        assert r.status_code in (200, 201), f"user create {role}: {r.status_code} {r.text}"
        created_users.append(email)
        tok = login(email, PASSWORD)
        assert tok, f"login {role} failed"
        return tok

    hr_tok = mk_user("hr", "hr")
    fin_tok = mk_user("finance", "fin")
    emp_tok = mk_user("employee", "emp")

    # Create 2 employees: 1 breakdown, 1 consolidated
    def mk_emp(label, salary_type="breakdown", consolidated_salary=0):
        body = {
            "entity_id": entity_id,
            "first_name": "T", "last_name": label,
            "email": f"test_emp_{label}_{RUN_TAG}@example.com",
            "phone": "9999999999", "gender": "Male",
            "date_of_birth": "1990-01-15",
            "category": "Assistant Professor",
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "date_of_joining": "2024-01-01",
            "appointment_type": "Permanent",
            "salary_type": salary_type,
            "consolidated_salary": consolidated_salary,
            "basic_salary": 50000 if salary_type == "breakdown" else 0,
            "da": 10000 if salary_type == "breakdown" else 0,
            "hra": 8000 if salary_type == "breakdown" else 0,
            "ta": 2000 if salary_type == "breakdown" else 0,
        }
        r = requests.post(f"{BASE_URL}/api/employees", headers=h, json=body, timeout=20)
        assert r.status_code in (200, 201), f"emp create: {r.status_code} {r.text}"
        d = r.json()
        created_emp_ids.append(d["employee_id"])
        return d

    emp_breakdown = mk_emp("BD", "breakdown")
    emp_consolidated = mk_emp("CONS", "consolidated", 60000)

    state = {
        "sa_token": sa, "hr_token": hr_tok, "fin_token": fin_tok, "emp_token": emp_tok,
        "entity_id": entity_id,
        "emp_breakdown": emp_breakdown, "emp_consolidated": emp_consolidated,
        "created_users": created_users, "created_emp_ids": created_emp_ids,
        "created_payroll_ids": created_payroll_ids, "created_leave_ids": created_leave_ids,
    }
    yield state

    # ---------- Teardown ----------
    for lid in created_leave_ids:
        try:
            requests.delete(f"{BASE_URL}/api/leaves/{lid}", headers=h, timeout=10)
        except Exception:
            pass
    for pid in created_payroll_ids:
        try:
            requests.delete(f"{BASE_URL}/api/payroll/{pid}", headers=h, timeout=10)
        except Exception:
            pass
    for eid in created_emp_ids:
        try:
            requests.delete(f"{BASE_URL}/api/employees/{eid}", headers=h, timeout=10)
        except Exception:
            pass
    for ue in created_users:
        try:
            ul = requests.get(f"{BASE_URL}/api/users", headers=h, timeout=10).json()
            for u in ul:
                if u.get("email") == ue:
                    requests.delete(f"{BASE_URL}/api/users/{u['user_id']}", headers=h, timeout=10)
        except Exception:
            pass


# ============================================================
# 1) PAYROLL — generate for breakdown employee so we have a record
# ============================================================
def _ensure_payroll(ctx, emp, month="2026-01"):
    sa_h = auth(ctx["sa_token"])
    r = requests.post(f"{BASE_URL}/api/payroll/generate",
                      json={"employee_id": emp["employee_id"], "entity_id": ctx["entity_id"], "month": month},
                      headers=sa_h, timeout=30)
    assert r.status_code in (200, 201), f"payroll generate: {r.status_code} {r.text}"
    pr = r.json()
    if isinstance(pr, dict) and "payroll_id" in pr:
        return pr
    # Fallback: query list
    rl = requests.get(f"{BASE_URL}/api/payroll", headers=sa_h,
                      params={"employee_id": emp["employee_id"], "month": month}, timeout=20)
    items = rl.json()
    assert items, "No payroll record returned"
    return items[0]


class TestPayrollEdit:
    """PUT /api/payroll/{payroll_id} — RBAC + recalc + consolidated"""

    def test_generate_breakdown_payroll(self, ctx):
        pr = _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        ctx["created_payroll_ids"].append(pr["payroll_id"])
        ctx["_pr_breakdown"] = pr
        assert pr["gross_salary"] > 0
        assert pr.get("salary_type", "breakdown") == "breakdown"

    def test_generate_consolidated_payroll(self, ctx):
        pr = _ensure_payroll(ctx, ctx["emp_consolidated"], "2026-01")
        ctx["created_payroll_ids"].append(pr["payroll_id"])
        ctx["_pr_consolidated"] = pr
        # Consolidated payroll: basic=0, gross=consolidated, deductions=0, net=consolidated
        assert pr.get("salary_type") == "consolidated", f"salary_type={pr.get('salary_type')}"
        assert pr.get("basic_salary", 0) == 0
        assert pr.get("gross_salary") == 60000, f"gross={pr.get('gross_salary')}"
        assert pr.get("total_deductions", 0) == 0
        assert pr.get("net_salary") == 60000, f"net={pr.get('net_salary')}"

    def test_hr_cannot_edit_payroll(self, ctx):
        pr = ctx.get("_pr_breakdown") or _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        r = requests.put(f"{BASE_URL}/api/payroll/{pr['payroll_id']}",
                         headers=auth(ctx["hr_token"]), json={"basic_salary": 99999}, timeout=20)
        assert r.status_code == 403, f"HR should be 403 got {r.status_code} {r.text}"

    def test_employee_cannot_edit_payroll(self, ctx):
        pr = ctx.get("_pr_breakdown") or _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        r = requests.put(f"{BASE_URL}/api/payroll/{pr['payroll_id']}",
                         headers=auth(ctx["emp_token"]), json={"basic_salary": 99999}, timeout=20)
        assert r.status_code == 403

    def test_finance_can_edit_payroll_with_recalc(self, ctx):
        pr = ctx.get("_pr_breakdown") or _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        # Change basic+da+hra, expect gross/net to recalc
        body = {"basic_salary": 60000, "da": 12000, "hra": 9000, "ta": 1000, "other_allowances": 0,
                "tds": 0, "other_deductions": 0, "late_penalty": 0}
        r = requests.put(f"{BASE_URL}/api/payroll/{pr['payroll_id']}",
                         headers=auth(ctx["fin_token"]), json=body, timeout=20)
        assert r.status_code == 200, f"finance edit failed: {r.status_code} {r.text}"
        upd = r.json()
        # Gross = 82000 (basic+da+hra+ta+other_allowances)
        assert upd["gross_salary"] == 82000.0, f"gross={upd['gross_salary']}"
        # net = gross - total_deductions invariant
        assert upd["net_salary"] == round(upd["gross_salary"] - upd["total_deductions"], 2)
        # basic_salary persisted
        assert upd["basic_salary"] == 60000.0

    def test_sa_set_consolidated_via_put(self, ctx):
        """Switch a breakdown payroll to consolidated via PUT — should zero out statutory parts."""
        pr = ctx.get("_pr_breakdown") or _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        body = {"salary_type": "consolidated", "consolidated_salary": 55000,
                "other_deductions": 2000, "tds": 0}
        r = requests.put(f"{BASE_URL}/api/payroll/{pr['payroll_id']}",
                         headers=auth(ctx["sa_token"]), json=body, timeout=20)
        assert r.status_code == 200, r.text
        upd = r.json()
        assert upd["salary_type"] == "consolidated"
        assert upd["gross_salary"] == 55000
        assert upd["basic_salary"] == 0
        assert upd["pf"] == 0
        assert upd["esi"] == 0
        assert upd["net_salary"] == 53000  # 55000 - 2000 other_deductions

    def test_get_payroll_after_edit_persists(self, ctx):
        pr = ctx.get("_pr_breakdown") or _ensure_payroll(ctx, ctx["emp_breakdown"], "2026-01")
        r = requests.get(f"{BASE_URL}/api/payroll", headers=auth(ctx["sa_token"]),
                         params={"employee_id": ctx["emp_breakdown"]["employee_id"]}, timeout=20)
        assert r.status_code == 200
        items = [p for p in r.json() if p["payroll_id"] == pr["payroll_id"]]
        assert items, "payroll missing after edit"
        assert items[0]["salary_type"] == "consolidated"
        assert items[0]["net_salary"] == 53000


# ============================================================
# 2) LEAVES — bulk update + single update
# ============================================================
def _create_leave(ctx, emp, lt="Casual Leave", start="2026-03-01", end="2026-03-02"):
    sa_h = auth(ctx["sa_token"])
    body = {
        "employee_id": emp["employee_id"], "entity_id": ctx["entity_id"],
        "leave_type": lt, "start_date": start, "end_date": end,
        "reason": "iter33 test", "days": 2
    }
    r = requests.post(f"{BASE_URL}/api/leaves", headers=sa_h, json=body, timeout=20)
    assert r.status_code in (200, 201), f"leave create failed: {r.status_code} {r.text}"
    d = r.json()
    ctx["created_leave_ids"].append(d["leave_id"])
    return d


class TestLeavesBulkUpdate:
    def test_create_leaves_for_bulk(self, ctx):
        l1 = _create_leave(ctx, ctx["emp_breakdown"], "Casual Leave", "2026-03-01", "2026-03-02")
        l2 = _create_leave(ctx, ctx["emp_consolidated"], "Casual Leave", "2026-03-03", "2026-03-04")
        ctx["_bulk_leaves"] = [l1, l2]
        assert l1["leave_id"] and l2["leave_id"]

    def test_route_no_collision_bulk_update_not_treated_as_id(self, ctx):
        """Verify /leaves/bulk-update is its own route (would otherwise be parsed as leave_id='bulk-update')."""
        r = requests.put(f"{BASE_URL}/api/leaves/bulk-update",
                         headers=auth(ctx["sa_token"]),
                         json={"leave_ids": [], "updates": {"status": "approved"}}, timeout=20)
        # Empty list => 400, but NOT 404. Critically: collision would yield 404 "leave not found".
        assert r.status_code == 400, f"bulk-update collision check failed (got {r.status_code} {r.text})"

    def test_employee_cannot_bulk_update(self, ctx):
        lvs = ctx.get("_bulk_leaves") or []
        r = requests.put(f"{BASE_URL}/api/leaves/bulk-update",
                         headers=auth(ctx["emp_token"]),
                         json={"leave_ids": [l["leave_id"] for l in lvs],
                               "updates": {"status": "approved"}}, timeout=20)
        assert r.status_code == 403

    def test_hr_can_bulk_update(self, ctx):
        lvs = ctx["_bulk_leaves"]
        ids = [l["leave_id"] for l in lvs]
        r = requests.put(f"{BASE_URL}/api/leaves/bulk-update",
                         headers=auth(ctx["hr_token"]),
                         json={"leave_ids": ids,
                               "updates": {"status": "approved", "leave_type": "Earned Leave"}}, timeout=20)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["modified"] == 2, f"expected 2 modified, got {d}"
        # Verify persistence
        all_l = requests.get(f"{BASE_URL}/api/leaves", headers=auth(ctx["sa_token"]), timeout=20).json()
        updated = [l for l in all_l if l["leave_id"] in ids]
        assert all(l["status"] == "approved" and l["leave_type"] == "Earned Leave" for l in updated), updated

    def test_hr_can_single_update_leave(self, ctx):
        lvs = ctx["_bulk_leaves"]
        lid = lvs[0]["leave_id"]
        r = requests.put(f"{BASE_URL}/api/leaves/{lid}",
                         headers=auth(ctx["hr_token"]),
                         json={"status": "rejected", "leave_type": "Casual Leave",
                               "start_date": "2026-03-05", "end_date": "2026-03-06"}, timeout=20)
        assert r.status_code == 200, r.text
        upd = r.json()
        assert upd["status"] == "rejected"
        assert upd["leave_type"] == "Casual Leave"
        assert upd["start_date"] == "2026-03-05"

    def test_bulk_update_missing_fields_400(self, ctx):
        r = requests.put(f"{BASE_URL}/api/leaves/bulk-update",
                         headers=auth(ctx["hr_token"]),
                         json={"leave_ids": ["fake-id"], "updates": {}}, timeout=20)
        assert r.status_code == 400


# ============================================================
# 3) BULK-CORRECT-DATES + BULK-UPLOAD DOB parsing
# ============================================================
def _xlsx_bytes(df, sheet="Sheet1"):
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name=sheet)
    buf.seek(0)
    return buf.read()


class TestDobParsing:

    def test_bulk_correct_dates_indian_format(self, ctx):
        emp = ctx["emp_breakdown"]
        df = pd.DataFrame({
            "email": [emp["email"]],
            "date_of_birth": ["15-08-1988"],  # Indian DD-MM-YYYY
        })
        files = {"file": ("dob.xlsx", _xlsx_bytes(df),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        r = requests.post(f"{BASE_URL}/api/employees/bulk-correct-dates",
                          headers=auth(ctx["sa_token"]), files=files, timeout=30)
        assert r.status_code == 200, f"{r.status_code} {r.text}"
        data = r.json()
        assert data["updated"] == 1, data

        # Verify persistence -> ISO YYYY-MM-DD
        rg = requests.get(f"{BASE_URL}/api/employees/{emp['employee_id']}",
                          headers=auth(ctx["sa_token"]), timeout=20)
        assert rg.status_code == 200
        dob = rg.json()["date_of_birth"]
        assert str(dob).startswith("1988-08-15"), f"expected 1988-08-15 got {dob}"

    def test_bulk_correct_dates_employee_not_found(self, ctx):
        df = pd.DataFrame({
            "email": [f"no_such_user_{RUN_TAG}@example.com"],
            "date_of_birth": ["10-01-1990"],
        })
        files = {"file": ("dob.xlsx", _xlsx_bytes(df),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        r = requests.post(f"{BASE_URL}/api/employees/bulk-correct-dates",
                          headers=auth(ctx["sa_token"]), files=files, timeout=30)
        assert r.status_code == 200
        d = r.json()
        assert d["updated"] == 0 and len(d["errors"]) == 1

    def test_bulk_correct_dates_rbac_employee_denied(self, ctx):
        df = pd.DataFrame({"email": [ctx["emp_breakdown"]["email"]],
                           "date_of_birth": ["01-01-1990"]})
        files = {"file": ("dob.xlsx", _xlsx_bytes(df),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        r = requests.post(f"{BASE_URL}/api/employees/bulk-correct-dates",
                          headers=auth(ctx["emp_token"]), files=files, timeout=30)
        assert r.status_code == 403

    def test_bulk_upload_employees_parses_indian_dob(self, ctx):
        """Bulk-upload with Indian DD-MM-YYYY DOB — must be parsed to ISO."""
        email = f"bulk_new_{RUN_TAG}@example.com"
        df = pd.DataFrame({
            "first_name": ["Bulk"], "last_name": ["Test"], "email": [email],
            "phone": ["9000000000"], "gender": ["Male"],
            "date_of_birth": ["25-12-1985"],     # Indian DD-MM-YYYY
            "category": ["Assistant Professor"],
            "department": ["Computer Science"],
            "designation": ["Assistant Professor"],
            "date_of_joining": ["10-06-2024"],   # Indian DD-MM-YYYY
            "appointment_type": ["Permanent"],
            "salary_type": ["breakdown"], "consolidated_salary": [0],
            "basic_salary": [50000], "gross_salary": [80000], "da": [10000],
            "hra": [8000], "agp": [0], "cla": [0], "other_allowance": [0],
            "provident_fund": [6000], "profession_tax": [200], "bus": [0],
            "accommodation": [0], "tds": [0], "localmart": [0], "other": [0],
            "highest_qualification": ["M.Tech"], "experience_years": [3],
            "address": ["addr"], "bank_name": ["SBI"], "bank_account": ["1"], "ifsc_code": ["SBIN0001"],
        })
        files = {"file": ("emps.xlsx", _xlsx_bytes(df, sheet="Employees"),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        r = requests.post(f"{BASE_URL}/api/employees/bulk-upload",
                          params={"entity_id": ctx["entity_id"]},
                          headers=auth(ctx["sa_token"]), files=files, timeout=60)
        assert r.status_code == 200, f"{r.status_code} {r.text}"
        rb = r.json()
        assert len(rb.get("errors", [])) == 0, f"bulk-upload errors: {rb['errors']}"
        # Verify DOB persisted as ISO
        lst = requests.get(f"{BASE_URL}/api/employees", headers=auth(ctx["sa_token"]),
                           timeout=20).json()
        new_emp = next((e for e in lst if e.get("email") == email), None)
        assert new_emp, f"new employee not found in list (email={email})"
        ctx["created_emp_ids"].append(new_emp["employee_id"])
        assert str(new_emp["date_of_birth"]).startswith("1985-12-25"), f"dob={new_emp['date_of_birth']}"
        assert str(new_emp["date_of_joining"]).startswith("2024-06-10"), f"doj={new_emp['date_of_joining']}"
