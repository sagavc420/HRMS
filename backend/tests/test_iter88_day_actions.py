"""
Iter 88 — HR day decisions + ALL approved leave types are paid.

1. Every approved leave counts as paid leave (On-Duty / Duty, Medical, Academic, Study,
   Vacation …) unless HR ticked "Leave Without Pay" or the type itself is a without-pay type.
2. HR can decide any day by hand: full-day present, half day (0.5 off the leave balance),
   Leave Without Pay, absent, holiday, weekly off, working-day exception, or reset.
3. INVARIANT after every single action: month days == sum of all buckets, and
   net payable == month days − LWP − absent − late deduction.
"""
import os

import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "http://localhost:8001").rstrip("/")
API = f"{BASE_URL}/api"
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
HOD = {"email": "hod.cse@sginstitute.in", "password": "hod123"}

ENTITY = "entity_act88"
EMP = "EMP_ACT88"
MONTH = "2026-05"          # 31 days; Sundays 3,10,17,24,31
PRESENT = ["01", "02", "04", "13", "14", "15"]


def _db():
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    return MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _wipe(db):
    db.entities.delete_many({"entity_id": ENTITY})
    db.employees.delete_many({"employee_id": EMP})
    db.attendance.delete_many({"employee_id": EMP})
    db.leave_requests.delete_many({"employee_id": EMP})
    db.leave_balances.delete_many({"employee_id": EMP})
    db.month_holidays.delete_many({"entity_id": ENTITY})
    db.entity_payroll_policy.delete_many({"entity_id": ENTITY})
    db.monthly_attendance_approvals.delete_many({"entity_id": ENTITY})


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{API}/auth/login", json=SUPER)
    assert r.status_code == 200, r.text
    s.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
    return s


@pytest.fixture(scope="module", autouse=True)
def seed():
    db = _db()
    _wipe(db)
    db.entities.insert_one({"entity_id": ENTITY, "name": "Day Action Institute", "code": "ACT88",
                            "type": "Institute", "level": 1, "ancestors": []})
    db.employees.insert_one({
        "employee_id": EMP, "entity_id": ENTITY, "first_name": "Virat", "last_name": "Giri",
        "email": "act88@example.com", "department": "CSE", "designation": "Lecturer",
        "category": "Teaching", "salary_type": "consolidated", "consolidated_salary": 31000,
        "is_active": True})
    for d in PRESENT:
        db.attendance.insert_one({"attendance_id": f"att88_{d}", "employee_id": EMP,
                                  "entity_id": ENTITY, "date": f"{MONTH}-{d}", "status": "present"})
    db.leave_requests.insert_many([
        # none of these types were in the old PAID_LEAVE_TYPES whitelist
        {"leave_id": "lv88_duty", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "On-Duty",
         "start_date": f"{MONTH}-05", "end_date": f"{MONTH}-05", "days": 1.0, "status": "approved"},
        {"leave_id": "lv88_med", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Medical Leave",
         "start_date": f"{MONTH}-06", "end_date": f"{MONTH}-07", "days": 2.0, "status": "approved"},
        {"leave_id": "lv88_aca", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Academic Leave",
         "start_date": f"{MONTH}-08", "end_date": f"{MONTH}-08", "days": 1.0, "status": "approved"},
        # genuinely unpaid: ticked LWP at approval, and a without-pay type
        {"leave_id": "lv88_lwp1", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Casual Leave",
         "start_date": f"{MONTH}-11", "end_date": f"{MONTH}-11", "days": 1.0, "status": "approved",
         "lwp": True, "paid_days": 0.0, "unpaid_days": 1.0},
        {"leave_id": "lv88_lwp2", "employee_id": EMP, "entity_id": ENTITY,
         "leave_type": "Leave Without Pay", "start_date": f"{MONTH}-12", "end_date": f"{MONTH}-12",
         "days": 1.0, "status": "approved"},
    ])
    db.leave_balances.insert_one({"employee_id": EMP, "leave_type": "Casual Leave",
                                  "total": 12, "used": 0, "balance": 12})
    db.entity_payroll_policy.insert_one({"entity_id": ENTITY, "weekly_off_days": [6],
                                         "saturday_rule": "none", "late_to_day_ratio": 3})
    yield
    _wipe(_db())


def _row(admin):
    r = admin.get(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}")
    assert r.status_code == 200, r.text
    data = r.json()
    row = next((p for p in data["preview"] if p["employee_id"] == EMP), None)
    assert row, "employee missing from preview"
    # THE invariant the whole feature exists for
    buckets = (row["present_days"] + row["approved_leave_days"] + row["lwp_days"]
               + row["paid_holidays"] + row["week_off_days"] + row["absent_days"])
    assert round(buckets, 1) == row["month_days"], f"days do not tally: {row['tally_equation']}"
    assert row["accounted_days"] == row["month_days"]
    expected_pay = max(0.0, round(row["month_days"] - row["lwp_days"] - row["absent_days"]
                                  - row["late_deduction"], 1))
    assert row["payable_days"] == expected_pay, row["payable_equation"]
    return data, row


def _act(admin, action, dates, **kw):
    return admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/day-action",
                      json={"action": action, "dates": dates, "employee_id": EMP, **kw})


class TestAllLeaveTypesArePaid:
    def test_duty_medical_academic_count_as_paid_leave(self, admin):
        _, row = _row(admin)
        assert row["month_days"] == 31
        assert row["week_off_days"] == 5
        assert row["present_days"] == 6.0
        assert row["approved_leave_days"] == 4.0, row["leave_by_type"]   # 1 duty + 2 medical + 1 academic
        assert row["lwp_days"] == 2.0
        assert row["absent_days"] == 14.0
        assert row["payable_days"] == 15.0                               # 31 − 2 LWP − 14 absent

    def test_leave_split_shows_every_category(self, admin):
        _, row = _row(admin)
        lbt = row["leave_by_type"]
        assert lbt.get("On-Duty") == 1.0
        assert lbt.get("Medical Leave") == 2.0
        assert lbt.get("Academic Leave") == 1.0
        assert lbt.get("Leave Without Pay") == 2.0
        codes = row["day_codes"].split("|")
        assert codes[4] == "L" and codes[5] == "L" and codes[6] == "L" and codes[7] == "L"
        assert codes[10] == "LWP" and codes[11] == "LWP"


class TestHrDayDecisions:
    def test_mark_full_day_present(self, admin):
        r = _act(admin, "present", [f"{MONTH}-18", f"{MONTH}-19"])
        assert r.status_code == 200, r.text
        assert r.json()["applied"] == 2
        _, row = _row(admin)
        assert row["present_days"] == 8.0
        assert row["absent_days"] == 12.0
        assert row["payable_days"] == 17.0
        assert f"{MONTH}-18" in row["manual_dates"]
        # no leave balance was touched
        bal = _db().leave_balances.find_one({"employee_id": EMP, "leave_type": "Casual Leave"})
        assert bal["used"] == 0

    def test_mark_half_day_deducts_half_from_leave_balance(self, admin):
        r = _act(admin, "half_day", [f"{MONTH}-20"], leave_type="Casual Leave",
                 reason="left after lunch")
        assert r.status_code == 200, r.text
        _, row = _row(admin)
        assert row["present_days"] == 8.5
        assert row["approved_leave_days"] == 4.5
        assert row["absent_days"] == 11.0
        assert row["payable_days"] == 18.0
        assert row["day_codes"].split("|")[19] == "HP+HL"
        bal = _db().leave_balances.find_one({"employee_id": EMP, "leave_type": "Casual Leave"})
        assert bal["used"] == 0.5 and bal["balance"] == 11.5

    def test_mark_lwp(self, admin):
        r = _act(admin, "lwp", [f"{MONTH}-21"])
        assert r.status_code == 200, r.text
        _, row = _row(admin)
        assert row["lwp_days"] == 3.0
        assert row["absent_days"] == 10.0
        assert row["payable_days"] == 18.0                  # 31 − 3 − 10
        bal = _db().leave_balances.find_one({"employee_id": EMP, "leave_type": "Casual Leave"})
        assert bal["used"] == 0.5                            # LWP never touches the balance

    def test_mark_absent_records_the_decision(self, admin):
        before = _row(admin)[1]["absent_days"]
        r = _act(admin, "absent", [f"{MONTH}-22"], reason="no information")
        assert r.status_code == 200, r.text
        _, row = _row(admin)
        assert row["absent_days"] == before                  # it was already unpaid, now on record
        rec = _db().attendance.find_one({"employee_id": EMP, "date": f"{MONTH}-22"})
        assert rec["status"] == "absent" and rec["hr_day_action"]["action"] == "absent"
        assert f"{MONTH}-22" in row["manual_dates"]

    def test_reset_gives_the_leave_balance_back(self, admin):
        r = _act(admin, "clear", [f"{MONTH}-20"])
        assert r.status_code == 200, r.text
        _, row = _row(admin)
        assert row["present_days"] == 8.0
        assert row["approved_leave_days"] == 4.0
        bal = _db().leave_balances.find_one({"employee_id": EMP, "leave_type": "Casual Leave"})
        assert bal["used"] == 0 and bal["balance"] == 12

    def test_cannot_override_a_normally_approved_leave(self, admin):
        r = _act(admin, "present", [f"{MONTH}-06"])          # inside the Medical Leave
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["applied"] == 0
        assert d["blocked"] and "Medical Leave" in d["blocked"][0]["reason"]
        _, row = _row(admin)
        assert row["approved_leave_days"] == 4.0             # untouched

    def test_validation_and_permissions(self, admin):
        assert _act(admin, "teleport", [f"{MONTH}-18"]).status_code == 400
        assert _act(admin, "present", ["2026-06-01"]).status_code == 400
        assert _act(admin, "present", []).status_code == 400
        assert _act(admin, "present", ["18-05-2026"]).status_code == 400
        hod = requests.Session()
        hod.headers.update({"Content-Type": "application/json"})
        tok = hod.post(f"{API}/auth/login", json=HOD).json()["access_token"]
        hod.headers.update({"Authorization": f"Bearer {tok}"})
        r = hod.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/day-action",
                     json={"action": "present", "dates": [f"{MONTH}-18"], "employee_id": EMP})
        assert r.status_code == 403


class TestSeparateWeeklyOffAndHolidayCalendars:
    def test_mark_an_extra_weekly_off(self, admin):
        before = _row(admin)[1]
        r = _act(admin, "weekly_off", [f"{MONTH}-25"], label="Weekly Off")
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert row["week_off_days"] == before["week_off_days"] + 1
        assert row["absent_days"] == before["absent_days"] - 1
        assert f"{MONTH}-25" in data["marked_week_off_dates"]
        assert f"{MONTH}-25" not in data["holiday_dates"]      # never both

    def test_mark_a_holiday_separately(self, admin):
        before = _row(admin)[1]
        r = _act(admin, "holiday", [f"{MONTH}-26"], label="Institute Day")
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert row["paid_holidays"] == before["paid_holidays"] + 1
        assert row["week_off_days"] == before["week_off_days"]
        assert f"{MONTH}-26" in data["holiday_dates"]
        assert f"{MONTH}-26" not in data["week_off_dates"]

    def test_policy_sunday_can_become_a_working_day(self, admin):
        data0, before = _row(admin)
        assert f"{MONTH}-03" in data0["policy_week_off_dates"]
        r = _act(admin, "working_day", [f"{MONTH}-03"])
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert f"{MONTH}-03" in data["working_day_dates"]
        assert f"{MONTH}-03" not in data["week_off_dates"]
        assert row["week_off_days"] == before["week_off_days"] - 1
        assert row["absent_days"] == before["absent_days"] + 1
        assert row["day_codes"].split("|")[2] == "A"

    def test_working_day_can_be_restored_to_weekly_off(self, admin):
        r = _act(admin, "weekly_off", [f"{MONTH}-03"])
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert f"{MONTH}-03" in data["week_off_dates"]
        assert f"{MONTH}-03" not in data["working_day_dates"]
        assert row["day_codes"].split("|")[2] == "WO"

    def test_locked_month_blocks_day_actions(self, admin):
        assert admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/approve",
                          json={}).status_code == 200
        assert _act(admin, "present", [f"{MONTH}-27"]).status_code == 409
        assert admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/unlock").status_code == 200
        assert _act(admin, "present", [f"{MONTH}-27"]).status_code == 200
        _row(admin)
