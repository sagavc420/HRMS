"""Iter 75 tests: (1) monthly-approval recalculate 409 payroll guard,
(2) comp-off register per-staff shape, (3) decided-approvals + revert cycle.
"""
import os
import pytest
import requests
from dotenv import dotenv_values

frontend_env = dotenv_values("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")).rstrip("/")

ADMIN = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
EMP = {"email": "test_emp_bd_8d06f5@example.com", "password": "emp123"}
EMP_ID = "EMPE294D70E"
ENTITY = "entity_a1b1dc51"
MONTH = "2026-07"
PENDING_ATT = "att_pend_ui1"


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def emp_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json=EMP)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


# ------------------ 1. Recalculate 409 payroll guard ------------------
class TestRecalculateGuard:
    def test_recalculate_blocked_by_payroll(self, admin_token):
        r = requests.post(
            f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY}/{MONTH}/recalculate",
            headers=_h(admin_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        body = r.json().get("detail", "") + r.text
        assert "payroll" in body.lower()

    def test_recalculate_employee_forbidden(self, emp_token):
        r = requests.post(
            f"{BASE_URL}/api/attendance/monthly-approval/{ENTITY}/{MONTH}/recalculate",
            headers=_h(emp_token),
        )
        assert r.status_code in (401, 403)


# ------------------ 2. Comp-Off Register per-staff shape ------------------
class TestCompOffRegister:
    def test_register_shape(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/comp-off/register", headers=_h(admin_token))
        assert r.status_code == 200, r.text
        data = r.json()
        rows = data if isinstance(data, list) else data.get("rows") or data.get("data") or []
        assert rows, "register empty"
        target = next((row for row in rows if row.get("employee_id") == EMP_ID), None)
        assert target, f"EMP {EMP_ID} row missing"
        assert float(target["balance"]) == 1.0
        assert float(target["total"]) == 2.0
        assert float(target["total_credited"]) == 2.0
        assert float(target["taken_days"]) == 1.0
        credits = target.get("credits") or []
        assert len(credits) == 2
        for c in credits:
            assert "worked_on" in c and "expires_at" in c
            assert "days_left" in c and "status" in c


# ------------------ 3. Decided approvals + revert cycle ------------------
class TestDecidedApprovalsAndRevert:
    def test_decided_list_admin(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/attendance/decided-approvals", headers=_h(admin_token))
        assert r.status_code == 200, r.text
        rows = r.json()
        assert isinstance(rows, list)
        # Each row (if any) should carry hr_decision + employee_name
        for row in rows[:3]:
            assert "hr_decision" in row
            assert "employee_name" in row

    def test_decided_list_employee_forbidden(self, emp_token):
        r = requests.get(f"{BASE_URL}/api/attendance/decided-approvals", headers=_h(emp_token))
        assert r.status_code in (401, 403)

    def test_revert_non_decided_404(self, admin_token):
        # pending record should not be revertable
        r = requests.post(
            f"{BASE_URL}/api/attendance/{PENDING_ATT}/revert-decision",
            headers=_h(admin_token),
        )
        assert r.status_code == 404, f"Expected 404, got {r.status_code}: {r.text}"

    def test_full_decide_then_revert_cycle(self, admin_token):
        # Baseline: get comp-off balance
        def get_co_balance():
            r = requests.get(f"{BASE_URL}/api/leaves/balance/{EMP_ID}", headers=_h(admin_token))
            assert r.status_code == 200, r.text
            balances = r.json()
            if isinstance(balances, dict):
                balances = balances.get("balances") or balances.get("data") or []
            for b in balances:
                if str(b.get("leave_type", "")).lower() == "compensatory off":
                    return float(b.get("balance", b.get("remaining", 0)))
            return None

        baseline = get_co_balance()
        assert baseline == 1.0, f"expected pre-decision balance 1.0 got {baseline}"

        # Decide reject with full_day_leave deduction on Compensatory Off
        r = requests.post(
            f"{BASE_URL}/api/attendance/{PENDING_ATT}/decision",
            headers=_h(admin_token),
            json={
                "decision": "reject",
                "deduction": "full_day_leave",
                "leave_type": "Compensatory Off",
                "reason": "iter75 test",
            },
        )
        assert r.status_code == 200, r.text

        after_decide = get_co_balance()
        assert after_decide == 0.0, f"expected 0.0 after decide got {after_decide}"

        # It should appear in decided-approvals
        r = requests.get(f"{BASE_URL}/api/attendance/decided-approvals", headers=_h(admin_token))
        assert r.status_code == 200
        ids = [row.get("id") or row.get("_id") or row.get("attendance_id") for row in r.json()]
        assert PENDING_ATT in ids, f"{PENDING_ATT} not in decided list: {ids[:5]}"

        # Revert
        r = requests.post(
            f"{BASE_URL}/api/attendance/{PENDING_ATT}/revert-decision",
            headers=_h(admin_token),
        )
        assert r.status_code == 200, r.text

        after_revert = get_co_balance()
        assert after_revert == 1.0, f"expected balance restored to 1.0 got {after_revert}"

        # Confirm pending again
        r = requests.get(f"{BASE_URL}/api/attendance/decided-approvals", headers=_h(admin_token))
        ids = [row.get("id") or row.get("_id") or row.get("attendance_id") for row in r.json()]
        assert PENDING_ATT not in ids, "record still in decided list after revert"
