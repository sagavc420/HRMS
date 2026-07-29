"""Iter 73 — Verify:
  1) Additive comp-off balance via PUT /api/employees/{id}/leave-balance with add_days
  2) Comp-off credit doc includes expiry (worked_on + 30d) retrievable via /api/comp-off/credits
  3) Regression: legacy new_total replace still works for other leave types
"""
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests
from dotenv import dotenv_values

frontend_env = dotenv_values("/app/frontend/.env")
BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")).rstrip("/")


@pytest.fixture(scope="module")
def credentials():
    content = Path("/app/memory/test_credentials.md").read_text()
    email = re.search(r"Email:\s*`([^`]+)`", content).group(1)
    password = re.search(r"Password:\s*`([^`]+)`", content).group(1)
    return {"email": email, "password": password}


@pytest.fixture(scope="module")
def token(credentials):
    r = requests.post(f"{BASE_URL}/api/auth/login", json=credentials, timeout=30)
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text[:300]}"
    tok = r.json().get("access_token") or r.json().get("token")
    assert tok, f"No token in login response: {r.json()}"
    return tok


@pytest.fixture(scope="module")
def hdr(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def sample_employee(hdr):
    r = requests.get(f"{BASE_URL}/api/employees", headers=hdr, timeout=30, params={"limit": 5})
    assert r.status_code == 200, r.text[:200]
    data = r.json()
    emps = data if isinstance(data, list) else data.get("employees") or data.get("items") or []
    assert emps, "No employees available for testing"
    return emps[0]["employee_id"]


def _get_balance(hdr, employee_id, leave_type):
    r = requests.get(f"{BASE_URL}/api/leaves/balance/{employee_id}", headers=hdr, timeout=30)
    if r.status_code != 200:
        return None
    for b in r.json():
        if b.get("leave_type") == leave_type:
            return b
    return None


class TestAdditiveCompOff:
    LEAVE_TYPE = "Compensatory Off"

    def test_additive_comp_off_via_add_days(self, hdr, sample_employee):
        # 1st add
        r1 = requests.put(
            f"{BASE_URL}/api/employees/{sample_employee}/leave-balance",
            headers=hdr,
            params={"leave_type": self.LEAVE_TYPE, "add_days": 2,
                    "comp_off_date": "2026-07-01", "reason": "TEST_iter73_add1"},
            timeout=30,
        )
        assert r1.status_code == 200, f"add1 failed: {r1.status_code} {r1.text[:300]}"
        after1 = _get_balance(hdr, sample_employee, self.LEAVE_TYPE)
        assert after1 is not None, "Balance not found after first add"
        total1 = float(after1.get("total", 0))
        assert total1 >= 2, f"Expected total >=2 after first add, got {total1}"

        # 2nd add — must ADD, not replace
        r2 = requests.put(
            f"{BASE_URL}/api/employees/{sample_employee}/leave-balance",
            headers=hdr,
            params={"leave_type": self.LEAVE_TYPE, "add_days": 1,
                    "comp_off_date": "2026-07-15", "reason": "TEST_iter73_add2"},
            timeout=30,
        )
        assert r2.status_code == 200, r2.text[:300]
        after2 = _get_balance(hdr, sample_employee, self.LEAVE_TYPE)
        total2 = float(after2.get("total", 0))
        assert total2 == total1 + 1, f"Expected additive: {total1}+1, got {total2}"

        # Also verify log entry shows old_total -> new_total
        log = r2.json().get("log", {})
        assert log.get("old_total") == total1
        assert log.get("new_total") == total2

    def test_comp_off_credit_has_expiry(self, hdr, sample_employee):
        r = requests.get(f"{BASE_URL}/api/comp-off/credits", headers=hdr,
                         params={"employee_id": sample_employee}, timeout=30)
        assert r.status_code == 200, r.text[:300]
        credits = r.json()
        assert isinstance(credits, list) and len(credits) >= 1, "No comp-off credits found"
        # Find our test-created credit(s)
        for c in credits[:3]:
            assert "expires_at" in c and c["expires_at"], f"credit missing expires_at: {c}"
            assert "worked_on" in c or "credited_on" in c
            # Expiry ~30 days after worked_on/credited_on
            base = c.get("worked_on") or c.get("credited_on")
            exp = datetime.strptime(c["expires_at"], "%Y-%m-%d")
            base_dt = datetime.strptime(base, "%Y-%m-%d")
            delta = (exp - base_dt).days
            assert 28 <= delta <= 32, f"Expiry not ~30d: base={base} exp={c['expires_at']} delta={delta}"

    def test_replace_mode_still_works_for_other_type(self, hdr, sample_employee):
        # For non comp-off, using new_total should replace
        r = requests.put(
            f"{BASE_URL}/api/employees/{sample_employee}/leave-balance",
            headers=hdr,
            params={"leave_type": "Casual Leave", "new_total": 12, "reason": "TEST_iter73_replace"},
            timeout=30,
        )
        assert r.status_code == 200, r.text[:300]
        b = _get_balance(hdr, sample_employee, "Casual Leave")
        assert b is not None
        assert float(b.get("total", 0)) == 12


class TestAuthAndBasics:
    def test_me_endpoint(self, hdr):
        r = requests.get(f"{BASE_URL}/api/auth/me", headers=hdr, timeout=30)
        assert r.status_code == 200, r.text[:300]
        assert r.json().get("role") in ("super_admin", "admin")

    def test_payroll_page_loads(self, hdr):
        # Payroll listing endpoint should not 500
        r = requests.get(f"{BASE_URL}/api/payroll", headers=hdr, timeout=30)
        assert r.status_code in (200, 404), f"Payroll error: {r.status_code} {r.text[:200]}"

    def test_leaves_list(self, hdr):
        r = requests.get(f"{BASE_URL}/api/leaves", headers=hdr, timeout=30)
        assert r.status_code == 200
        assert isinstance(r.json(), list)
