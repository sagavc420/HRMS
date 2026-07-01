"""Iter48 — Auth P0 bug regression:
- Bulk-generate-credentials safety (only_missing must NOT overwrite existing user passwords)
- Forgot-password / reset-password OTP flow (case-insensitive email lookup)
- Change-password flow
- Regression: super_admin login continues to work; restore admin123 at end.
"""
import os
import uuid
import re
import io
import asyncio
import pytest
import requests
from datetime import datetime, timezone, timedelta
from motor.motor_asyncio import AsyncIOMotorClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

SUPER_ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_ADMIN_PASSWORD = "admin123"

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "sgi_hrms_db")


# ---------- Fixtures ----------
def _resolved_db_name():
    env_path = "/app/backend/.env"
    db_name = DB_NAME
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if line.startswith("DB_NAME="):
                    db_name = line.split("=", 1)[1].strip().strip('"')
    return db_name


@pytest.fixture
def mongo_db():
    """Function-scoped so a fresh Motor client binds to each test's event loop."""
    client = AsyncIOMotorClient(MONGO_URL)
    return client[_resolved_db_name()]


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{API}/auth/login",
                      json={"email": SUPER_ADMIN_EMAIL, "password": SUPER_ADMIN_PASSWORD},
                      timeout=30)
    assert r.status_code == 200, f"super_admin login failed: {r.status_code} {r.text}"
    data = r.json()
    assert "access_token" in data and data["access_token"]
    return data["access_token"]


@pytest.fixture(scope="module")
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}


# ---------- Regression: super_admin login ----------
class TestSuperAdminLogin:
    def test_super_admin_can_login(self, admin_token):
        assert isinstance(admin_token, str) and len(admin_token) > 20

    def test_super_admin_wrong_password_rejected(self):
        r = requests.post(f"{API}/auth/login",
                          json={"email": SUPER_ADMIN_EMAIL, "password": "definitely-wrong"},
                          timeout=15)
        assert r.status_code == 401

    def test_super_admin_case_insensitive_login(self):
        r = requests.post(f"{API}/auth/login",
                          json={"email": SUPER_ADMIN_EMAIL.upper(), "password": SUPER_ADMIN_PASSWORD},
                          timeout=15)
        assert r.status_code == 200, f"Case-insensitive login failed: {r.text}"


# ---------- Change Password (self-service) ----------
class TestChangePasswordFlow:
    """Create a temp employee (auto user), change password, log in with new password."""

    def test_change_password_end_to_end(self, admin_headers):
        rand = uuid.uuid4().hex[:6]
        email = f"test_change_{rand}@example.com"
        payload = {
            "entity_id": "",
            "first_name": "TestCP",
            "last_name": rand,
            "email": email,
            "category": "Assistant Professor",
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "date_of_joining": "2024-01-01",
            "appointment_type": "Permanent",
        }
        # Fetch a valid entity_id from server for realism
        ents = requests.get(f"{API}/entities", headers=admin_headers, timeout=15)
        if ents.status_code == 200 and ents.json():
            payload["entity_id"] = ents.json()[0]["entity_id"]

        r = requests.post(f"{API}/employees", headers=admin_headers, json=payload, timeout=30)
        assert r.status_code in (200, 201), f"Create employee failed: {r.status_code} {r.text}"
        body = r.json()
        assert body.get("auto_user_created") is True, f"auto_user_created not True: {body}"
        default_pwd = body["default_password"]
        emp_id = body["employee_id"]

        # Login with auto-generated password
        lr = requests.post(f"{API}/auth/login", json={"email": email, "password": default_pwd}, timeout=15)
        assert lr.status_code == 200, f"Login with auto password failed: {lr.text}"
        token = lr.json()["access_token"]

        # Change password
        new_pwd = "newpass1234"
        cr = requests.post(f"{API}/auth/change-password",
                           headers={"Authorization": f"Bearer {token}"},
                           json={"current_password": default_pwd, "new_password": new_pwd},
                           timeout=15)
        assert cr.status_code == 200, f"Change password failed: {cr.text}"

        # Old password no longer works
        old = requests.post(f"{API}/auth/login", json={"email": email, "password": default_pwd}, timeout=15)
        assert old.status_code == 401

        # New password works
        newlogin = requests.post(f"{API}/auth/login", json={"email": email, "password": new_pwd}, timeout=15)
        assert newlogin.status_code == 200, f"Login with new pwd failed: {newlogin.text}"

        # Change password validation: <4 chars
        tok2 = newlogin.json()["access_token"]
        bad = requests.post(f"{API}/auth/change-password",
                            headers={"Authorization": f"Bearer {tok2}"},
                            json={"current_password": new_pwd, "new_password": "x"},
                            timeout=15)
        assert bad.status_code == 400

        # Wrong current password rejected
        bad2 = requests.post(f"{API}/auth/change-password",
                             headers={"Authorization": f"Bearer {tok2}"},
                             json={"current_password": "wrong", "new_password": "otherpass"},
                             timeout=15)
        assert bad2.status_code == 400

        # Cleanup: hard-delete the temp employee
        requests.delete(f"{API}/employees/{emp_id}?permanent=true", headers=admin_headers, timeout=15)


# ---------- Forgot / Reset Password OTP ----------
class TestForgotResetPasswordFlow:
    @pytest.mark.asyncio
    async def test_forgot_and_reset_password_flow(self, admin_headers, mongo_db):
        rand = uuid.uuid4().hex[:6]
        email = f"test_reset_{rand}@example.com"
        ents = requests.get(f"{API}/entities", headers=admin_headers, timeout=15)
        entity_id = ents.json()[0]["entity_id"] if ents.status_code == 200 and ents.json() else ""

        payload = {
            "entity_id": entity_id,
            "first_name": "TestRP",
            "last_name": rand,
            "email": email,
            "category": "Assistant Professor",
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "date_of_joining": "2024-01-01",
            "appointment_type": "Permanent",
        }
        r = requests.post(f"{API}/employees", headers=admin_headers, json=payload, timeout=30)
        assert r.status_code in (200, 201), f"Create emp failed: {r.text}"
        emp_id = r.json()["employee_id"]
        original_pwd = r.json()["default_password"]

        # Generic response for existing email
        fr = requests.post(f"{API}/auth/forgot-password", json={"email": email}, timeout=30)
        assert fr.status_code == 200
        assert fr.json().get("otp_sent") is True
        generic_msg = fr.json().get("message")

        # Case-insensitive: mixed-case email returns same generic message
        fr2 = requests.post(f"{API}/auth/forgot-password", json={"email": email.upper()}, timeout=30)
        assert fr2.status_code == 200
        assert fr2.json().get("message") == generic_msg

        # Non-existent email returns same generic message (no enumeration)
        fr3 = requests.post(f"{API}/auth/forgot-password",
                            json={"email": f"nonexistent_{rand}@example.com"}, timeout=30)
        assert fr3.status_code == 200
        assert fr3.json().get("message") == generic_msg

        # Empty email → 400
        fr4 = requests.post(f"{API}/auth/forgot-password", json={"email": ""}, timeout=15)
        assert fr4.status_code == 400

        # Seed our own OTP directly into DB (since email delivery is async / external)
        otp = "654321"
        await mongo_db.password_resets.delete_many({"email": email})
        await mongo_db.password_resets.insert_one({
            "email": email,
            "stored_email": email,
            "otp": otp,
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            "used": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

        # Invalid OTP
        bad = requests.post(f"{API}/auth/reset-password",
                            json={"email": email, "otp": "000000", "new_password": "brandnew99"},
                            timeout=15)
        assert bad.status_code == 400

        # Short password
        short = requests.post(f"{API}/auth/reset-password",
                              json={"email": email, "otp": otp, "new_password": "ab"},
                              timeout=15)
        assert short.status_code == 400

        # Successful reset
        new_pwd = "resetpwd_" + rand
        ok = requests.post(f"{API}/auth/reset-password",
                           json={"email": email, "otp": otp, "new_password": new_pwd},
                           timeout=15)
        assert ok.status_code == 200, f"Reset failed: {ok.text}"

        # Old password must be rejected
        old = requests.post(f"{API}/auth/login", json={"email": email, "password": original_pwd}, timeout=15)
        assert old.status_code == 401

        # New password works and returns JWT
        newlogin = requests.post(f"{API}/auth/login", json={"email": email, "password": new_pwd}, timeout=15)
        assert newlogin.status_code == 200, f"Login with new pwd failed: {newlogin.text}"
        assert newlogin.json().get("access_token")

        # OTP now marked used — replay must fail
        replay = requests.post(f"{API}/auth/reset-password",
                               json={"email": email, "otp": otp, "new_password": "another1234"},
                               timeout=15)
        assert replay.status_code == 400

        # Case-insensitive reset: seed new OTP and use mixed-case email
        otp2 = "112233"
        await mongo_db.password_resets.delete_many({"email": email})
        await mongo_db.password_resets.insert_one({
            "email": email,
            "stored_email": email,
            "otp": otp2,
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            "used": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        # Note: forgot-password normalizes to lowercase, so record.email is stored lowercase.
        # reset-password also normalizes → mixed-case email should still find lowercased record.
        ci_pwd = "cireset_" + rand
        ci = requests.post(f"{API}/auth/reset-password",
                           json={"email": email.upper(), "otp": otp2, "new_password": ci_pwd},
                           timeout=15)
        assert ci.status_code == 200, f"Case-insensitive reset failed: {ci.text}"
        cilogin = requests.post(f"{API}/auth/login", json={"email": email, "password": ci_pwd}, timeout=15)
        assert cilogin.status_code == 200

        # Cleanup
        await mongo_db.password_resets.delete_many({"email": email})
        requests.delete(f"{API}/employees/{emp_id}?permanent=true", headers=admin_headers, timeout=15)


# ---------- Bulk-generate-credentials SAFETY ----------
class TestBulkGenerateCredentialsSafety:
    @pytest.mark.asyncio
    async def test_only_missing_does_not_overwrite_existing(self, admin_headers, mongo_db):
        """Critical: only_missing=true must NOT change password of employees whose
        linked user account already exists. It should count them under X-Skipped-Existing."""
        rand = uuid.uuid4().hex[:6]
        email_a = f"test_bulk_existing_{rand}@example.com"
        email_b = f"test_bulk_new_{rand}@example.com"

        ents = requests.get(f"{API}/entities", headers=admin_headers, timeout=15)
        entity_id = ents.json()[0]["entity_id"] if ents.status_code == 200 and ents.json() else ""

        base_payload = {
            "entity_id": entity_id, "category": "Assistant Professor",
            "department": "Computer Science", "designation": "Assistant Professor",
            "date_of_joining": "2024-01-01", "appointment_type": "Permanent",
        }
        # Employee A — already has user account (auto-created)
        ra = requests.post(f"{API}/employees", headers=admin_headers,
                          json={**base_payload, "first_name": "BulkA", "last_name": rand, "email": email_a},
                          timeout=30)
        assert ra.status_code in (200, 201), ra.text
        emp_a = ra.json()
        pwd_a = emp_a["default_password"]

        # Confirm A can login with default password
        la = requests.post(f"{API}/auth/login", json={"email": email_a, "password": pwd_a}, timeout=15)
        assert la.status_code == 200, "Baseline login failed for A"

        # Snapshot A's password_hash BEFORE the bulk call
        user_a_before = await mongo_db.users.find_one({"email": email_a}, {"_id": 0})
        assert user_a_before is not None
        hash_before = user_a_before["password_hash"]

        # DANGLING scenario: strip user_id from A's employee row but keep users row.
        # Now the bulk call WILL include A (only_missing filter matches) and MUST take
        # the skipped_existing branch — verifying the P0 safety fix. If it takes the
        # legacy path it would overwrite hash_before and break login.
        await mongo_db.employees.update_one({"employee_id": emp_a["employee_id"]},
                                            {"$unset": {"user_id": ""}})

        # Employee B — create employee row, then MANUALLY strip user_id to simulate a
        # legacy dangling employee whose linked user was deleted.
        rb = requests.post(f"{API}/employees", headers=admin_headers,
                          json={**base_payload, "first_name": "BulkB", "last_name": rand, "email": email_b},
                          timeout=30)
        assert rb.status_code in (200, 201), rb.text
        emp_b = rb.json()
        emp_b_id = emp_b["employee_id"]
        # Delete the auto-created user for B and unset user_id on employee record
        await mongo_db.users.delete_many({"email": email_b})
        await mongo_db.employees.update_one({"employee_id": emp_b_id}, {"$unset": {"user_id": ""}})

        # Now run bulk-generate-credentials with only_missing=true, scoped to entity_id
        # so it only touches our two test employees + whatever else lives there.
        # To minimize blast radius, use a scope with just our created employees if possible.
        r = requests.post(
            f"{API}/employees/bulk-generate-credentials?only_missing=true"
            + (f"&entity_id={entity_id}" if entity_id else ""),
            headers=admin_headers,
            timeout=60,
        )
        # 200 with Excel, or 404 if entity has no missing-cred employees at all
        assert r.status_code in (200, 404), f"Unexpected: {r.status_code} {r.text[:200]}"

        if r.status_code == 200:
            # X-Reset MUST be 0 in only_missing mode
            x_reset = int(r.headers.get("X-Reset", "0"))
            x_created = int(r.headers.get("X-Created", "0"))
            x_skipped_existing = int(r.headers.get("X-Skipped-Existing", "0"))
            assert x_reset == 0, f"X-Reset must be 0 in only_missing mode, got {x_reset}"
            # We expect at least 1 skipped (employee A) and at least 1 created (employee B)
            assert x_skipped_existing >= 1, "Employee A should have been counted as skipped-existing"
            assert x_created >= 1, "Employee B should have been counted as created"

        # CRITICAL: employee A's password_hash MUST be unchanged
        user_a_after = await mongo_db.users.find_one({"email": email_a}, {"_id": 0})
        assert user_a_after is not None
        assert user_a_after["password_hash"] == hash_before, (
            "REGRESSION: only_missing=true overwrote existing user's password_hash!"
        )
        # A can still login with the original password
        la2 = requests.post(f"{API}/auth/login", json={"email": email_a, "password": pwd_a}, timeout=15)
        assert la2.status_code == 200, "Employee A can no longer login with original password — SAFETY VIOLATION"

        # Employee B now has a fresh user account (auto-linked in bulk create)
        user_b = await mongo_db.users.find_one({"email": email_b}, {"_id": 0})
        assert user_b is not None, "Employee B should have a user account after bulk-generate"

        # Cleanup temp records
        for eid in [emp_a["employee_id"], emp_b_id]:
            requests.delete(f"{API}/employees/{eid}?permanent=true", headers=admin_headers, timeout=15)

    def test_bulk_generate_permission_denied_for_employee(self, admin_headers):
        # Create a temp employee, log in as them, and confirm they get 403
        rand = uuid.uuid4().hex[:6]
        email = f"test_bulk_perm_{rand}@example.com"
        ents = requests.get(f"{API}/entities", headers=admin_headers, timeout=15)
        entity_id = ents.json()[0]["entity_id"] if ents.status_code == 200 and ents.json() else ""
        r = requests.post(f"{API}/employees", headers=admin_headers, json={
            "entity_id": entity_id, "first_name": "PermTest", "last_name": rand,
            "email": email, "category": "Lecturer", "department": "CSE",
            "designation": "Lecturer", "date_of_joining": "2024-01-01",
            "appointment_type": "Permanent",
        }, timeout=30)
        assert r.status_code in (200, 201)
        pwd = r.json()["default_password"]
        emp_id = r.json()["employee_id"]
        lr = requests.post(f"{API}/auth/login", json={"email": email, "password": pwd}, timeout=15)
        assert lr.status_code == 200
        tok = lr.json()["access_token"]
        forbid = requests.post(f"{API}/employees/bulk-generate-credentials?only_missing=true",
                               headers={"Authorization": f"Bearer {tok}"}, timeout=30)
        assert forbid.status_code in (403,), f"Expected 403 for employee, got {forbid.status_code}"
        # cleanup
        requests.delete(f"{API}/employees/{emp_id}?permanent=true", headers=admin_headers, timeout=15)


# ---------- Regression: restore super_admin password to admin123 (safety net) ----------
class TestSuperAdminPasswordUnchanged:
    """We never intentionally modify super admin — this test just double-checks
    admin123 still works at the end of the run so we don't leave the app broken."""

    def test_super_admin_can_still_login_at_end(self):
        r = requests.post(f"{API}/auth/login",
                          json={"email": SUPER_ADMIN_EMAIL, "password": SUPER_ADMIN_PASSWORD},
                          timeout=15)
        assert r.status_code == 200, (
            "CRITICAL: super_admin can no longer login with admin123. "
            "Bulk-generate-credentials may have overwritten it. Please restore."
        )
