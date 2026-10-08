"""
Iter 86 — Full month day tally: every calendar day lands in exactly one bucket.

    month_days = present + paid leave + LWP + holidays + weekly offs + absent
    net payable = month_days − LWP − absent − late deduction

Also covers the configurable weekly-off policy (Sat/Sun rules), the Mark-LWP fix
action, and holiday-source unification with the Monthly Status / Monthly Report tabs.
"""
import os

import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "http://localhost:8001").rstrip("/")
API = f"{BASE_URL}/api"
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}

ENTITY = "entity_tally86"
EMP = "EMP_TALLY86"
MONTH = "2026-04"          # 30 days; Sundays 5,12,19,26 ; Saturdays 4,11,18,25

PRESENT_FULL = ["01", "02", "03", "04", "06", "10", "13", "15", "16", "17", "18",
                "20", "21", "22", "23", "27", "28", "29", "30"]          # 19 days
HALF_PRESENT = "08"                                                       # 0.5 worked
CL_DATE = "07"
HALF_LEAVE = "08"
LWP_DATE = "09"
HOLIDAY = "14"
UNACCOUNTED = "24"


def _db():
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    cli = MongoClient(os.environ["MONGO_URL"])
    return cli[os.environ["DB_NAME"]]


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{API}/auth/login", json=SUPER)
    assert r.status_code == 200, r.text
    tok = r.json().get("token") or r.json().get("access_token")
    s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


@pytest.fixture(scope="module", autouse=True)
def seed():
    db = _db()
    _wipe(db)
    db.entities.insert_one({"entity_id": ENTITY, "name": "Tally Test Institute",
                            "code": "TLY86", "type": "Institute", "level": 1, "ancestors": []})
    db.employees.insert_one({
        "employee_id": EMP, "entity_id": ENTITY, "first_name": "Tally", "last_name": "Tester",
        "email": "tally86@example.com", "department": "CSE", "designation": "Lecturer",
        "category": "Teaching", "salary_type": "consolidated", "consolidated_salary": 30000,
        "is_active": True,
    })
    for d in PRESENT_FULL:
        db.attendance.insert_one({"attendance_id": f"att86_{d}", "employee_id": EMP,
                                  "entity_id": ENTITY, "date": f"{MONTH}-{d}", "status": "present"})
    db.attendance.insert_one({"attendance_id": f"att86_{HALF_PRESENT}", "employee_id": EMP,
                              "entity_id": ENTITY, "date": f"{MONTH}-{HALF_PRESENT}",
                              "status": "present", "half_day": True})
    db.leave_requests.insert_many([
        {"leave_id": "lv86_cl", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Casual Leave",
         "start_date": f"{MONTH}-{CL_DATE}", "end_date": f"{MONTH}-{CL_DATE}", "days": 1.0,
         "status": "approved", "reason": "t"},
        {"leave_id": "lv86_half", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Half Day",
         "start_date": f"{MONTH}-{HALF_LEAVE}", "end_date": f"{MONTH}-{HALF_LEAVE}", "days": 0.5,
         "half_day": True, "half_day_session": "afternoon", "status": "approved", "reason": "t"},
        {"leave_id": "lv86_lwp", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Casual Leave",
         "start_date": f"{MONTH}-{LWP_DATE}", "end_date": f"{MONTH}-{LWP_DATE}", "days": 1.0,
         "status": "approved", "reason": "t", "lwp": True, "paid_days": 0.0, "unpaid_days": 1.0},
    ])
    db.month_holidays.insert_one({"holiday_id": "hol86", "entity_id": ENTITY,
                                  "date": f"{MONTH}-{HOLIDAY}", "label": "Institute Day",
                                  "holiday_type": "institute"})
    db.entity_payroll_policy.insert_one({"entity_id": ENTITY, "weekly_off_days": [6],
                                         "saturday_rule": "2_4", "late_to_day_ratio": 3})
    yield
    _wipe(_db())


def _wipe(db):
    db.entities.delete_many({"entity_id": ENTITY})
    db.employees.delete_many({"employee_id": EMP})
    db.attendance.delete_many({"employee_id": EMP})
    db.leave_requests.delete_many({"employee_id": EMP})
    db.leave_balances.delete_many({"employee_id": EMP})
    db.month_holidays.delete_many({"entity_id": ENTITY})
    db.entity_payroll_policy.delete_many({"entity_id": ENTITY})
    db.monthly_attendance_approvals.delete_many({"entity_id": ENTITY})


def _row(admin, month=MONTH):
    r = admin.get(f"{API}/attendance/monthly-approval/{ENTITY}/{month}")
    assert r.status_code == 200, r.text
    data = r.json()
    row = next((p for p in data["preview"] if p["employee_id"] == EMP), None)
    assert row, f"{EMP} missing from preview"
    return data, row


class TestDayTally:
    def test_calendar_resolution(self, admin):
        data, _ = _row(admin)
        # Sundays (4) + 2nd & 4th Saturday (11, 25) = 6 weekly offs; 1 declared holiday
        assert data["month_days"] == 30
        assert data["week_off_count"] == 6, data["week_off_dates"]
        assert f"{MONTH}-11" in data["week_off_dates"]
        assert f"{MONTH}-25" in data["week_off_dates"]
        assert f"{MONTH}-18" not in data["week_off_dates"]      # 3rd Saturday works
        assert data["holiday_count"] == 1
        assert data["default_working_days"] == 23               # 30 − 6 − 1
        assert data["weekly_off_policy"]["saturday_rule"] == "2_4"

    def test_every_day_is_accounted_for(self, admin):
        _, row = _row(admin)
        assert row["month_days"] == 30
        assert row["present_days"] == 19.5          # 19 full + 0.5 worked on the half-day
        assert row["approved_leave_days"] == 1.5    # 1 CL + 0.5 half day
        assert row["lwp_days"] == 1.0
        assert row["paid_holidays"] == 1
        assert row["week_off_days"] == 6
        assert row["absent_days"] == 1.0            # the 24th
        assert row["accounted_days"] == 30.0
        total = (row["present_days"] + row["approved_leave_days"] + row["lwp_days"]
                 + row["paid_holidays"] + row["week_off_days"] + row["absent_days"])
        assert total == row["month_days"]

    def test_net_payable_formula(self, admin):
        _, row = _row(admin)
        # 30 − 1 LWP − 1 absent = 28
        assert row["payable_days"] == 28.0
        assert "net payable days" in row["payable_equation"]
        assert row["tally_ok"] is False             # 1 unexplained day
        assert row["unexplained_dates"] == [f"{MONTH}-{UNACCOUNTED}"]
        assert row["mismatch_reasons"], row
        assert row["fix_steps"], row

    def test_half_day_overlap_never_loses_a_day(self, admin):
        _, row = _row(admin)
        codes = row["day_codes"].split("|")
        assert codes[int(HALF_PRESENT) - 1] == "HP+HL"
        assert codes[int(HOLIDAY) - 1] == "HO"
        assert codes[int(UNACCOUNTED) - 1] == "A"
        assert codes[4] == "WO"                      # 5 Apr is a Sunday
        assert codes[10] == "WO"                     # 11 Apr is the 2nd Saturday

    def test_leave_split_by_category(self, admin):
        _, row = _row(admin)
        lbt = row["leave_by_type"]
        assert lbt.get("Casual Leave") == 1.0
        assert lbt.get("Half Day") == 0.5
        assert lbt.get("Leave Without Pay") == 1.0

    def test_month_totals_block(self, admin):
        data, _ = _row(admin)
        t = data["totals"]
        assert t["month_days"] == 30
        assert t["week_off_days"] == 6
        assert t["holiday_days"] == 1
        assert t["working_days"] == 23
        assert t["not_tallied"] == 1


class TestFixActions:
    def test_mark_lwp_closes_the_gap(self, admin):
        r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/mark-lwp",
                       json={"employee_id": EMP, "dates": [f"{MONTH}-{UNACCOUNTED}"]})
        assert r.status_code == 200, r.text
        assert r.json()["created"] == 1
        _, row = _row(admin)
        assert row["absent_days"] == 0.0
        assert row["lwp_days"] == 2.0
        assert row["tally_ok"] is True
        assert row["payable_days"] == 28.0           # 30 − 2 LWP − 0 absent
        assert row["unexplained_dates"] == []

    def test_mark_lwp_is_idempotent(self, admin):
        r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/mark-lwp",
                       json={"employee_id": EMP, "dates": [f"{MONTH}-{UNACCOUNTED}"]})
        assert r.status_code == 200, r.text
        assert r.json()["created"] == 0 and r.json()["skipped"] == 1

    def test_mark_lwp_rejects_out_of_month_date(self, admin):
        r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/mark-lwp",
                       json={"employee_id": EMP, "dates": ["2026-05-02"]})
        assert r.status_code == 400

    def test_mark_holiday_converts_an_absent_day(self, admin):
        db = _db()
        db.leave_requests.delete_many({"employee_id": EMP, "lwp": True,
                                       "start_date": f"{MONTH}-{UNACCOUNTED}"})
        r = admin.post(f"{API}/attendance/holidays",
                       params={"entity_id": ENTITY, "holiday_date": f"{MONTH}-{UNACCOUNTED}",
                               "label": "Declared", "holiday_type": "institute"})
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert data["holiday_count"] == 2
        assert row["paid_holidays"] == 2
        assert row["absent_days"] == 0.0
        assert row["tally_ok"] is True
        assert row["payable_days"] == 29.0           # 30 − 1 LWP
        # restore the gap for the remaining tests
        admin.delete(f"{API}/attendance/holidays",
                     params={"entity_id": ENTITY, "holiday_date": f"{MONTH}-{UNACCOUNTED}"})


class TestWeeklyOffPolicy:
    def test_get_policy(self, admin):
        r = admin.get(f"{API}/attendance/weekly-off-policy/{ENTITY}")
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["weekly_off_days"] == [6]
        assert d["saturday_rule"] == "2_4"
        assert "2nd & 4th" in d["text"]

    def test_set_all_saturdays_off(self, admin):
        r = admin.put(f"{API}/attendance/weekly-off-policy/{ENTITY}",
                      json={"weekly_off_days": [6], "saturday_rule": "all"})
        assert r.status_code == 200, r.text
        data, row = _row(admin)
        assert data["week_off_count"] == 8           # 4 Sundays + 4 Saturdays
        assert data["default_working_days"] == 21    # 30 − 8 − 1
        assert row["week_off_days"] == 8
        assert row["accounted_days"] == 30.0

    def test_reject_all_days_off(self, admin):
        r = admin.put(f"{API}/attendance/weekly-off-policy/{ENTITY}",
                      json={"weekly_off_days": [0, 1, 2, 3, 4, 5, 6], "saturday_rule": "none"})
        assert r.status_code == 400

    def test_reject_bad_saturday_rule(self, admin):
        r = admin.put(f"{API}/attendance/weekly-off-policy/{ENTITY}",
                      json={"weekly_off_days": [6], "saturday_rule": "every_other"})
        assert r.status_code == 400

    def test_restore_policy(self, admin):
        r = admin.put(f"{API}/attendance/weekly-off-policy/{ENTITY}",
                      json={"weekly_off_days": [6], "saturday_rule": "2_4"})
        assert r.status_code == 200
        data, _ = _row(admin)
        assert data["week_off_count"] == 6


class TestOverridesAndLock:
    def test_override_rebalances_absent_and_payable(self, admin):
        r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/approve",
                       json={"overrides": [{"employee_id": EMP, "present_days": 20.5}]})
        assert r.status_code == 200, r.text
        snap = next(e for e in r.json()["approval"]["employees_snapshot"]
                    if e["employee_id"] == EMP)
        assert snap["present_days"] == 20.5
        assert snap["absent_days"] == 0.0            # balancing figure absorbs the edit
        assert snap["accounted_days"] == 30.0
        assert snap["payable_days"] == 29.0          # 30 − 1 LWP − 0 absent
        assert snap["tally_ok"] is True

    def test_unlock_and_recalculate_clears_override(self, admin):
        assert admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/unlock").status_code == 200
        r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/recalculate")
        assert r.status_code == 200, r.text
        _, row = _row(admin)
        assert row["present_days"] == 19.5
        assert row["absent_days"] == 1.0
        assert row["has_override"] is False


class TestReportsUseSameCalendar:
    def test_status_report_matches_tally(self, admin):
        r = admin.get(f"{API}/attendance/status-report",
                      params={"month": MONTH, "entity_id": ENTITY})
        assert r.status_code == 200, r.text
        depts = r.json()["departments"]
        emp = next(e for d in depts for e in d["employees"] if e["employee_id"] == EMP)
        s = emp["summary"]
        assert s["week_off"] == 6, s          # policy-driven, no longer hard-coded Sunday
        assert s["holiday"] == 1, s           # reads HR's Monthly Approval calendar
        assert s["lwp"] == 1, s
        assert s["absent"] == 1, s

    def test_single_employee_monthly_report_matches(self, admin):
        r = admin.get(f"{API}/attendance/monthly-report",
                      params={"month": MONTH, "employee_id": EMP})
        assert r.status_code == 200, r.text
        s = r.json()["summary"]
        assert s["week_off"] == 6, s
        assert s["holiday"] == 1, s
