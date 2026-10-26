"""Iter 99: Salary Sheet Templates (CRUD, per-employee values, XLSX generation, role gating)
+ partial-approval deduction by super_admin AND principal (final authority).
Requires: python3 /app/backend/tests/iter99_seed.py setup (run automatically by module fixture).
"""
import os, io, sys, datetime as dt
import pytest, requests
from dotenv import dotenv_values
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(__file__))
import iter99_seed as seed  # noqa: E402

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or dotenv_values("/app/frontend/.env")["REACT_APP_BACKEND_URL"]).rstrip("/")
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}


def _client(creds):
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{BASE_URL}/api/auth/login", json=creds, timeout=30)
    if r.status_code != 200:
        return None, r
    s.headers.update({"Authorization": f"Bearer {r.json().get('access_token')}"})
    return s, r


@pytest.fixture(scope="module", autouse=True)
def seeded():
    seed.setup()
    yield
    seed.cleanup()


@pytest.fixture(scope="module")
def admin():
    s, r = _client(SUPER)
    assert s, r.text
    return s


@pytest.fixture(scope="module")
def state():
    return {}


# ---------- Salary templates CRUD ----------
class TestTemplates:
    def test_meta(self, admin):
        r = admin.get(f"{BASE_URL}/api/salary-templates/meta")
        assert r.status_code == 200
        d = r.json()
        assert any(f["key"] == "basic_da" for f in d["fields"])
        assert any(b["key"] == "gross_earned" for b in d["formula_bases"])
        assert seed.APPT in d["appointment_types"]

    def test_create(self, admin, state):
        body = {"name": "TEST_Guru Sheet", "appointment_types": [seed.APPT], "description": "t",
                "heads": [
                    {"label": "Basic+DA", "bucket": "earning", "source_type": "field", "field_key": "basic_da"},
                    {"label": "Washing", "bucket": "earning", "source_type": "fixed", "default_amount": 500},
                    {"label": "ESIC", "bucket": "deduction", "source_type": "formula",
                     "formula_base": "gross_earned", "formula_percent": "3.25"},
                    {"label": "Mess", "bucket": "deduction", "source_type": "manual", "default_amount": 0},
                ]}
        r = admin.post(f"{BASE_URL}/api/salary-templates", json=body)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["template_id"].startswith("tmpl_") and len(d["heads"]) == 4
        assert [h["order"] for h in d["heads"]] == [0, 1, 2, 3]
        state["tid"] = d["template_id"]
        state["heads"] = {h["label"]: h["head_id"] for h in d["heads"]}
        lst = admin.get(f"{BASE_URL}/api/salary-templates").json()
        assert any(t["template_id"] == state["tid"] for t in lst)

    def test_create_bad_field_400(self, admin):
        r = admin.post(f"{BASE_URL}/api/salary-templates", json={
            "name": "TEST_bad", "appointment_types": ["x"],
            "heads": [{"label": "X", "source_type": "field", "field_key": "nope"}]})
        assert r.status_code == 400

    def test_update_preserves_head_ids(self, admin, state):
        t = next(t for t in admin.get(f"{BASE_URL}/api/salary-templates").json() if t["template_id"] == state["tid"])
        t["description"] = "updated"
        r = admin.put(f"{BASE_URL}/api/salary-templates/{state['tid']}", json=t)
        assert r.status_code == 200
        d = r.json()
        assert d["description"] == "updated"
        assert {h["label"]: h["head_id"] for h in d["heads"]} == state["heads"]

    def test_employees_grid(self, admin, state):
        r = admin.get(f"{BASE_URL}/api/salary-templates/{state['tid']}/employees", params={"entity_id": seed.ENT})
        assert r.status_code == 200
        d = r.json()
        ids = [e["employee_id"] for e in d["employees"]]
        assert ids == ["TESTST99A"], ids
        assert sorted(h["label"] for h in d["heads"]) == ["Mess", "Washing"]

    def test_save_values(self, admin, state):
        wid, mid = state["heads"]["Washing"], state["heads"]["Mess"]
        r = admin.put(f"{BASE_URL}/api/salary-templates/{state['tid']}/employee-values",
                      json={"values": {"TESTST99A": {wid: 1200, mid: 300, "bogus": 9}}})
        assert r.status_code == 200
        d = admin.get(f"{BASE_URL}/api/salary-templates/{state['tid']}/employees",
                      params={"entity_id": seed.ENT}).json()
        vals = d["employees"][0]["values"]
        assert vals == {wid: 1200.0, mid: 300.0}

    def test_generation_xlsx(self, admin, state):
        r = admin.get(f"{BASE_URL}/api/salary-reports/salary-statement", params={
            "entity_id": seed.ENT, "month": seed.MONTH, "employee_ids": "TESTST99A,TESTST99B"}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        wb = load_workbook(io.BytesIO(r.content))
        assert "TEST_Guru Sheet" in wb.sheetnames, wb.sheetnames
        assert "Standard" in wb.sheetnames, wb.sheetnames
        ws = wb["TEST_Guru Sheet"]
        cells = [[c for c in row] for row in ws.iter_rows(values_only=True)]
        flat = [str(c) for row in cells for c in row if c is not None]
        for lbl in ("Basic+DA", "Washing", "ESIC", "GROSS SALARY", "TOTAL DEDUCTION", "NET PAYABLE"):
            assert any(lbl.upper() in f.upper() for f in flat), f"missing {lbl}"
        row = next(r_ for r_ in cells if any(isinstance(c, str) and "TESTTmpl" in c for c in r_))
        nums = [c for c in row if isinstance(c, (int, float))]
        state["row_nums"] = nums
        # Basic+DA 15000, Washing 1200 -> gross 16200; ESIC 3.25% of payroll gross 16000 = 520; Mess 300
        assert 15000 in nums and 1200 in nums and 520 in nums and 300 in nums, nums
        assert 16200 in nums, nums
        assert 820 in nums and 15380 in nums, nums
        std = wb["Standard"]
        sflat = [str(c) for row in std.iter_rows(values_only=True) for c in row if c is not None]
        assert any("TESTStd" in f for f in sflat)
        assert not any("TESTTmpl" in f for f in sflat)

    def test_inactive_template_falls_back(self, admin, state):
        t = next(t for t in admin.get(f"{BASE_URL}/api/salary-templates").json() if t["template_id"] == state["tid"])
        t["is_active"] = False
        admin.put(f"{BASE_URL}/api/salary-templates/{state['tid']}", json=t)
        r = admin.get(f"{BASE_URL}/api/salary-reports/salary-statement", params={
            "entity_id": seed.ENT, "month": seed.MONTH, "employee_ids": "TESTST99A"}, timeout=60)
        assert r.status_code == 200
        wb = load_workbook(io.BytesIO(r.content))
        assert "TEST_Guru Sheet" not in wb.sheetnames
        t["is_active"] = True
        admin.put(f"{BASE_URL}/api/salary-templates/{state['tid']}", json=t)

    def test_role_gating(self, state):
        for email in ("test_employee_iter99@example.com", "test_principal_iter99@example.com"):
            s, r = _client({"email": email, "password": seed.PWD})
            if not s:
                pytest.skip(f"login failed for {email}: {r.status_code} {r.text[:150]}")
            assert s.get(f"{BASE_URL}/api/salary-templates").status_code == 403
            assert s.get(f"{BASE_URL}/api/salary-templates/meta").status_code == 403
            assert s.post(f"{BASE_URL}/api/salary-templates", json={"name": "TEST_x"}).status_code == 403
            assert s.delete(f"{BASE_URL}/api/salary-templates/{state['tid']}").status_code == 403
            assert s.put(f"{BASE_URL}/api/salary-templates/{state['tid']}/employee-values",
                         json={"values": {}}).status_code == 403

    def test_delete(self, admin, state):
        r = admin.delete(f"{BASE_URL}/api/salary-templates/{state['tid']}")
        assert r.status_code == 200
        assert admin.delete(f"{BASE_URL}/api/salary-templates/{state['tid']}").status_code == 404
        assert not any(t["template_id"] == state["tid"] for t in admin.get(f"{BASE_URL}/api/salary-templates").json())


# ---------- Partial approval deduction ----------
def _apply_and_partial(approver, admin, emp_id, date_s, paid):
    admin.put(f"{BASE_URL}/api/employees/{emp_id}/leave-balances", json={
        "balances": [{"leave_type": "Casual Leave", "total": 5, "employee_visible": True}], "reason": "iter99"})
    rb0 = admin.get(f"{BASE_URL}/api/leaves/balance/{emp_id}").json()
    used0 = next((float(x.get("used") or 0) for x in rb0 if x.get("leave_type") == "Casual Leave"), 0)
    r = admin.post(f"{BASE_URL}/api/leaves", json={
        "employee_id": emp_id, "leave_type": "Casual Leave", "start_date": date_s, "end_date": date_s,
        "total_days": 1, "days": 1, "entity_id": seed.ENT, "reason": "iter99 partial"})
    assert r.status_code in (200, 201), r.text[:300]
    lid = r.json().get("leave_id")
    if approver is not admin:  # jump straight to the principal (L3) level
        seed.db.leave_requests.update_one({"leave_id": lid},
                                          {"$set": {"current_approval_level": "L3", "status": "pending_l3"}})
    last, lv = None, {}
    for _ in range(4):
        last = approver.put(f"{BASE_URL}/api/leaves/{lid}/action",
                            json={"action": "approve", "paid_days": paid, "comment": "iter99"})
        if last.status_code != 200:
            print('ACTION FAIL', last.status_code, last.text[:300])
            break
        lv = next((x for x in admin.get(f"{BASE_URL}/api/leaves").json() if x.get("leave_id") == lid), {})
        if lv.get("status") == "approved":
            break
    rb = admin.get(f"{BASE_URL}/api/leaves/balance/{emp_id}").json()
    used1 = next((float(x.get("used") or 0) for x in rb if x.get("leave_type") == "Casual Leave"), 0)
    return last, lv, used1 - used0


class TestPartialApproval:
    def test_super_admin_partial(self, admin):
        last, lv, delta = _apply_and_partial(admin, admin, "TESTST99A", "2026-12-07", 0.5)
        assert last.status_code == 200, last.text[:300]
        assert lv.get("status") == "approved"
        assert abs(delta - 0.5) < 0.01, f"delta={delta} lv={ {k: lv.get(k) for k in ('paid_days','unpaid_days','lwp')} }"
        assert float(lv.get("unpaid_days") or 0) == 0.5

    def test_principal_partial(self, admin):
        s, r = _client({"email": "test_principal_iter99@example.com", "password": seed.PWD})
        if not s:
            pytest.skip(f"principal login failed {r.status_code}")
        last, lv, delta = _apply_and_partial(s, admin, "TESTST99B", "2026-12-08", 0.5)
        assert last.status_code == 200, last.text[:300]
        assert lv.get("status") == "approved", lv.get("status")
        assert abs(delta - 0.5) < 0.01, (
            f"principal partial ignored: delta={delta} paid={lv.get('paid_days')} unpaid={lv.get('unpaid_days')}")
