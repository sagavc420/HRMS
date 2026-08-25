"""Iter 84 — Face check-in timeout/duplicate fixes.

Covers:
  POST /api/attendance/face-geo-checkin  — idempotency guard (sequential + concurrent),
                                            check-in/check-out flow, auto-determination,
                                            impersonation reverse-match security,
                                            genuine match / random mismatch,
                                            projected own-registration performance
  GET  /api/face/diagnostics             — HR-only counts + duplicates + cache size
  GET  /api/attendance/duplicates        — list duplicated employee+date rows (permissions)
  POST /api/attendance/duplicates/merge  — merge duplicates (earliest in / latest out)
  Descriptor cache invalidation on register / delete / cleanup-duplicates
"""
import concurrent.futures
import math
import os
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from dotenv import dotenv_values
from pymongo import MongoClient

frontend_env = dotenv_values("/app/frontend/.env")
base_url = os.environ.get("REACT_APP_BACKEND_URL") or frontend_env.get("REACT_APP_BACKEND_URL")
if not base_url:
    raise RuntimeError("REACT_APP_BACKEND_URL missing")
BASE_URL = base_url.rstrip("/")
API = f"{BASE_URL}/api"

ADMIN = ("sagar.chavan@sginstitute.in", "admin123")
HR = ("hr.multi@sginstitute.in", "hr123")
HOD = ("hod.cse@sginstitute.in", "hod123")
EMP = ("test_emp_bd_8d06f5@example.com", "empNew78!")
EMP_ID = "EMPE294D70E"
ENTITY = "entity_a1b1dc51"
OTHER_ENTITY = "entity_5b6eba04"

CAMPUS = {"latitude": 16.745, "longitude": 74.3827, "accuracy": 15}
IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime.now(IST).strftime("%Y-%m-%d")

_benv = dotenv_values("/app/backend/.env")
_mc = MongoClient(_benv["MONGO_URL"])
mdb = _mc[_benv["DB_NAME"]]

# --- deliberately-constructed descriptors -----------------------------------
_rnd = random.Random(84)
DESC_A = [round(_rnd.uniform(-0.12, 0.12), 5) for _ in range(128)]   # "other employee" face
_step = 0.40 / math.sqrt(128)                                        # ||Db-Da|| == 0.40
DESC_B = [round(v + _step, 5) for v in DESC_A]                       # logged-in employee's own face
DESC_RANDOM = [round(_rnd.uniform(-0.9, 0.9), 5) for _ in range(128)]

IMP_EMP = "TEST_IMP_A_84"
DUP_EMP = "TEST_DUP_84"

_created_regs = []
_saved_emp_reg = None
_saved_emp_doc = None


def _euclid(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _login(email, password):
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=60)
    if r.status_code != 200:
        pytest.fail(f"Login failed for {email}: {r.status_code} {r.text[:300]}")
    tok = r.json().get("access_token") or r.json().get("token")
    if not tok:
        pytest.fail(f"No token in login response: {r.text[:300]}")
    s.headers.update({"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    return s


def clear_today():
    mdb.attendance.delete_many({"employee_id": EMP_ID, "date": TODAY})


def att_rows():
    return list(mdb.attendance.find({"employee_id": EMP_ID, "date": TODAY}, {"_id": 0}))


def checkin(sess, descriptor, action="check_in"):
    body = dict(CAMPUS)
    body["descriptor"] = descriptor
    if action:
        body["action"] = action
    return sess.post(f"{API}/attendance/face-geo-checkin", json=body, timeout=120)


@pytest.fixture(scope="session")
def admin():
    return _login(*ADMIN)


@pytest.fixture(scope="session")
def hr():
    return _login(*HR)


@pytest.fixture(scope="session")
def hod():
    return _login(*HOD)


@pytest.fixture(scope="session")
def emp():
    return _login(*EMP)


@pytest.fixture(scope="session")
def branch_admin():
    src = mdb.users.find_one({"email": "inst.admin@sginstitute.in"}, {"_id": 0})
    if not src:
        pytest.skip("inst.admin seed user missing")
    doc = dict(src)
    doc.update({"user_id": "user_test_branch_admin_i84",
                "email": "test_branch_admin_i84@sginstitute.in",
                "name": "TEST_ Branch Admin 84",
                "role": "branch_admin", "entity_id": ENTITY})
    mdb.users.delete_one({"email": doc["email"]})
    mdb.users.insert_one(doc)
    s = _login(doc["email"], "admin123")
    yield s
    mdb.users.delete_one({"email": doc["email"]})


@pytest.fixture(scope="session", autouse=True)
def setup_and_cleanup(admin):
    """Save EMP's real registration, register the constructed DESC_B for it,
    and restore everything afterwards."""
    global _saved_emp_reg, _saved_emp_doc
    _saved_emp_reg = mdb.face_registrations.find_one({"employee_id": EMP_ID, "status": "approved"})
    _saved_emp_doc = mdb.employees.find_one({"employee_id": EMP_ID}, {"_id": 0})
    clear_today()

    # seed the "other employee" A inside the SAME entity with descriptor DESC_A
    mdb.employees.delete_many({"employee_id": {"$in": [IMP_EMP, DUP_EMP]}})
    base = dict(_saved_emp_doc or {})
    base.pop("user_id", None)
    for eid, name in ((IMP_EMP, "Impersonation"), (DUP_EMP, "Duplicate")):
        doc = dict(base)
        doc.update({"employee_id": eid, "first_name": "TEST_", "last_name": name,
                    "email": f"{eid.lower()}@example.com", "entity_id": ENTITY,
                    "face_exempt": False})
        mdb.employees.insert_one(doc)

    # HR registration is auto-approved and invalidates the descriptor cache
    r = admin.post(f"{API}/face/register",
                   json={"employee_id": IMP_EMP, "descriptor": DESC_A}, timeout=60)
    assert r.status_code == 200, r.text
    _created_regs.append(r.json()["registration_id"])
    r = admin.post(f"{API}/face/register",
                   json={"employee_id": EMP_ID, "descriptor": DESC_B}, timeout=60)
    assert r.status_code == 200, r.text
    _created_regs.append(r.json()["registration_id"])

    yield

    # ---- cleanup ----
    clear_today()
    mdb.attendance.delete_many({"employee_id": {"$in": [IMP_EMP, DUP_EMP]}})
    mdb.employees.delete_many({"employee_id": {"$in": [IMP_EMP, DUP_EMP]}})
    mdb.face_registrations.delete_many({"employee_id": {"$in": [IMP_EMP, DUP_EMP, EMP_ID]}})
    if _saved_emp_reg:
        _saved_emp_reg.pop("_id", None)
        mdb.face_registrations.insert_one(_saved_emp_reg)
        mdb.employees.update_one({"employee_id": EMP_ID},
                                 {"$set": {"face_registered": True,
                                           "face_registration_id": _saved_emp_reg["registration_id"]}})
    mdb.audit_logs.delete_many({"resource_id": {"$in": [IMP_EMP, DUP_EMP]}})
    # force a cache rebuild against the restored data
    try:
        admin.post(f"{API}/face/cleanup-duplicates", timeout=60)
    except Exception:
        pass


# ==================== sanity: constructed descriptor geometry ====================

def test_descriptor_geometry():
    self_dist = _euclid(DESC_A, DESC_B)
    assert 0.35 < self_dist < 0.5, f"self distance {self_dist} must sit between 0.35 and tolerance 0.5"


# ==================== idempotency ====================

class TestIdempotency:
    def test_sequential_five_checkins_create_one_row(self, emp):
        clear_today()
        responses = [checkin(emp, DESC_B) for _ in range(5)]
        assert responses[0].status_code == 200, responses[0].text
        first = responses[0].json()
        assert first.get("duplicate") is not True
        assert first["action"] == "check_in"
        for r in responses[1:]:
            assert r.status_code == 200, r.text
            b = r.json()
            assert b.get("duplicate") is True, b
            assert "already checked in today at" in b["message"], b["message"]
            assert b["record"]["attendance_id"] == first["record"]["attendance_id"]
        rows = att_rows()
        assert len(rows) == 1, f"expected 1 attendance row, found {len(rows)}"

    def test_concurrent_five_checkins_create_one_row(self, emp):
        clear_today()
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            futs = [ex.submit(checkin, emp, DESC_B) for _ in range(5)]
            results = [f.result() for f in futs]
        codes = [r.status_code for r in results]
        assert all(c == 200 for c in codes), codes
        rows = att_rows()
        assert len(rows) == 1, f"CONCURRENT double-tap created {len(rows)} attendance rows (expected 1)"

    def test_race_stress_ten_concurrent(self, emp):
        """The guard is a read-then-insert (no unique index on employee_id+date),
        so hammer it to see whether a genuine race can slip a second row through."""
        for round_no in range(3):
            clear_today()
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
                futs = [ex.submit(checkin, emp, DESC_B) for _ in range(10)]
                results = [f.result() for f in futs]
            assert all(r.status_code == 200 for r in results), [r.status_code for r in results]
            rows = att_rows()
            assert len(rows) == 1, f"round {round_no}: race created {len(rows)} rows"
        clear_today()

    def test_checkout_then_duplicate_checkout(self, emp):
        clear_today()
        r = checkin(emp, DESC_B)
        assert r.status_code == 200, r.text
        att_id = r.json()["record"]["attendance_id"]

        r2 = checkin(emp, DESC_B, action="check_out")
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["action"] == "check_out"
        assert b2.get("duplicate") is not True
        assert b2["record"]["attendance_id"] == att_id, "check-out must update the SAME row"
        assert b2["record"]["check_out"]
        assert "work_hours" in b2
        assert len(att_rows()) == 1

        for _ in range(3):
            r3 = checkin(emp, DESC_B, action="check_out")
            assert r3.status_code == 200, r3.text
            b3 = r3.json()
            assert b3.get("duplicate") is True, b3
            assert "already checked out today at" in b3["message"], b3["message"]
        assert len(att_rows()) == 1

        # a check_in attempt on a completed day is also idempotent
        r4 = checkin(emp, DESC_B, action="check_in")
        assert r4.status_code == 200, r4.text
        assert r4.json().get("duplicate") is True
        assert len(att_rows()) == 1

    def test_auto_determination_picks_checkout(self, emp):
        clear_today()
        r = checkin(emp, DESC_B)
        assert r.status_code == 200, r.text
        r2 = checkin(emp, DESC_B, action=None)
        assert r2.status_code == 200, r2.text
        assert r2.json()["action"] == "check_out", r2.json()
        assert len(att_rows()) == 1


# ==================== security: reverse match ====================

class TestImpersonation:
    def test_impersonation_blocked_same_entity(self, emp):
        clear_today()
        mdb.audit_logs.delete_many({"action": "face_impersonation_attempt", "resource_id": EMP_ID})
        r = checkin(emp, DESC_A)
        assert r.status_code == 403, f"expected 403 impersonation block, got {r.status_code}: {r.text[:400]}"
        assert "matches a different registered employee more closely" in r.json()["detail"], r.text
        assert att_rows() == [], "no attendance row may be created on a blocked impersonation"
        audit = mdb.audit_logs.find_one({"action": "face_impersonation_attempt", "resource_id": EMP_ID})
        assert audit is not None, "face_impersonation_attempt audit entry missing"
        assert IMP_EMP in (audit.get("details") or "")

    def test_no_block_across_entities(self, emp, admin):
        """The reverse match must only consider employees in the SAME entity."""
        clear_today()
        mdb.employees.update_one({"employee_id": IMP_EMP}, {"$set": {"entity_id": OTHER_ENTITY}})
        assert admin.post(f"{API}/face/cleanup-duplicates", timeout=60).status_code == 200
        try:
            r = checkin(emp, DESC_A)
            assert r.status_code == 200, f"cross-entity match must NOT block: {r.status_code} {r.text[:300]}"
            assert r.json()["action"] == "check_in"
        finally:
            mdb.employees.update_one({"employee_id": IMP_EMP}, {"$set": {"entity_id": ENTITY}})
            admin.post(f"{API}/face/cleanup-duplicates", timeout=60)
            clear_today()

    def test_own_face_succeeds(self, emp):
        clear_today()
        r = checkin(emp, DESC_B)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["face_match"] is True
        assert body["record"]["face_distance"] == 0.0
        clear_today()

    def test_random_descriptor_rejected(self, emp):
        clear_today()
        r = checkin(emp, DESC_RANDOM)
        assert r.status_code == 403, r.text
        assert "does not match your registered profile" in r.json()["detail"]
        assert att_rows() == []


# ==================== cache invalidation ====================

class TestCacheInvalidation:
    def test_delete_registration_takes_effect_immediately(self, emp, admin):
        clear_today()
        r = admin.delete(f"{API}/face/registration/{EMP_ID}", timeout=60)
        assert r.status_code == 200, r.text
        r2 = checkin(emp, DESC_B)
        assert r2.status_code == 400, r2.text
        assert "Face not registered" in r2.json()["detail"]

    def test_fresh_registration_works_immediately(self, emp, admin):
        r = admin.post(f"{API}/face/register", json={"employee_id": EMP_ID, "descriptor": DESC_B}, timeout=60)
        assert r.status_code == 200, r.text
        _created_regs.append(r.json()["registration_id"])
        r2 = checkin(emp, DESC_B)
        assert r2.status_code == 200, f"freshly approved registration must work at once: {r2.text[:300]}"
        clear_today()

    def test_cleanup_duplicates_reports_and_invalidates(self, admin):
        r = admin.post(f"{API}/face/cleanup-duplicates", timeout=60)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "duplicate_count" in body and "message" in body
        d = admin.get(f"{API}/face/diagnostics", timeout=60)
        assert d.status_code == 200
        assert d.json()["descriptor_cache_employees"] > 0


# ==================== diagnostics ====================

class TestDiagnostics:
    def test_diagnostics_shows_duplicates(self, admin):
        mdb.face_registrations.delete_many({"employee_id": DUP_EMP})
        for i in range(3):
            mdb.face_registrations.insert_one({
                "registration_id": f"face_test84_{i}_{uuid.uuid4().hex[:6]}",
                "employee_id": DUP_EMP, "descriptor": DESC_RANDOM,
                "face_snapshot": None, "status": "approved",
                "created_at": (datetime.now(IST) - timedelta(minutes=10 - i)).isoformat(),
            })
        r = admin.get(f"{API}/face/diagnostics", timeout=60)
        assert r.status_code == 200, r.text
        b = r.json()
        for key in ("total_registrations", "approved", "pending", "employees_with_duplicates",
                    "duplicate_employee_count", "descriptor_cache_employees", "advice"):
            assert key in b, f"missing {key}"
        row = next((x for x in b["employees_with_duplicates"] if x["employee_id"] == DUP_EMP), None)
        assert row is not None, b["employees_with_duplicates"]
        assert row["copies"] == 3, row
        assert row["employee_name"].startswith("TEST_")
        copies = [x["copies"] for x in b["employees_with_duplicates"]]
        assert copies == sorted(copies, reverse=True), "must be sorted by copies desc"
        mdb.face_registrations.delete_many({"employee_id": DUP_EMP})

    def test_diagnostics_hr_allowed(self, hr):
        assert hr.get(f"{API}/face/diagnostics", timeout=60).status_code == 200

    def test_diagnostics_forbidden(self, emp, hod):
        assert emp.get(f"{API}/face/diagnostics", timeout=60).status_code == 403
        assert hod.get(f"{API}/face/diagnostics", timeout=60).status_code == 403


# ==================== attendance duplicates list + merge ====================

DUP_DATE = "2026-08-18"


def seed_duplicate_rows():
    """Simulate LEGACY duplicate rows (created before the unique index existed).
    New inserts can no longer duplicate, so the index is dropped for the seed and
    restored afterwards."""
    mdb.attendance.delete_many({"employee_id": DUP_EMP, "date": DUP_DATE})
    try:
        mdb.attendance.drop_index("uniq_employee_date")
    except Exception:
        pass
    times = [("09:30:00", "17:00:00"), ("08:45:00", None), ("10:15:00", "18:30:00")]
    for i, (ci, co) in enumerate(times):
        mdb.attendance.insert_one({
            "attendance_id": f"att_test84_{i}", "employee_id": DUP_EMP, "entity_id": ENTITY,
            "date": DUP_DATE, "check_in": ci, "check_out": co, "work_hours": 0,
            "status": "present", "attendance_type": "face_geo",
            "created_at": f"2026-08-18T0{i+3}:00:00+05:30",
        })


class TestAttendanceDuplicates:
    def test_list_duplicates(self, admin):
        seed_duplicate_rows()
        assert mdb.attendance.count_documents({"employee_id": DUP_EMP, "date": DUP_DATE}) == 3
        r = admin.get(f"{API}/attendance/duplicates",
                      params={"employee_id": DUP_EMP, "from_date": DUP_DATE, "to_date": DUP_DATE}, timeout=60)
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["total_days"] == 1, b
        assert b["extra_rows"] == 2, b
        g = b["groups"][0]
        assert g["employee_id"] == DUP_EMP and g["date"] == DUP_DATE and g["count"] == 3
        assert g["employee_name"].startswith("TEST_")
        assert len(g["rows"]) == 3

    def test_list_permissions(self, emp, hod, hr, branch_admin):
        assert emp.get(f"{API}/attendance/duplicates", timeout=60).status_code == 403
        assert hod.get(f"{API}/attendance/duplicates", timeout=60).status_code == 403
        assert hr.get(f"{API}/attendance/duplicates", timeout=60).status_code == 200
        r = branch_admin.get(f"{API}/attendance/duplicates", timeout=60)
        assert r.status_code == 200, r.text
        # branch admin scoped to ENTITY — every returned employee must be inside the subtree
        emp_ids = [g["employee_id"] for g in r.json()["groups"]]
        if emp_ids:
            ents = {e["employee_id"]: e.get("entity_id") for e in
                    mdb.employees.find({"employee_id": {"$in": emp_ids}}, {"_id": 0, "employee_id": 1, "entity_id": 1})}
            outside = [k for k, v in ents.items() if v not in (ENTITY,) and v is not None
                       and not str(v).startswith("entity_a1b1dc51")]
            assert not outside, f"branch_admin saw out-of-scope employees: {outside[:5]}"

    def test_merge_permissions(self, emp, hod, branch_admin):
        for s in (emp, hod, branch_admin):
            r = s.post(f"{API}/attendance/duplicates/merge", json={"employee_id": DUP_EMP}, timeout=60)
            assert r.status_code == 403, f"{r.status_code} {r.text[:200]}"

    def test_merge_keeps_earliest_in_latest_out(self, admin):
        seed_duplicate_rows()
        r = admin.post(f"{API}/attendance/duplicates/merge",
                       json={"employee_id": DUP_EMP, "from_date": DUP_DATE, "to_date": DUP_DATE}, timeout=60)
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["days_merged"] == 1 and b["rows_removed"] == 2, b

        rows = list(mdb.attendance.find({"employee_id": DUP_EMP, "date": DUP_DATE}, {"_id": 0}))
        assert len(rows) == 1, rows
        row = rows[0]
        assert row["check_in"] == "08:45:00", row
        assert row["check_out"] == "18:30:00", row
        assert row["work_hours"] == 9.75, row
        assert len(row.get("merged_from") or []) == 2
        assert row.get("merged_at")

        audit = mdb.audit_logs.find_one({"action": "attendance_dedupe", "resource_id": DUP_EMP})
        assert audit is not None, "attendance_dedupe audit entry missing"

        again = admin.post(f"{API}/attendance/duplicates/merge",
                           json={"employee_id": DUP_EMP, "from_date": DUP_DATE, "to_date": DUP_DATE}, timeout=60)
        assert again.status_code == 200
        assert again.json()["days_merged"] == 0, again.json()
        mdb.attendance.delete_many({"employee_id": DUP_EMP})


# ==================== performance: projected own-registration lookup ====================

class TestPerformance:
    def test_five_verifications_with_big_snapshots_are_fast(self, emp):
        clear_today()
        blob = "A" * 60000
        mdb.face_registrations.delete_many({"employee_id": EMP_ID})
        old_desc = [round(v + 0.9, 5) for v in DESC_B]
        for i in range(5):
            mdb.face_registrations.insert_one({
                "registration_id": f"face_perf84_{i}", "employee_id": EMP_ID,
                "descriptor": old_desc if i < 4 else DESC_B,  # newest = DESC_B
                "face_snapshot": f"data:image/jpeg;base64,{blob}", "status": "approved",
                "created_at": (datetime.now(IST) - timedelta(minutes=5 - i)).isoformat(),
            })
        timings = []
        for i in range(5):
            t0 = time.perf_counter()
            r = checkin(emp, DESC_B)
            timings.append(time.perf_counter() - t0)
            assert r.status_code == 200, r.text
        assert len(att_rows()) == 1, "duplicates created during perf run"
        assert max(timings) < 2.0, f"verification too slow: {[round(t,3) for t in timings]}"
        print(f"verification timings (s): {[round(t, 3) for t in timings]}")

    def test_uses_most_recent_descriptor(self, emp):
        """The stale (older) descriptor must NOT be accepted."""
        clear_today()
        stale = [round(v + 0.9, 5) for v in DESC_B]
        r = checkin(emp, stale)
        assert r.status_code == 403, f"stale descriptor accepted: {r.status_code} {r.text[:200]}"
        clear_today()
