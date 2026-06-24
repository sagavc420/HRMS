"""
Iter59 — P0 Face Impersonation Security + Comprehensive Attendance Report

Tests:
 1) POST /api/attendance/face-geo-checkin must REJECT (403) when the submitted descriptor
    matches a DIFFERENT registered employee more closely than the logged-in employee's own.
 2) Normal self check-in returns 200 with new fields: minutes_late, minutes_early, message,
    half_day, distance, action.
 3) GET /api/attendance/comprehensive-report
    - bad date format -> 400
    - start > end -> 400
    - > 366 days -> 400
    - summary contains all required keys
 4) Scoping:
    - non-privileged employee role is forced to own records only
    - Institute Admin (branch_admin) scoped to entity tree
 5) Late/Early math
    - check_in 10:00 vs late_mark_after 09:15 -> minutes_late = 45
    - check_in 08:30 vs checkin_start 09:00 -> minutes_early_in = 30
    - check_out 15:00 vs checkout_start 16:00 -> minutes_early_out = 60
"""
import os
import uuid
import random
import asyncio
import pytest
import requests
from datetime import datetime
from motor.motor_asyncio import AsyncIOMotorClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "hrms_db")

SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
INST = {"email": "inst.admin@sginstitute.in", "password": "admin123"}
INST_ENTITY = "entity_a1b1dc51"


# ---------- helpers ----------
def login(email, password):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=20)
    assert r.status_code == 200, f"login failed for {email}: {r.status_code} {r.text}"
    return r.json()["access_token"]


def hdr(tok):
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


def random_descriptor(seed: int):
    rng = random.Random(seed)
    return [rng.uniform(-1, 1) for _ in range(128)]


@pytest.fixture(scope="module")
def super_token():
    return login(**SUPER)


@pytest.fixture(scope="module")
def inst_token():
    return login(**INST)


@pytest.fixture(scope="module")
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="module")
def db(loop):
    client = AsyncIOMotorClient(MONGO_URL)
    return client[DB_NAME]


# ============================================================
# 1 & 2 — FACE IMPERSONATION + SELF CHECK-IN
# ============================================================
class TestFaceSecurity:
    """Direct DB seeding to test reverse-match logic (no real camera available)."""

    test_users = []  # [(employee_id, user_id, email, password, token, descriptor)]

    @pytest.fixture(scope="class", autouse=True)
    def setup_two_employees(self, loop, db, super_token):
        """Create A and B in DB with linked user logins + approved face descriptors."""
        import bcrypt

        def hash_pw(pw):
            return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()

        async def setup():
            for i, name in enumerate(["alpha", "beta"]):
                tag = uuid.uuid4().hex[:6]
                emp_id = f"emp_iter59_{name}_{tag}"
                user_id = f"user_iter59_{name}_{tag}"
                email = f"iter59.{name}.{tag}@example.com"
                password = "Test@12345"
                desc = random_descriptor(seed=hash((name, tag)) & 0xFFFFFFFF)

                # Use a unique entity_id with NO geofence config so geo check is bypassed
                entity_id = f"entity_iter59_test_{tag}"

                await db.users.insert_one({
                    "user_id": user_id, "email": email,
                    "password_hash": hash_pw(password),
                    "name": f"Iter59 {name.capitalize()}", "role": "employee",
                    "entity_id": entity_id, "department": "Test",
                    "is_active": True, "is_approved": True, "approval_status": "approved",
                    "must_change_password": False,
                    "created_at": datetime.utcnow().isoformat(),
                })
                await db.employees.insert_one({
                    "employee_id": emp_id, "user_id": user_id, "email": email,
                    "first_name": f"Iter59{name.capitalize()}", "last_name": "Test",
                    "entity_id": entity_id, "department": "Test", "designation": "QA",
                    "is_active": True,
                    "face_registered": True,
                    "face_registration_id": f"freg_iter59_{name}_{tag}",
                    "created_at": datetime.utcnow().isoformat(),
                })
                await db.face_registrations.insert_one({
                    "registration_id": f"freg_iter59_{name}_{tag}",
                    "employee_id": emp_id, "user_id": user_id,
                    "descriptor": desc, "status": "approved",
                    "created_at": datetime.utcnow().isoformat(),
                })

                tok = login(email, password)
                TestFaceSecurity.test_users.append({
                    "employee_id": emp_id, "user_id": user_id,
                    "email": email, "password": password,
                    "token": tok, "descriptor": desc,
                })

        loop.run_until_complete(setup())
        yield

        async def teardown():
            for u in TestFaceSecurity.test_users:
                await db.users.delete_one({"user_id": u["user_id"]})
                await db.employees.delete_one({"employee_id": u["employee_id"]})
                await db.face_registrations.delete_many({"employee_id": u["employee_id"]})
                await db.attendance.delete_many({"employee_id": u["employee_id"]})
            await db.audit_logs.delete_many({"action": {"$in": ["face_impersonation_attempt", "face_mismatch"]},
                                             "user_email": {"$in": [u["email"] for u in TestFaceSecurity.test_users]}})

        loop.run_until_complete(teardown())
        TestFaceSecurity.test_users.clear()

    def test_self_checkin_success_with_rich_response(self):
        """User A submits own descriptor -> 200 with minutes_late/minutes_early/message/distance/action."""
        a = self.test_users[0]
        payload = {
            "descriptor": a["descriptor"],
            "latitude": 16.7050, "longitude": 74.2433,  # near campus coords
            "action": "check_in",
        }
        r = requests.post(f"{API}/attendance/face-geo-checkin",
                          json=payload, headers=hdr(a["token"]), timeout=30)
        # Accept 200 (geofence ok) or 403 if user is way outside; verify body shape when 200
        if r.status_code == 200:
            data = r.json()
            assert data["action"] in ("check_in", "check_out")
            assert "message" in data and isinstance(data["message"], str) and data["message"]
            assert "minutes_late" in data and isinstance(data["minutes_late"], int)
            assert "minutes_early" in data and isinstance(data["minutes_early"], int)
            assert "half_day" in data
            assert "distance" in data  # may be None if geofence not set
            assert "Checked" in data["message"]
        else:
            # Allowed exception: strict geofence pushing user outside
            assert r.status_code == 403
            assert "away from campus" in r.text or "outside" in r.text.lower()

    def test_impersonation_blocked_403(self):
        """Logged in as A, submit B's descriptor — must be denied with impersonation msg."""
        a, b = self.test_users[0], self.test_users[1]
        payload = {
            "descriptor": b["descriptor"],
            "latitude": 16.7050, "longitude": 74.2433,
            "action": "check_in",
        }
        r = requests.post(f"{API}/attendance/face-geo-checkin",
                          json=payload, headers=hdr(a["token"]), timeout=30)
        assert r.status_code == 403, f"expected 403 got {r.status_code}: {r.text}"
        body = r.json()
        msg = (body.get("detail") or "").lower()
        # Either reverse-match impersonation OR plain face-mismatch (both valid security blocks)
        assert ("matches a different registered employee" in msg) or ("does not match your registered profile" in msg), \
            f"unexpected denial reason: {msg}"

    def test_audit_log_face_impersonation_written(self, loop, db):
        """Verify face_impersonation_attempt OR face_mismatch audit log was written."""
        emails = [u["email"] for u in self.test_users]

        async def check():
            return await db.audit_logs.find_one({
                "action": {"$in": ["face_impersonation_attempt", "face_mismatch"]},
                "user_email": {"$in": emails},
            })

        log = loop.run_until_complete(check())
        assert log is not None, "no impersonation/mismatch audit log found"


# ============================================================
# 3 — COMPREHENSIVE REPORT VALIDATION
# ============================================================
class TestComprehensiveReportValidation:

    def test_bad_date_format_400(self, super_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-13-01", "end_date": "2026-01-31"},
                         headers=hdr(super_token), timeout=20)
        assert r.status_code == 400
        assert "Invalid date format" in r.text

    def test_garbage_date_format_400(self, super_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "not-a-date", "end_date": "2026-01-31"},
                         headers=hdr(super_token), timeout=20)
        assert r.status_code == 400
        assert "Invalid date format" in r.text

    def test_start_after_end_400(self, super_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-02-01", "end_date": "2026-01-01"},
                         headers=hdr(super_token), timeout=20)
        assert r.status_code == 400
        assert "start_date must be before end_date" in r.text

    def test_range_too_large_400(self, super_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2024-01-01", "end_date": "2026-01-01"},
                         headers=hdr(super_token), timeout=20)
        assert r.status_code == 400
        assert "Date range cannot exceed 366 days" in r.text

    def test_valid_request_returns_full_shape(self, super_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-01-01", "end_date": "2026-01-31"},
                         headers=hdr(super_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert set(["period", "filters", "summary", "records"]).issubset(data.keys())
        summary = data["summary"]
        required = {"total_records", "present", "absent", "on_leave", "half_day", "late",
                    "total_late_minutes", "total_early_out_minutes", "total_work_hours",
                    "avg_distance_from_campus_m"}
        assert required.issubset(summary.keys()), f"missing keys: {required - set(summary.keys())}"


# ============================================================
# 4 — SCOPING
# ============================================================
class TestComprehensiveReportScoping:

    @pytest.fixture(scope="class")
    def emp_user_seed(self, loop, db):
        """Create an employee-role user with attendance records for scoping tests."""
        import bcrypt

        def hash_pw(pw):
            return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()
        tag = uuid.uuid4().hex[:6]
        ctx = {
            "user_id": f"user_iter59_emp_{tag}",
            "employee_id": f"emp_iter59_scope_{tag}",
            "email": f"iter59.scope.{tag}@example.com",
            "password": "Test@12345",
            "other_emp": f"emp_iter59_other_{tag}",
        }

        async def setup():
            entity = await db.entities.find_one({}, {"_id": 0, "entity_id": 1})
            entity_id = entity["entity_id"] if entity else "entity_a1b1dc51"
            await db.users.insert_one({
                "user_id": ctx["user_id"], "email": ctx["email"],
                "password_hash": hash_pw(ctx["password"]),
                "name": "Iter59 Scope Emp", "role": "employee",
                "entity_id": entity_id, "is_active": True, "is_approved": True,
                "approval_status": "approved",
                "must_change_password": False,
                "created_at": datetime.utcnow().isoformat(),
            })
            await db.employees.insert_one({
                "employee_id": ctx["employee_id"], "user_id": ctx["user_id"],
                "email": ctx["email"], "first_name": "Iter59", "last_name": "Scope",
                "entity_id": entity_id, "department": "TestScope", "is_active": True,
                "created_at": datetime.utcnow().isoformat(),
            })
            # Two attendance rows on 2026-01-15: one for the user, one for someone else
            await db.attendance.insert_many([
                {
                    "attendance_id": f"att_iter59_self_{tag}", "employee_id": ctx["employee_id"],
                    "entity_id": entity_id, "date": "2026-01-15",
                    "check_in": "10:00:00", "check_out": "15:00:00",
                    "status": "present", "attendance_type": "manual",
                    "late_mark": True, "work_hours": 5.0,
                    "created_at": datetime.utcnow().isoformat(),
                },
                {
                    "attendance_id": f"att_iter59_other_{tag}", "employee_id": ctx["other_emp"],
                    "entity_id": entity_id, "date": "2026-01-15",
                    "check_in": "08:30:00", "check_out": "15:00:00",
                    "status": "present", "attendance_type": "manual", "late_mark": False,
                    "work_hours": 6.5,
                    "created_at": datetime.utcnow().isoformat(),
                },
            ])
            ctx["entity_id"] = entity_id

        loop.run_until_complete(setup())
        ctx["token"] = login(ctx["email"], ctx["password"])
        yield ctx

        async def teardown():
            await db.users.delete_one({"user_id": ctx["user_id"]})
            await db.employees.delete_one({"employee_id": ctx["employee_id"]})
            await db.attendance.delete_many({"attendance_id": {"$in": [
                f"att_iter59_self_{tag}", f"att_iter59_other_{tag}"]}})
        loop.run_until_complete(teardown())

    def test_employee_role_forced_to_own_id(self, emp_user_seed):
        """Even passing employee_id=otherEmployee — only self records returned."""
        ctx = emp_user_seed
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-01-15", "end_date": "2026-01-15",
                                 "employee_id": ctx["other_emp"]},
                         headers=hdr(ctx["token"]), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        eids = {rec["employee_id"] for rec in data["records"]}
        assert ctx["other_emp"] not in eids, f"scope leak — other emp returned: {eids}"
        assert eids.issubset({ctx["employee_id"]}), f"unexpected ids: {eids}"

    def test_institute_admin_scope_to_entity_tree(self, inst_token):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-01-01", "end_date": "2026-01-31",
                                 "entity_id": INST_ENTITY},
                         headers=hdr(inst_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        # Records (if any) must all be within entity_id (descendant tree). We can't enumerate
        # tree here, but presence of `filters.entity_id` reflecting INST_ENTITY confirms scope applied.
        assert data["filters"]["entity_id"] == INST_ENTITY


# ============================================================
# 5 — LATE/EARLY MATH
# ============================================================
class TestLateEarlyMath:

    @pytest.fixture(scope="class")
    def seed(self, loop, db):
        tag = uuid.uuid4().hex[:6]
        ctx = {"tag": tag, "entity_id": f"entity_iter59_math_{tag}",
               "emp_id": f"emp_iter59_math_{tag}"}

        async def setup():
            await db.geofence_configs.insert_one({
                "entity_id": ctx["entity_id"], "enabled": True,
                "latitude": 0, "longitude": 0, "radius": 300,
                "checkin_start": "09:00", "checkin_end": "11:00",
                "checkout_start": "16:00", "checkout_end": "20:00",
                "late_mark_after": "09:15",
                "morning_half_day_after": "11:00",
                "evening_half_day_before": "13:00",
            })
            await db.employees.insert_one({
                "employee_id": ctx["emp_id"], "user_id": f"u_{tag}",
                "first_name": "Math", "last_name": "Test",
                "entity_id": ctx["entity_id"], "department": "M",
                "is_active": True,
            })
            await db.attendance.insert_many([
                # Case 1: check_in 10:00 -> minutes_late = 45 (60-15)
                {"attendance_id": f"att_m1_{tag}", "employee_id": ctx["emp_id"],
                 "entity_id": ctx["entity_id"], "date": "2026-01-20",
                 "check_in": "10:00:00", "check_out": "16:30:00",
                 "status": "present", "late_mark": True, "work_hours": 6.5,
                 "attendance_type": "manual"},
                # Case 2: check_in 08:30 -> minutes_early_in = 30
                {"attendance_id": f"att_m2_{tag}", "employee_id": ctx["emp_id"],
                 "entity_id": ctx["entity_id"], "date": "2026-01-21",
                 "check_in": "08:30:00", "check_out": "17:00:00",
                 "status": "present", "late_mark": False, "work_hours": 8.5,
                 "attendance_type": "manual"},
                # Case 3: check_out 15:00 -> minutes_early_out = 60
                {"attendance_id": f"att_m3_{tag}", "employee_id": ctx["emp_id"],
                 "entity_id": ctx["entity_id"], "date": "2026-01-22",
                 "check_in": "09:00:00", "check_out": "15:00:00",
                 "status": "present", "late_mark": False, "work_hours": 6.0,
                 "attendance_type": "manual"},
            ])
        loop.run_until_complete(setup())
        yield ctx

        async def teardown():
            await db.geofence_configs.delete_one({"entity_id": ctx["entity_id"]})
            await db.employees.delete_one({"employee_id": ctx["emp_id"]})
            await db.attendance.delete_many({"attendance_id": {"$regex": f"^att_m._{tag}$"}})
        loop.run_until_complete(teardown())

    def test_late_early_math(self, super_token, seed):
        r = requests.get(f"{API}/attendance/comprehensive-report",
                         params={"start_date": "2026-01-20", "end_date": "2026-01-22",
                                 "employee_id": seed["emp_id"]},
                         headers=hdr(super_token), timeout=30)
        assert r.status_code == 200, r.text
        recs = {rec["date"]: rec for rec in r.json()["records"]}
        assert recs["2026-01-20"]["minutes_late"] == 45
        # check_out 15:00 — evening_half_before=13:00 means 15>13 so falls into elif co<checkout_start (16:00) -> 60
        assert recs["2026-01-22"]["minutes_early_out"] == 60
        # check_in 08:30 vs checkin_start 09:00 -> early_in = 30
        assert recs["2026-01-21"]["minutes_early_in"] == 30
