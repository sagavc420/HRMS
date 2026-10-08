"""Seed / wipe the Iter-86 day-tally demo entity for manual UI checks.
Usage: python /app/backend/tests/seed_tally86.py [seed|wipe]
"""
import sys

sys.path.insert(0, "/app/backend/tests")
from test_iter86_day_tally import _db, _wipe, ENTITY, EMP, MONTH, PRESENT_FULL, HALF_PRESENT, CL_DATE, HALF_LEAVE, LWP_DATE, HOLIDAY  # noqa: E402

db = _db()
if (sys.argv[1] if len(sys.argv) > 1 else "seed") == "wipe":
    _wipe(db)
    print("wiped", ENTITY)
    raise SystemExit

_wipe(db)
db.entities.insert_one({"entity_id": ENTITY, "name": "Tally Demo Institute", "code": "TLY86",
                        "type": "Institute", "level": 1, "ancestors": []})
db.employees.insert_one({
    "employee_id": EMP, "entity_id": ENTITY, "first_name": "Tally", "last_name": "Tester",
    "email": "tally86@example.com", "department": "CSE", "designation": "Lecturer",
    "category": "Teaching", "salary_type": "consolidated", "consolidated_salary": 30000,
    "is_active": True})
for d in PRESENT_FULL:
    db.attendance.insert_one({"attendance_id": f"att86_{d}", "employee_id": EMP,
                              "entity_id": ENTITY, "date": f"{MONTH}-{d}", "status": "present"})
db.attendance.insert_one({"attendance_id": f"att86_{HALF_PRESENT}", "employee_id": EMP,
                          "entity_id": ENTITY, "date": f"{MONTH}-{HALF_PRESENT}",
                          "status": "present", "half_day": True})
db.leave_requests.insert_many([
    {"leave_id": "lv86_cl", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Casual Leave",
     "start_date": f"{MONTH}-{CL_DATE}", "end_date": f"{MONTH}-{CL_DATE}", "days": 1.0,
     "status": "approved", "reason": "demo"},
    {"leave_id": "lv86_half", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Half Day",
     "start_date": f"{MONTH}-{HALF_LEAVE}", "end_date": f"{MONTH}-{HALF_LEAVE}", "days": 0.5,
     "half_day": True, "half_day_session": "afternoon", "status": "approved", "reason": "demo"},
    {"leave_id": "lv86_lwp", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Casual Leave",
     "start_date": f"{MONTH}-{LWP_DATE}", "end_date": f"{MONTH}-{LWP_DATE}", "days": 1.0,
     "status": "approved", "reason": "demo", "lwp": True, "paid_days": 0.0, "unpaid_days": 1.0},
    # leave types that the retired PAID_LEAVE_TYPES whitelist used to treat as unpaid
    {"leave_id": "lv86_duty", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "On-Duty",
     "start_date": f"{MONTH}-16", "end_date": f"{MONTH}-16", "days": 1.0,
     "status": "approved", "reason": "demo seminar"},
    {"leave_id": "lv86_med", "employee_id": EMP, "entity_id": ENTITY, "leave_type": "Medical Leave",
     "start_date": f"{MONTH}-17", "end_date": f"{MONTH}-17", "days": 1.0,
     "status": "approved", "reason": "demo fever"},
])
db.attendance.delete_many({"employee_id": EMP, "date": {"$in": [f"{MONTH}-16", f"{MONTH}-17"]}})
db.month_holidays.insert_one({"holiday_id": "hol86", "entity_id": ENTITY,
                              "date": f"{MONTH}-{HOLIDAY}", "label": "Institute Day",
                              "holiday_type": "institute"})
db.entity_payroll_policy.insert_one({"entity_id": ENTITY, "weekly_off_days": [6],
                                     "saturday_rule": "2_4", "late_to_day_ratio": 3})
db.leave_balances.insert_many([
    {"employee_id": EMP, "leave_type": "Casual Leave", "total": 12, "used": 1, "balance": 11},
    {"employee_id": EMP, "leave_type": "Medical Leave", "total": 10, "used": 0, "balance": 10},
    {"employee_id": EMP, "leave_type": "On-Duty", "total": 15, "used": 0, "balance": 15},
])
print("seeded", ENTITY, EMP, MONTH)
