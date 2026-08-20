"""Iter 81 — Face-verification exemption (GPS-only attendance) + face endpoint regression.

Covers:
  PUT    /api/face/exemption/{employee_id}      (on / off, permissions, scope)
  GET    /api/face/exemptions                   (list, scope filter)
  GET    /api/face/status/{employee_id}         (face_exempt flag)
  GET    /api/face/my-exemption                 (employee self)
  POST   /api/attendance/face-geo-checkin       (GPS-only for exempt; 400 for non-exempt w/o descriptor;
                                                 descriptor match / mismatch regression)
  POST   /api/face/register, /api/face/approve, GET /api/face/registrations,
  DELETE /api/face/registration/{employee_id}, POST /api/face/cleanup-duplicates
"""
import os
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
INST_ADMIN = ("inst.admin@sginstitute.in", "admin123")
EMP = ("test_emp_bd_8d06f5@example.com", "empNew78!")
EMP_ID = "EMPE294D70E"
ENTITY = "entity_a1b1dc51"

CAMPUS = {"latitude": 16.745, "longitude": 74.3827, "accuracy": 15}
IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime.now(IST).strftime("%Y-%m-%d")

DESC_MATCH = [0.5] * 128
DESC_MISMATCH = [-0.5] * 128

_benv = dotenv_values("/app/backend/.env")
_mc = MongoClient(_benv["MONGO_URL"])
mdb = _mc[_benv["DB_NAME"]]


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


def clear_today_attendance():
    mdb.attendance.delete_many({"employee_id": EMP_ID, "date": TODAY})


def set_exempt_db(value):
    mdb.employees.update_one({"employee_id": EMP_ID}, {"$set": {"face_exempt": value}})


@pytest.fixture(scope="session")
def admin():
    s, _ = _login(*ADMIN)
    return s


@pytest.fixture(scope="session")
def inst_admin():
    s, _ = _login(*INST_ADMIN)
    return s


@pytest.fixture(scope="session")
def emp():
    s, _ = _login(*EMP)
    return s


@pytest.fixture(scope="session")
def branch_admin():
    """No genuine branch_admin/institute_admin user exists in the DB (inst.admin@sginstitute.in
    is role='admin', which legitimately bypasses subtree scoping). Seed a temporary
    branch_admin scoped to entity_a1b1dc51 to exercise the scope-enforcement path."""
    src = mdb.users.find_one({"email": "inst.admin@sginstitute.in"}, {"_id": 0})
    if not src:
        pytest.skip("inst.admin seed user missing")
    doc = dict(src)
    doc.update({"user_id": "user_test_branch_admin_i81",
                "email": "test_branch_admin_i81@sginstitute.in",
                "name": "TEST_ Branch Admin",
                "role": "branch_admin",
                "entity_id": ENTITY})
    mdb.users.delete_one({"email": doc["email"]})
    mdb.users.insert_one(doc)
    s, _ = _login(doc["email"], "admin123")
    yield s
    mdb.users.delete_one({"email": doc["email"]})


@pytest.fixture(scope="session")
def out_of_scope_employee():
    row = mdb.employees.find_one({"entity_id": "entity_5b6eba04"}, {"_id": 0, "employee_id": 1})
    if not row:
        pytest.skip("no employee outside entity_a1b1dc51 found")
    return row["employee_id"]


@pytest.fixture(scope="session", autouse=True)
def final_cleanup():
    yield
    clear_today_attendance()
    mdb.employees.update_one({"employee_id": EMP_ID},
                             {"$set": {"face_exempt": False, "face_registered": False},
                              "$unset": {"face_exempt_reason": "", "face_exempt_by": "",
                                         "face_exempt_at": "", "face_registration_id": ""}})
    mdb.face_registrations.delete_many({"employee_id": EMP_ID})


# ==================== Exemption toggle + listing ====================

class TestExemptionToggle:
    def test_enable_exemption(self, admin):
        r = admin.put(f"{API}/face/exemption/{EMP_ID}",
                      json={"exempt": True, "reason": "TEST_ device cannot detect face"}, timeout=60)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["face_exempt"] is True
        assert "GPS" in body["message"]

        doc = mdb.employees.find_one({"employee_id": EMP_ID}, {"_id": 0})
        assert doc.get("face_exempt") is True
        assert doc.get("face_exempt_reason") == "TEST_ device cannot detect face"

    def test_exemption_listed(self, admin):
        r = admin.get(f"{API}/face/exemptions", timeout=60)
        assert r.status_code == 200, r.text
        rows = r.json()
        assert isinstance(rows, list)
        ids = [x["employee_id"] for x in rows]
        assert EMP_ID in ids
        row = next(x for x in rows if x["employee_id"] == EMP_ID)
        assert row.get("face_exempt_reason") == "TEST_ device cannot detect face"
        assert "_id" not in row

    def test_status_reports_exempt(self, admin):
        r = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["face_exempt"] is True

    def test_employee_my_exemption(self, emp):
        r = emp.get(f"{API}/face/my-exemption", timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["face_exempt"] is True

    def test_inst_admin_sees_exemption_in_scope(self, inst_admin):
        r = inst_admin.get(f"{API}/face/exemptions", timeout=60)
        assert r.status_code == 200, r.text
        assert EMP_ID in [x["employee_id"] for x in r.json()]

    def test_disable_exemption(self, admin, emp):
        r = admin.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": False}, timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["face_exempt"] is False

        lst = admin.get(f"{API}/face/exemptions", timeout=60).json()
        assert EMP_ID not in [x["employee_id"] for x in lst]
        st = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60).json()
        assert st["face_exempt"] is False
        assert st.get("face_exempt_reason") in (None, "")
        assert emp.get(f"{API}/face/my-exemption", timeout=60).json()["face_exempt"] is False

    def test_exemption_unknown_employee_404(self, admin):
        r = admin.put(f"{API}/face/exemption/EMP_DOES_NOT_EXIST",
                      json={"exempt": True}, timeout=60)
        assert r.status_code == 404, r.text


# ==================== Permission boundaries ====================

class TestExemptionPermissions:
    def test_employee_cannot_set_exemption(self, emp):
        r = emp.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": True}, timeout=60)
        assert r.status_code == 403, r.text

    def test_employee_cannot_list_exemptions(self, emp):
        r = emp.get(f"{API}/face/exemptions", timeout=60)
        assert r.status_code == 403, r.text

    def test_unauthenticated_rejected(self):
        r = requests.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": True}, timeout=60)
        assert r.status_code in (401, 403), r.text

    def test_branch_admin_out_of_scope_403(self, branch_admin, out_of_scope_employee):
        r = branch_admin.put(f"{API}/face/exemption/{out_of_scope_employee}",
                             json={"exempt": True, "reason": "TEST_scope"}, timeout=60)
        assert r.status_code == 403, r.text
        doc = mdb.employees.find_one({"employee_id": out_of_scope_employee}, {"_id": 0, "face_exempt": 1})
        assert not doc.get("face_exempt")

    def test_branch_admin_exemption_list_scoped(self, branch_admin, admin, out_of_scope_employee):
        admin.put(f"{API}/face/exemption/{out_of_scope_employee}",
                  json={"exempt": True, "reason": "TEST_scope_list"}, timeout=60)
        try:
            r = branch_admin.get(f"{API}/face/exemptions", timeout=60)
            assert r.status_code == 200, r.text
            assert out_of_scope_employee not in [x["employee_id"] for x in r.json()]
        finally:
            admin.put(f"{API}/face/exemption/{out_of_scope_employee}",
                      json={"exempt": False}, timeout=60)

    def test_branch_admin_in_scope_allowed(self, branch_admin, admin):
        r = branch_admin.put(f"{API}/face/exemption/{EMP_ID}",
                             json={"exempt": True, "reason": "TEST_in_scope"}, timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["face_exempt"] is True
        admin.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": False}, timeout=60)

    def test_entity_admin_role_bypasses_scope(self, inst_admin, admin):
        """inst.admin@sginstitute.in has role='admin' → scope check bypassed by design."""
        r = inst_admin.put(f"{API}/face/exemption/{EMP_ID}",
                           json={"exempt": True, "reason": "TEST_in_scope"}, timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["face_exempt"] is True
        # revert
        admin.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": False}, timeout=60)


# ==================== GPS-only attendance for exempt employee ====================

class TestGeoOnlyAttendance:
    def test_exempt_checkin_and_checkout_gps_only(self, admin, emp):
        clear_today_attendance()
        assert admin.put(f"{API}/face/exemption/{EMP_ID}",
                         json={"exempt": True, "reason": "TEST_gps_only"}, timeout=60).status_code == 200

        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["action"] == "check_in"
        assert body["face_exempt"] is True
        assert body["face_match"] is False
        rec = body["record"]
        assert rec["attendance_type"] == "geo_only"
        assert rec["face_verified"] is False
        assert rec["face_exempt"] is True
        assert rec["face_distance"] is None and rec["face_similarity"] is None
        assert rec["inside_geofence"] is True
        assert rec["date"] == TODAY

        stored = mdb.attendance.find_one({"attendance_id": rec["attendance_id"]}, {"_id": 0})
        assert stored is not None
        assert stored["attendance_type"] == "geo_only"
        assert stored["face_verified"] is False
        assert stored["face_exempt"] is True

        # check out
        payload2 = dict(CAMPUS)
        payload2["action"] = "check_out"
        r2 = emp.post(f"{API}/attendance/face-geo-checkin", json=payload2, timeout=90)
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["action"] == "check_out"
        assert b2["face_exempt"] is True
        assert b2["record"]["check_out"] is not None
        assert b2["record"]["checkout_face_verified"] is False
        after = mdb.attendance.find_one({"attendance_id": rec["attendance_id"]}, {"_id": 0})
        assert after["check_out"] is not None
        clear_today_attendance()

    def test_exempt_far_away_still_blocked_by_geofence(self, emp):
        clear_today_attendance()
        payload = {"latitude": 18.5204, "longitude": 73.8567, "accuracy": 15, "action": "check_in"}
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 403, r.text
        assert "away from campus" in r.json().get("detail", "")
        assert mdb.attendance.count_documents({"employee_id": EMP_ID, "date": TODAY}) == 0

    def test_checkout_without_checkin_rejected(self, emp):
        clear_today_attendance()
        payload = dict(CAMPUS)
        payload["action"] = "check_out"
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 400, r.text
        assert "check in first" in r.json().get("detail", "").lower()

    def test_non_exempt_without_descriptor_rejected_400(self, admin, emp):
        """Security boundary: face still required for non-exempt staff."""
        clear_today_attendance()
        assert admin.put(f"{API}/face/exemption/{EMP_ID}", json={"exempt": False},
                         timeout=60).status_code == 200
        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 400, r.text
        assert "Face data missing" in r.json().get("detail", "")
        assert mdb.attendance.count_documents({"employee_id": EMP_ID, "date": TODAY}) == 0

    def test_non_exempt_null_descriptor_rejected_400(self, emp):
        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        payload["descriptor"] = None
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 400, r.text
        assert "Face data missing" in r.json().get("detail", "")


# ==================== Face registration regression + descriptor match ====================

class TestFaceRegistrationRegression:
    def test_hr_register_autoapproves(self, admin):
        mdb.face_registrations.delete_many({"employee_id": EMP_ID})
        r = admin.post(f"{API}/face/register",
                       json={"employee_id": EMP_ID, "descriptor": DESC_MATCH}, timeout=60)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "approved"
        reg_id = body["registration_id"]
        emp_doc = mdb.employees.find_one({"employee_id": EMP_ID}, {"_id": 0})
        assert emp_doc.get("face_registered") is True
        assert emp_doc.get("face_registration_id") == reg_id

        st = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60).json()
        assert st["registered"] is True
        assert st["pending"] is False

    def test_registrations_list_hides_descriptor(self, admin):
        r = admin.get(f"{API}/face/registrations", timeout=60)
        assert r.status_code == 200, r.text
        rows = r.json()
        mine = [x for x in rows if x["employee_id"] == EMP_ID]
        assert mine, "registered employee missing from list"
        assert "descriptor" not in mine[0]
        assert "_id" not in mine[0]
        assert mine[0].get("employee_name")

    def test_invalid_descriptor_length_400(self, admin):
        r = admin.post(f"{API}/face/register",
                       json={"employee_id": EMP_ID, "descriptor": [0.1] * 64}, timeout=60)
        assert r.status_code == 400, r.text

    def test_checkin_with_matching_descriptor(self, emp):
        clear_today_attendance()
        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        payload["descriptor"] = DESC_MATCH
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 200, r.text
        rec = r.json()["record"]
        assert rec["attendance_type"] == "face_geo"
        assert rec["face_verified"] is True
        assert rec["face_exempt"] is False
        assert rec["face_distance"] == 0.0
        clear_today_attendance()

    def test_checkin_with_mismatched_descriptor_403(self, emp):
        clear_today_attendance()
        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        payload["descriptor"] = DESC_MISMATCH
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 403, r.text
        assert "does not match" in r.json().get("detail", "").lower() or \
               "verification failed" in r.json().get("detail", "").lower()
        assert mdb.attendance.count_documents({"employee_id": EMP_ID, "date": TODAY}) == 0

    def test_employee_self_registration_creates_pending_then_approve(self, emp, admin):
        mdb.face_registrations.delete_many({"employee_id": EMP_ID})
        r = emp.post(f"{API}/face/register",
                     json={"employee_id": EMP_ID, "descriptor": DESC_MATCH}, timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "pending"
        reg_id = r.json()["registration_id"]

        # duplicate pending blocked
        dup = emp.post(f"{API}/face/register",
                       json={"employee_id": EMP_ID, "descriptor": DESC_MATCH}, timeout=60)
        assert dup.status_code == 409, dup.text

        # cannot register someone else's face
        other = emp.post(f"{API}/face/register",
                         json={"employee_id": "emp_test_hodcse", "descriptor": DESC_MATCH}, timeout=60)
        assert other.status_code == 403, other.text

        st = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60).json()
        assert st["pending"] is True and st["registered"] is False

        ap = admin.post(f"{API}/face/approve", json={"registration_id": reg_id, "action": "approve"}, timeout=60)
        assert ap.status_code == 200, ap.text
        st2 = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60).json()
        assert st2["registered"] is True
        assert mdb.employees.find_one({"employee_id": EMP_ID})["face_registration_id"] == reg_id

    def test_approve_invalid_action_400(self, admin):
        reg = mdb.face_registrations.find_one({"employee_id": EMP_ID})
        r = admin.post(f"{API}/face/approve",
                       json={"registration_id": reg["registration_id"], "action": "maybe"}, timeout=60)
        assert r.status_code == 400, r.text

    def test_approve_unknown_registration_404(self, admin):
        r = admin.post(f"{API}/face/approve",
                       json={"registration_id": "face_doesnotexist", "action": "approve"}, timeout=60)
        assert r.status_code == 404, r.text

    def test_cleanup_duplicates(self, admin):
        r = admin.post(f"{API}/face/cleanup-duplicates", timeout=120)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "duplicate_count" in body and isinstance(body["affected_employees"], list)
        # no employee should have >1 approved record afterwards
        agg = list(mdb.face_registrations.aggregate([
            {"$match": {"status": "approved"}},
            {"$group": {"_id": "$employee_id", "c": {"$sum": 1}}},
            {"$match": {"c": {"$gt": 1}}},
        ]))
        assert agg == [], f"duplicates remain: {agg}"

    def test_cleanup_duplicates_forbidden_for_employee(self, emp):
        r = emp.post(f"{API}/face/cleanup-duplicates", timeout=60)
        assert r.status_code == 403, r.text

    def test_delete_registration(self, admin):
        r = admin.delete(f"{API}/face/registration/{EMP_ID}", timeout=60)
        assert r.status_code == 200, r.text
        assert mdb.face_registrations.count_documents({"employee_id": EMP_ID}) == 0
        emp_doc = mdb.employees.find_one({"employee_id": EMP_ID}, {"_id": 0})
        assert emp_doc.get("face_registered") is False
        assert "face_registration_id" not in emp_doc
        st = admin.get(f"{API}/face/status/{EMP_ID}", timeout=60).json()
        assert st["registered"] is False

    def test_non_exempt_no_registration_checkin_400(self, emp):
        clear_today_attendance()
        payload = dict(CAMPUS)
        payload["action"] = "check_in"
        payload["descriptor"] = DESC_MATCH
        r = emp.post(f"{API}/attendance/face-geo-checkin", json=payload, timeout=90)
        assert r.status_code == 400, r.text
        assert "not registered" in r.json().get("detail", "").lower()
