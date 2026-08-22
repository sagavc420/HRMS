"""Iter 82 — Leave balance ledger + balance-audit/fix endpoints.

Covers:
  * adjust_leave_balance via approval / PUT edit / bulk-update / delete paths
  * auto-creation of a missing balance row, case-insensitive leave-type matching
  * total_days-only records
  * GET  /api/leaves/balances/audit  numbers correctness + unconfigured list
  * POST /api/leaves/balances/audit/fix  correctness + idempotency
  * permission boundaries (employee / hod -> 403)
  * comp-off never written directly into leave_balances
"""
import os
import uuid
from datetime import datetime, timezone

import pytest
import requests
from dotenv import dotenv_values
from pymongo import MongoClient

fe = dotenv_values("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or fe.get("REACT_APP_BACKEND_URL")).rstrip("/")
be = dotenv_values("/app/backend/.env")

ENTITY = "entity_a1b1dc51"
POLICY = "pol_bcc8111a34"          # Teaching Staff Policy, Casual Leave quota 15
SUF = uuid.uuid4().hex[:6]
EMP_A = f"TESTQA_A_{SUF}"
EMP_B = f"TESTQA_B_{SUF}"
YEAR = "2026"

CREDS = {
    "super_admin": ("sagar.chavan@sginstitute.in", "admin123"),
    "hr": ("hr.multi@sginstitute.in", "hr123"),
    "hod": ("hod.cse@sginstitute.in", "hod123"),
    "employee": ("test_emp_bd_8d06f5@example.com", "empNew78!"),
}


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def mongo():
    client = MongoClient(be["MONGO_URL"])
    yield client[be["DB_NAME"]]
    client.close()


def _login(role):
    email, pwd = CREDS[role]
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": pwd}, timeout=60)
    if r.status_code != 200:
        pytest.fail(f"login failed for {role}: {r.status_code} {r.text[:300]}")
    data = r.json()
    token = data.get("token") or data.get("access_token")
    assert token, f"no token in login response for {role}: {list(data)}"
    return token


@pytest.fixture(scope="module")
def tokens():
    return {role: _login(role) for role in CREDS}


@pytest.fixture(scope="module")
def sa(tokens):
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {tokens['super_admin']}", "Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module", autouse=True)
def seed(mongo, tokens):
    """Two throw-away employees in entity_a1b1dc51. EMP_A has the policy + a
    Casual Leave balance row (total 10). EMP_B has the policy but NO balance rows."""
    for eid, first in ((EMP_A, "QaAudit"), (EMP_B, "QaNoRow")):
        mongo.employees.insert_one({
            "employee_id": eid, "first_name": first, "last_name": f"Test{SUF}",
            "email": f"{eid.lower()}@example.test", "entity_id": ENTITY,
            "department": "CSE", "designation": "Tester", "is_active": True,
            "leave_policy_id": POLICY, "date_of_joining": "2024-01-01",
        })
    mongo.leave_balances.insert_one({"employee_id": EMP_A, "leave_type": "Casual Leave",
                                     "total": 10, "used": 0, "balance": 10, "year": int(YEAR)})
    yield
    mongo.employees.delete_many({"employee_id": {"$in": [EMP_A, EMP_B]}})
    mongo.leave_balances.delete_many({"employee_id": {"$in": [EMP_A, EMP_B]}})
    mongo.leave_requests.delete_many({"employee_id": {"$in": [EMP_A, EMP_B]}})
    mongo.comp_off_credits.delete_many({"employee_id": {"$in": [EMP_A, EMP_B]}})


# ---------------------------------------------------------------- helpers
def mk_leave(mongo, emp, leave_type, *, days=None, total_days=None, status="pending",
             level="L1", start="2026-05-04", end=None, paid_days=None):
    lid = f"lv_qa_{uuid.uuid4().hex[:10]}"
    doc = {"leave_id": lid, "employee_id": emp, "entity_id": ENTITY,
           "employee_name": "QA Test", "leave_type": leave_type,
           "start_date": start, "end_date": end or start, "reason": "TEST_qa",
           "status": status, "current_approval_level": level,
           "created_at": datetime.now(timezone.utc).isoformat()}
    if days is not None:
        doc["days"] = days
    if total_days is not None:
        doc["total_days"] = total_days
    if paid_days is not None:
        doc["paid_days"] = paid_days
    mongo.leave_requests.insert_one(doc)
    return lid


def bal(mongo, emp, leave_type):
    return mongo.leave_balances.find_one({"employee_id": emp, "leave_type": leave_type}, {"_id": 0})


def approve(sa, lid, paid_days=None):
    body = {"action": "approve", "comment": "qa"}
    if paid_days is not None:
        body["paid_days"] = paid_days
    return sa.put(f"{BASE_URL}/api/leaves/{lid}/action", json=body, timeout=60)


# ---------------------------------------------------------------- approval path
class TestApprovalDeduction:
    def test_approval_deducts_from_existing_row(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=2)
        r = approve(sa, lid)
        assert r.status_code == 200, r.text[:300]
        b = bal(mongo, EMP_A, "Casual Leave")
        assert b["used"] == 2, b
        assert b["balance"] == 8, b
        assert b["total"] == 10

    def test_case_insensitive_type_match_no_duplicate_row(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "casual leave", days=1)
        assert approve(sa, lid).status_code == 200
        rows = list(mongo.leave_balances.find({"employee_id": EMP_A}, {"_id": 0}))
        assert len(rows) == 1, f"duplicate balance row created: {rows}"
        assert rows[0]["used"] == 3 and rows[0]["balance"] == 7, rows

    def test_partial_approval_deducts_only_paid_days(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=3, start="2026-05-11", end="2026-05-13")
        assert approve(sa, lid, paid_days=1.5).status_code == 200
        b = bal(mongo, EMP_A, "Casual Leave")
        assert b["used"] == 4.5, b
        assert b["balance"] == 5.5, b
        lv = mongo.leave_requests.find_one({"leave_id": lid}, {"_id": 0})
        assert lv["paid_days"] == 1.5 and lv["unpaid_days"] == 1.5

    def test_missing_balance_row_is_auto_created(self, mongo, sa):
        assert bal(mongo, EMP_B, "Medical Leave") is None
        lid = mk_leave(mongo, EMP_B, "Medical Leave", days=2)
        assert approve(sa, lid).status_code == 200
        b = bal(mongo, EMP_B, "Medical Leave")
        assert b is not None, "CORE BUG: approval lost — no balance row created"
        assert b["used"] == 2, b
        assert b.get("auto_created") is True, b
        # total came from the leave policy quota (Medical Leave = 10)
        assert b["total"] == 10 and b["balance"] == 8, b

    def test_total_days_only_record_deducts_correct_days(self, mongo, sa):
        """A record carrying only total_days (no 'days') must still deduct."""
        lid = mk_leave(mongo, EMP_B, "Earned Leave", total_days=3,
                       start="2026-06-01", end="2026-06-03")
        assert approve(sa, lid).status_code == 200
        b = bal(mongo, EMP_B, "Earned Leave")
        assert b is not None, "no balance row created for total_days-only leave"
        assert b["used"] == 3, f"expected 3 days deducted, got {b}"

    def test_comp_off_not_written_directly_to_leave_balances(self, mongo, sa):
        mongo.comp_off_credits.insert_one({
            "credit_id": f"co_qa_{SUF}", "employee_id": EMP_A, "leave_type": "Compensatory Off",
            "days": 2, "days_used": 0, "status": "active", "is_active": True,
            "credited_on": "2026-04-01", "expires_on": "2026-12-31",
            "created_at": datetime.now(timezone.utc).isoformat()})
        lid = mk_leave(mongo, EMP_A, "Compensatory Off", days=1, start="2026-04-10")
        assert approve(sa, lid).status_code == 200
        row = bal(mongo, EMP_A, "Compensatory Off")
        # A mirror row IS written, but only by helpers/comp_off.sync (ledger-derived).
        # It must NOT be a direct adjust_leave_balance write (which flags auto_created).
        assert row is not None and row.get("comp_off_synced_at"), row
        assert not row.get("auto_created"), "comp-off row written directly by adjust_leave_balance"
        assert row["used"] == 1 and row["total"] == 2 and row["balance"] == 1, row
        credit = mongo.comp_off_credits.find_one({"credit_id": f"co_qa_{SUF}"}, {"_id": 0})
        assert float(credit.get("consumed") or 0) == 1, credit


# ---------------------------------------------------------------- HR edit path
class TestHrEditBalances:
    def test_approved_to_rejected_restores(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=2, status="approved", start="2026-07-01")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        # register the deduction the way an approval would have
        mongo.leave_balances.update_one({"employee_id": EMP_A, "leave_type": "Casual Leave"},
                                        {"$set": {"used": before + 2, "balance": 10 - (before + 2)}})
        r = sa.put(f"{BASE_URL}/api/leaves/{lid}", json={"status": "rejected"}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before

    def test_pending_to_approved_consumes(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=1, status="pending", start="2026-07-05")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        r = sa.put(f"{BASE_URL}/api/leaves/{lid}", json={"status": "approved"}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before + 1

    def test_day_count_change_on_approved_adjusts_by_difference(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=1, status="approved", start="2026-07-08")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        r = sa.put(f"{BASE_URL}/api/leaves/{lid}", json={"days": 3}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before + 2

    def test_type_change_on_approved_moves_days(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=2, status="approved", start="2026-07-15")
        cl_before = bal(mongo, EMP_A, "Casual Leave")["used"]
        r = sa.put(f"{BASE_URL}/api/leaves/{lid}", json={"leave_type": "Medical Leave"}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == cl_before - 2
        ml = bal(mongo, EMP_A, "Medical Leave")
        assert ml is not None and ml["used"] == 2, ml


# ---------------------------------------------------------------- bulk update
class TestBulkUpdate:
    def test_reapproving_already_approved_does_not_double_deduct(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=2, status="approved", start="2026-08-01")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        r = sa.put(f"{BASE_URL}/api/leaves/bulk-update",
                   json={"leave_ids": [lid], "updates": {"status": "approved"}}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before, "double deduction on bulk re-approve"

    def test_bulk_non_approved_status_restores(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=2, status="approved", start="2026-08-05")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        mongo.leave_balances.update_one({"employee_id": EMP_A, "leave_type": "Casual Leave"},
                                        {"$set": {"used": before + 2}})
        r = sa.put(f"{BASE_URL}/api/leaves/bulk-update",
                   json={"leave_ids": [lid], "updates": {"status": "pending"}}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before

    def test_bulk_approve_pending_deducts(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=1, status="pending", start="2026-08-09")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        r = sa.put(f"{BASE_URL}/api/leaves/bulk-update",
                   json={"leave_ids": [lid], "updates": {"status": "approved"}}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before + 1


# ---------------------------------------------------------------- deletes
class TestDeleteRestores:
    def test_delete_approved_restores_paid_days_only(self, mongo, sa):
        lid = mk_leave(mongo, EMP_A, "Casual Leave", days=3, paid_days=1.5,
                       status="approved", start="2026-09-01", end="2026-09-03")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        mongo.leave_balances.update_one({"employee_id": EMP_A, "leave_type": "Casual Leave"},
                                        {"$set": {"used": before + 1.5}})
        r = sa.delete(f"{BASE_URL}/api/leaves/{lid}", timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before, "over/under-restored on delete"
        assert mongo.leave_requests.find_one({"leave_id": lid}) is None

    def test_bulk_delete_restores(self, mongo, sa):
        l1 = mk_leave(mongo, EMP_A, "Casual Leave", days=2, status="approved", start="2026-09-10")
        l2 = mk_leave(mongo, EMP_A, "Casual Leave", days=1, status="pending", start="2026-09-14")
        before = bal(mongo, EMP_A, "Casual Leave")["used"]
        mongo.leave_balances.update_one({"employee_id": EMP_A, "leave_type": "Casual Leave"},
                                        {"$set": {"used": before + 2}})
        r = sa.post(f"{BASE_URL}/api/leaves/bulk-delete", json={"leave_ids": [l1, l2]}, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert bal(mongo, EMP_A, "Casual Leave")["used"] == before, "pending leave should not restore days"


# ---------------------------------------------------------------- audit + fix
class TestAuditAndFix:
    def test_audit_reports_correct_numbers(self, mongo, sa):
        """Known data: quota 10, approved 4.5 days, `used` corrupted to 9 in Mongo."""
        mongo.leave_requests.delete_many({"employee_id": EMP_A})
        mongo.leave_balances.delete_many({"employee_id": EMP_A})
        mongo.leave_balances.insert_one({"employee_id": EMP_A, "leave_type": "Casual Leave",
                                         "total": 10, "used": 9, "balance": 1})
        for d, s in ((2, "2026-03-02"), (2, "2026-03-09"), (0.5, "2026-03-16")):
            mk_leave(mongo, EMP_A, "Casual Leave", days=d, status="approved", start=s)
        r = sa.get(f"{BASE_URL}/api/leaves/balances/audit",
                   params={"year": YEAR, "employee_id": EMP_A}, timeout=90)
        assert r.status_code == 200, r.text[:300]
        data = r.json()
        rows = [x for x in data["rows"] if x["employee_id"] == EMP_A]
        assert len(rows) == 1, rows
        row = rows[0]
        assert row["actual_used"] == 4.5, row
        assert row["recorded_used"] == 9, row
        assert row["expected_balance"] == 5.5, row
        assert row["recorded_balance"] == 1, row
        assert row["used_diff"] == -4.5, row
        assert row["comp_off"] is False
        assert "summary" in data and data["summary"]["year"] == YEAR

    def test_audit_flags_missing_balance_record(self, mongo, sa):
        mk_leave(mongo, EMP_B, "Study Leave", days=2, status="approved", start="2026-03-20")
        mongo.leave_balances.delete_many({"employee_id": EMP_B, "leave_type": "Study Leave"})
        r = sa.get(f"{BASE_URL}/api/leaves/balances/audit",
                   params={"year": YEAR, "employee_id": EMP_B}, timeout=90)
        assert r.status_code == 200, r.text[:300]
        rows = [x for x in r.json()["rows"] if x["leave_type"].lower() == "study leave"]
        assert rows and rows[0]["issue"].startswith("no balance"), r.json()["rows"]
        assert rows[0]["actual_used"] == 2

    def test_audit_unconfigured_list_present(self, sa):
        r = sa.get(f"{BASE_URL}/api/leaves/balances/audit",
                   params={"year": "all", "entity_id": ENTITY}, timeout=120)
        assert r.status_code == 200, r.text[:300]
        data = r.json()
        assert isinstance(data.get("unconfigured"), list)
        assert data["summary"]["unconfigured"] == len(data["unconfigured"])
        for u in data["unconfigured"]:
            assert not (u["has_policy"] and u["has_balance_rows"])

    def test_fix_corrects_and_is_idempotent(self, sa, mongo):
        r1 = sa.post(f"{BASE_URL}/api/leaves/balances/audit/fix",
                     json={"year": YEAR, "entity_id": ENTITY, "employee_ids": [EMP_A, EMP_B]}, timeout=120)
        assert r1.status_code == 200, r1.text[:300]
        assert r1.json()["fixed"] >= 1, r1.json()
        b = bal(mongo, EMP_A, "Casual Leave")
        assert b["used"] == 4.5 and b["balance"] == 5.5 and b["total"] == 10, b
        # re-audit -> no mismatch for these employees
        r2 = sa.get(f"{BASE_URL}/api/leaves/balances/audit",
                    params={"year": YEAR, "employee_id": EMP_A}, timeout=90)
        assert [x for x in r2.json()["rows"] if x["employee_id"] == EMP_A] == []
        # second fix run must not change anything
        snapshot = bal(mongo, EMP_A, "Casual Leave")
        sa.post(f"{BASE_URL}/api/leaves/balances/audit/fix",
                json={"year": YEAR, "entity_id": ENTITY, "employee_ids": [EMP_A, EMP_B]}, timeout=120)
        again = bal(mongo, EMP_A, "Casual Leave")
        assert (again["used"], again["balance"], again["total"]) == \
               (snapshot["used"], snapshot["balance"], snapshot["total"])

    def test_fix_skips_comp_off_rows(self, sa, mongo):
        mongo.leave_balances.insert_one({"employee_id": EMP_A, "leave_type": "Compensatory Off",
                                         "total": 5, "used": 4, "balance": 5})
        r = sa.post(f"{BASE_URL}/api/leaves/balances/audit/fix",
                    json={"year": YEAR, "entity_id": ENTITY, "employee_ids": [EMP_A]}, timeout=120)
        assert r.status_code == 200, r.text[:300]
        assert r.json()["skipped_comp_off"] >= 1, r.json()
        co = bal(mongo, EMP_A, "Compensatory Off")
        assert co["used"] == 4 and co["balance"] == 5, "comp-off row must be left untouched"
        mongo.leave_balances.delete_many({"employee_id": EMP_A, "leave_type": "Compensatory Off"})


# ---------------------------------------------------------------- permissions
class TestPermissions:
    @pytest.mark.parametrize("role", ["employee", "hod"])
    def test_audit_forbidden(self, tokens, role):
        r = requests.get(f"{BASE_URL}/api/leaves/balances/audit",
                         headers={"Authorization": f"Bearer {tokens[role]}"},
                         params={"year": YEAR}, timeout=60)
        assert r.status_code == 403, f"{role} got {r.status_code}"

    @pytest.mark.parametrize("role", ["employee", "hod"])
    def test_fix_forbidden(self, tokens, role):
        r = requests.post(f"{BASE_URL}/api/leaves/balances/audit/fix",
                          headers={"Authorization": f"Bearer {tokens[role]}"},
                          json={"year": YEAR}, timeout=60)
        assert r.status_code == 403, f"{role} got {r.status_code}"

    def test_hr_can_audit(self, tokens):
        r = requests.get(f"{BASE_URL}/api/leaves/balances/audit",
                         headers={"Authorization": f"Bearer {tokens['hr']}"},
                         params={"year": YEAR}, timeout=120)
        assert r.status_code == 200, r.text[:300]
        assert "rows" in r.json()

    def test_unauthenticated_rejected(self):
        r = requests.get(f"{BASE_URL}/api/leaves/balances/audit", timeout=60)
        assert r.status_code in (401, 403), r.status_code


# ---------------------------------------------------------------- regression
class TestRegression:
    def test_recalculate_tool_still_works(self, sa):
        r = sa.post(f"{BASE_URL}/api/leaves/balances/recalculate",
                    json={"leave_type": "Casual Leave", "entity_id": ENTITY,
                          "year": YEAR, "apply": False}, timeout=120)
        assert r.status_code == 200, r.text[:300]
        assert "rows" in r.json() or "summary" in r.json(), r.json()

    def test_balances_all_endpoint(self, sa):
        r = sa.get(f"{BASE_URL}/api/leaves/balances/all", params={"entity_id": ENTITY}, timeout=90)
        assert r.status_code == 200, r.text[:300]
        body = r.json()
        rows = body if isinstance(body, list) else body.get("balances", body.get("rows"))
        assert isinstance(rows, list)

    def test_employee_can_see_own_balance(self, tokens):
        r = requests.get(f"{BASE_URL}/api/leaves/balance/EMPE294D70E",
                         headers={"Authorization": f"Bearer {tokens['employee']}"}, timeout=60)
        assert r.status_code == 200, r.text[:300]

    def test_insufficient_balance_rejected_on_apply(self, tokens, mongo):
        """Employee applying for more days than available must be rejected."""
        r = requests.post(f"{BASE_URL}/api/leaves",
                          headers={"Authorization": f"Bearer {tokens['employee']}"},
                          json={"leave_type": "Casual Leave", "start_date": "2026-11-02",
                                "end_date": "2026-12-31", "reason": "TEST_qa overdraw"}, timeout=60)
        assert r.status_code in (400, 422), f"expected rejection, got {r.status_code} {r.text[:200]}"
        if r.status_code == 400:
            assert "balance" in r.text.lower() or "insufficient" in r.text.lower(), r.text[:200]
