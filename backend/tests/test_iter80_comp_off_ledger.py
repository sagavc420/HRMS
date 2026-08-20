"""Iter 80 — Comp-off ledger reconciliation + non-comp-off regression.

Covers:
  GET  /api/comp-off/register        (reconciliation, lapsed column, sort, department, excel)
  POST /api/comp-off/resync          (rebuild ledger, drift disappears)
  GET  /api/comp-off/credits         (used_days / remaining_days / is_expired)
  GET  /api/leaves/balance/{id}      (comp-off self-heal, HR approval dialog number)
  GET  /api/me/leave-balance         (employee side parity)
  PUT  /api/employees/{id}/leave-balance  (credit comp-off with worked-on date)
  POST /api/leaves + PUT /api/leaves/{id}/action  (approve comp-off, consume credit)
  Regression: Casual Leave deduct on approve / restore on delete
"""
import os
from datetime import datetime, timedelta, timezone

import pytest
import requests
from dotenv import dotenv_values

frontend_env = dotenv_values("/app/frontend/.env")
base_url = os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")
if not base_url:
    raise RuntimeError("REACT_APP_BACKEND_URL missing")
BASE_URL = base_url.rstrip("/")
API = f"{BASE_URL}/api"

ADMIN = ("sagar.chavan@sginstitute.in", "admin123")
EMP = ("test_emp_bd_8d06f5@example.com", "empNew78!")
EMP_ID = "EMPE294D70E"
COMP_TYPE = "Compensatory Off"

TODAY = datetime.now(timezone.utc).date()


def free_date(session, offset_start=9):
    """Pick a future date with no existing leave record for the test employee."""
    r = session.get(f"{API}/leaves", params={"employee_id": EMP_ID}, timeout=60)
    data = r.json()
    rows = data if isinstance(data, list) else data.get("leaves", [])
    taken = set()
    for lv in rows:
        if lv.get("employee_id") != EMP_ID or lv.get("status") in ("rejected", "cancelled"):
            continue
        taken.add((lv.get("start_date") or "")[:10])
        taken.add((lv.get("end_date") or "")[:10])
    for i in range(offset_start, offset_start + 120):
        d = (TODAY + timedelta(days=i)).isoformat()
        if d not in taken:
            return d
    raise AssertionError("no free date found")


def _login(email, password):
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=60)
    if r.status_code != 200:
        pytest.fail(f"Login failed for {email}: {r.status_code} {r.text[:300]}")
    tok = r.json().get("access_token") or r.json().get("token")
    if not tok:
        pytest.fail(f"No token in login response: {r.text[:300]}")
    s.headers.update({"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    return s, r.json()


@pytest.fixture(scope="session")
def admin():
    s, data = _login(*ADMIN)
    return s


@pytest.fixture(scope="session")
def emp():
    s, data = _login(*EMP)
    return s, data.get("user", data)


@pytest.fixture(scope="session")
def created_leaves():
    return []


# ---------------------------------------------------------------- register
class TestCompOffRegister:
    def test_register_reconciles(self, admin):
        r = admin.get(f"{API}/comp-off/register", timeout=120)
        assert r.status_code == 200, r.text[:400]
        rows = r.json()
        assert isinstance(rows, list)
        print(f"register rows={len(rows)}")
        bad, drift = [], []
        for row in rows:
            for k in ("total_credited", "taken_days", "lapsed_days", "balance",
                      "total", "ledger_taken", "in_sync", "credits"):
                assert k in row, f"missing field {k} in {row.get('employee_id')}"
            lhs = round(row["total_credited"], 2)
            rhs = round(row["ledger_taken"] + row["lapsed_days"] + row["balance"], 2)
            if abs(lhs - rhs) > 0.011:
                bad.append((row["employee_id"], lhs, rhs, row))
            if not row["in_sync"]:
                drift.append((row["employee_id"], row["ledger_taken"], row["taken_days"]))
            # per credit fields
            for c in row["credits"]:
                for k in ("used_days", "remaining_days", "status", "expires_at", "days"):
                    assert k in c, f"credit missing {k}"
                assert c["status"] in ("active", "expiring_soon", "used", "expired"), c["status"]
                assert abs(float(c["days"]) - (c["used_days"] + c["remaining_days"])) < 0.011 or \
                    c["used_days"] > float(c["days"]), f"credit math off: {c}"
        print(f"drifted rows: {drift}")
        assert not bad, f"Credited != Taken+Lapsed+Balance for: {[b[:3] for b in bad]}"

    def test_register_sum_matches_balance_endpoint(self, admin):
        r = admin.get(f"{API}/comp-off/register", timeout=120)
        rows = [x for x in r.json() if x["total_credited"] > 0]
        assert rows, "no comp-off rows to cross-check"
        mismatches = []
        for row in rows[:8]:
            b = admin.get(f"{API}/leaves/balance/{row['employee_id']}", timeout=60)
            assert b.status_code == 200, b.text[:200]
            comp = [x for x in b.json() if "compensatory" in (x.get("leave_type") or "").lower()]
            if not comp:
                continue
            if abs(float(comp[0]["balance"]) - float(row["balance"])) > 0.011:
                mismatches.append((row["employee_id"], row["balance"], comp[0]["balance"]))
        assert not mismatches, f"register vs balance endpoint mismatch: {mismatches}"

    def test_register_filters_and_excel(self, admin):
        r1 = admin.get(f"{API}/comp-off/register", params={"sort": "employee_list"}, timeout=120)
        assert r1.status_code == 200
        r2 = admin.get(f"{API}/comp-off/register", params={"sort": "name"}, timeout=120)
        assert r2.status_code == 200
        depts = [x.get("department") for x in r1.json() if x.get("department")]
        if depts:
            r3 = admin.get(f"{API}/comp-off/register", params={"department": depts[0]}, timeout=120)
            assert r3.status_code == 200
            assert all(x.get("department") == depts[0] for x in r3.json())
        x = admin.get(f"{API}/comp-off/register", params={"format": "excel"}, timeout=120)
        assert x.status_code == 200, x.text[:200]
        assert "spreadsheet" in x.headers.get("content-type", "") or x.content[:2] == b"PK", \
            x.headers.get("content-type")
        # verify Lapsed header present in xlsx
        import io
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(x.content))
        blob = b"".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))
        assert b"Lapsed" in blob, "Lapsed column missing from Excel export"

    def test_register_forbidden_for_employee(self, emp):
        s, _ = emp
        r = s.get(f"{API}/comp-off/register", timeout=60)
        assert r.status_code == 403, f"expected 403, got {r.status_code}"


# ---------------------------------------------------------------- resync
class TestResync:
    def test_resync_single_employee(self, admin):
        r = admin.post(f"{API}/comp-off/resync", json={"employee_id": EMP_ID}, timeout=120)
        assert r.status_code == 200, r.text[:400]
        data = r.json()
        assert "results" in data and len(data["results"]) == 1, data
        res = data["results"][0]
        print("resync result:", res)
        assert abs(res["consumed"] - res["taken_per_leaves"]) < 0.011, res
        # after resync register row must be in sync
        reg = admin.get(f"{API}/comp-off/register", timeout=120).json()
        row = next((x for x in reg if x["employee_id"] == EMP_ID), None)
        assert row, f"{EMP_ID} not in register"
        assert row["in_sync"] is True, row
        assert abs(row["total_credited"] - (row["ledger_taken"] + row["lapsed_days"] + row["balance"])) < 0.011, row

    def test_resync_all_in_scope(self, admin):
        r = admin.post(f"{API}/comp-off/resync", json={}, timeout=200)
        assert r.status_code == 200, r.text[:300]
        reg = admin.get(f"{API}/comp-off/register", timeout=120).json()
        drift = [x["employee_id"] for x in reg if not x["in_sync"]]
        assert not drift, f"rows still drifted after global resync: {drift}"

    def test_resync_forbidden_for_employee(self, emp):
        s, _ = emp
        r = s.post(f"{API}/comp-off/resync", json={"employee_id": EMP_ID}, timeout=60)
        assert r.status_code == 403, r.status_code


# ---------------------------------------------------------------- credits
class TestCredits:
    def test_credits_fields_hr(self, admin):
        r = admin.get(f"{API}/comp-off/credits", params={"employee_id": EMP_ID}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        credits = r.json()
        assert credits, "no credits for test employee"
        for c in credits:
            for k in ("used_days", "remaining_days", "is_expired", "expires_at", "days"):
                assert k in c, f"missing {k}: {c}"
            assert "_id" not in c
        print("credits:", [(c["worked_on"], c["days"], c["used_days"], c["is_expired"]) for c in credits])

    def test_employee_self_credits_and_balance_parity(self, emp, admin):
        s, _ = emp
        r = s.get(f"{API}/comp-off/credits", timeout=60)
        assert r.status_code == 200, r.text[:300]
        mine = r.json()
        assert isinstance(mine, list)
        mb = s.get(f"{API}/me/leave-balance", timeout=60)
        assert mb.status_code == 200, mb.text[:300]
        emp_comp = [x for x in mb.json() if "compensatory" in (x.get("leave_type") or "").lower()]
        hr = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60)
        hr_comp = [x for x in hr.json() if "compensatory" in (x.get("leave_type") or "").lower()]
        assert emp_comp and hr_comp, f"emp={emp_comp} hr={hr_comp}"
        assert abs(float(emp_comp[0]["balance"]) - float(hr_comp[0]["balance"])) < 0.011, \
            f"employee sees {emp_comp[0]} but HR sees {hr_comp[0]}"
        # available balance = sum of remaining on non-expired credits
        live = round(sum(c["remaining_days"] for c in mine if not c["is_expired"]), 2)
        assert abs(live - float(emp_comp[0]["balance"])) < 0.011, \
            f"live credits {live} != balance {emp_comp[0]['balance']}"


# ------------------------------------------------- credit -> apply -> approve
class TestCompOffApprovalFlow:
    def test_credit_apply_approve_consumes(self, admin, emp, created_leaves):
        s, me = emp
        worked = (TODAY - timedelta(days=2)).isoformat()
        before = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
        before_comp = next((x for x in before
                            if "compensatory" in (x.get("leave_type") or "").lower()), {"balance": 0, "used": 0})
        # HR credits 1 comp-off day
        r = admin.put(f"{API}/employees/{EMP_ID}/leave-balance",
                      params={"leave_type": COMP_TYPE, "add_days": 1,
                              "comp_off_date": worked, "reason": "TEST_iter80 credit"}, timeout=60)
        assert r.status_code == 200, r.text[:400]
        after_credit = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
        ac = next(x for x in after_credit if "compensatory" in x["leave_type"].lower())
        assert abs(float(ac["balance"]) - (float(before_comp["balance"]) + 1)) < 0.011, \
            f"credit did not raise balance: before={before_comp} after={ac}"

        # employee applies for 1 day comp-off in the future (unique dates)
        start = free_date(admin, 9)
        emp_doc = admin.get(f"{API}/employees/{EMP_ID}", timeout=60).json()
        payload = {"employee_id": EMP_ID, "entity_id": emp_doc.get("entity_id"),
                   "leave_type": COMP_TYPE, "start_date": start, "end_date": start,
                   "days": 1, "reason": "TEST_iter80 comp off"}
        ap = s.post(f"{API}/leaves", json=payload, timeout=60)
        assert ap.status_code == 200, ap.text[:400]
        leave_id = ap.json()["leave_id"]
        created_leaves.append(leave_id)
        assert ap.json()["status"].startswith("pending"), ap.json()["status"]

        # HR approval dialog balance -> must be >= 1 and not insufficient
        bal = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
        comp = next(x for x in bal if "compensatory" in x["leave_type"].lower())
        print("HR approval-dialog balance:", comp)
        assert float(comp["balance"]) >= 1, f"HR sees insufficient balance: {comp}"

        # approve
        act = admin.put(f"{API}/leaves/{leave_id}/action",
                        json={"action": "approve", "comment": "TEST_iter80"}, timeout=60)
        assert act.status_code == 200, act.text[:400]
        lv = admin.get(f"{API}/leaves", params={"employee_id": EMP_ID}, timeout=60).json()
        rec = next(x for x in (lv if isinstance(lv, list) else lv.get("leaves", []))
                   if x["leave_id"] == leave_id)
        assert rec["status"] == "approved", rec["status"]

        after = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
        ac2 = next(x for x in after if "compensatory" in x["leave_type"].lower())
        assert abs(float(ac2["balance"]) - (float(ac["balance"]) - 1)) < 0.011, \
            f"balance not reduced by 1: {ac} -> {ac2}"
        assert abs(float(ac2["used"]) - (float(ac["used"]) + 1)) < 0.011, \
            f"used not increased: {ac} -> {ac2}"

        # register must still reconcile and show the credit consumed
        reg = admin.get(f"{API}/comp-off/register", timeout=120).json()
        row = next(x for x in reg if x["employee_id"] == EMP_ID)
        assert row["in_sync"], row
        assert abs(row["total_credited"] - (row["ledger_taken"] + row["lapsed_days"] + row["balance"])) < 0.011, row
        this_credit = [c for c in row["credits"] if c.get("worked_on") == worked]
        assert this_credit, f"credit for {worked} not in register: {row['credits']}"
        # FIFO: the earliest-expiring live credit is the one consumed
        consumed_credits = [c for c in row["credits"] if c["used_days"] > 0]
        assert consumed_credits, f"no credit shows used_days after approval: {row['credits']}"
        fully_used = [c for c in row["credits"] if c["status"] == "used"]
        print("consumed credits:", [(c["worked_on"], c["used_days"], c["status"]) for c in consumed_credits])
        assert fully_used, f"expected at least one 'Fully used' credit: {row['credits']}"

    def test_delete_approved_comp_off_releases(self, admin, created_leaves):
        assert created_leaves, "prior test did not create a leave"
        leave_id = created_leaves[-1]
        before = next(x for x in admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
                      if "compensatory" in x["leave_type"].lower())
        d = admin.delete(f"{API}/leaves/{leave_id}", timeout=60)
        assert d.status_code == 200, d.text[:300]
        after = next(x for x in admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
                     if "compensatory" in x["leave_type"].lower())
        assert abs(float(after["balance"]) - (float(before["balance"]) + 1)) < 0.011, \
            f"deleting approved comp-off did not release the day: {before} -> {after}"
        reg = admin.get(f"{API}/comp-off/register", timeout=120).json()
        row = next(x for x in reg if x["employee_id"] == EMP_ID)
        assert row["in_sync"], row


# ---------------------------------------------------------------- regression
class TestNonCompOffRegression:
    LT = "Casual Leave"

    def _bal(self, admin):
        b = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
        return next((x for x in b if x["leave_type"] == self.LT), None)

    def test_casual_leave_deduct_and_restore(self, admin, emp):
        s, _ = emp
        cur = self._bal(admin)
        if not cur or float(cur["balance"]) < 1:
            r = admin.put(f"{API}/employees/{EMP_ID}/leave-balance",
                          params={"leave_type": self.LT, "add_days": 2,
                                  "reason": "TEST_iter80 casual"}, timeout=60)
            assert r.status_code == 200, r.text[:300]
            cur = self._bal(admin)
        assert cur and float(cur["balance"]) >= 1, cur

        emp_doc = admin.get(f"{API}/employees/{EMP_ID}", timeout=60).json()
        start = free_date(admin, 20)
        ap = s.post(f"{API}/leaves", json={
            "employee_id": EMP_ID, "entity_id": emp_doc.get("entity_id"),
            "leave_type": self.LT, "start_date": start, "end_date": start,
            "days": 1, "reason": "TEST_iter80 casual"}, timeout=60)
        assert ap.status_code == 200, ap.text[:400]
        leave_id = ap.json()["leave_id"]

        act = admin.put(f"{API}/leaves/{leave_id}/action",
                        json={"action": "approve", "comment": "TEST_iter80"}, timeout=60)
        assert act.status_code == 200, act.text[:300]
        after = self._bal(admin)
        assert abs(float(after["used"]) - (float(cur["used"]) + 1)) < 0.011, f"{cur} -> {after}"
        assert abs(float(after["balance"]) - (float(cur["balance"]) - 1)) < 0.011, f"{cur} -> {after}"

        d = admin.delete(f"{API}/leaves/{leave_id}", timeout=60)
        assert d.status_code == 200, d.text[:300]
        restored = self._bal(admin)
        assert abs(float(restored["balance"]) - float(cur["balance"])) < 0.011, \
            f"delete did not restore casual balance: {cur} -> {restored}"
        assert abs(float(restored["used"]) - float(cur["used"])) < 0.011, f"{cur} -> {restored}"

    def test_casual_leave_reject_does_not_deduct(self, admin, emp):
        s, _ = emp
        cur = self._bal(admin)
        emp_doc = admin.get(f"{API}/employees/{EMP_ID}", timeout=60).json()
        start = free_date(admin, 60)
        ap = s.post(f"{API}/leaves", json={
            "employee_id": EMP_ID, "entity_id": emp_doc.get("entity_id"),
            "leave_type": self.LT, "start_date": start, "end_date": start,
            "days": 1, "reason": "TEST_iter80 casual reject"}, timeout=60)
        assert ap.status_code == 200, ap.text[:400]
        leave_id = ap.json()["leave_id"]
        act = admin.put(f"{API}/leaves/{leave_id}/action",
                        json={"action": "reject", "comment": "TEST_iter80 reject"}, timeout=60)
        assert act.status_code == 200, act.text[:300]
        after = self._bal(admin)
        assert abs(float(after["balance"]) - float(cur["balance"])) < 0.011, f"{cur} -> {after}"
        admin.delete(f"{API}/leaves/{leave_id}", timeout=60)
