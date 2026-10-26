"""Iter 99 seed/cleanup helper: temp staff + payroll + temp principal/employee users.
Usage: python3 iter99_seed.py setup|cleanup
"""
import sys, os, bcrypt, datetime as dt
from pymongo import MongoClient
from dotenv import dotenv_values

env = dotenv_values("/app/backend/.env")
db = MongoClient(env["MONGO_URL"])[env["DB_NAME"]]
ENT = "entity_a1b1dc51"
MONTH = "2026-12"
APPT = "TEST_GuruAppt99"
EMPS = [
    {"employee_id": "TESTST99A", "first_name": "TESTTmpl", "last_name": "Mapped", "appointment_type": APPT},
    {"employee_id": "TESTST99B", "first_name": "TESTStd", "last_name": "Unmapped", "appointment_type": "Permanent"},
]
USERS = [
    {"email": "test_principal_iter99@example.com", "role": "principal", "name": "TEST Principal99"},
    {"email": "test_employee_iter99@example.com", "role": "employee", "name": "TEST Employee99"},
]
PWD = "Test@1234"


def setup():
    cleanup()
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    for e in EMPS:
        db.employees.insert_one({**e, "entity_id": ENT, "is_active": True, "status": "active",
                                 "designation": "Lab Assistant", "department": "TEST",
                                 "category": "Non-Teaching", "email": f"{e['employee_id'].lower()}@example.com",
                                 "date_of_joining": "2024-01-01", "basic_salary": 10000,
                                 "salary_structure": {"basic": 10000, "da": 5000},
                                 "created_at": now})
        db.payroll.insert_one({"payroll_id": f"pay_{e['employee_id']}", "employee_id": e["employee_id"],
                               "entity_id": ENT, "month": MONTH, "basic_salary": 10000, "da": 5000,
                               "hra": 1000, "gross_salary": 16000, "pf": 1200, "professional_tax": 200,
                               "esi": 0, "tds": 0, "total_deductions": 1400, "net_salary": 14600,
                               "present_days": 31, "working_days": 31, "status": "processed",
                               "created_at": now})
    h = bcrypt.hashpw(PWD.encode(), bcrypt.gensalt()).decode()
    for u in USERS:
        db.users.insert_one({"user_id": f"user_{u['role']}_iter99", "email": u["email"], "name": u["name"],
                             "role": u["role"], "entity_id": ENT, "department": "", "password_hash": h,
                             "is_active": True, "is_approved": True, "approval_status": "approved",
                             "custom_permissions": [], "revoked_permissions": [], "created_at": now})
    print("seeded")


def cleanup():
    ids = [e["employee_id"] for e in EMPS]
    db.employees.delete_many({"employee_id": {"$in": ids}})
    db.payroll.delete_many({"employee_id": {"$in": ids}})
    db.leave_requests.delete_many({"employee_id": {"$in": ids}})
    db.leaves.delete_many({"employee_id": {"$in": ids}}) if "leaves" in db.list_collection_names() else None
    db.leave_balances.delete_many({"employee_id": {"$in": ids}})
    db.leave_policy_logs.delete_many({"employee_id": {"$in": ids}})
    db.attendance.delete_many({"employee_id": {"$in": ids}})
    db.notifications.delete_many({"employee_id": {"$in": ids}})
    db.users.delete_many({"email": {"$in": [u["email"] for u in USERS]}})
    db.salary_templates.delete_many({"name": {"$regex": "^TEST_"}})
    print("cleaned")


if __name__ == "__main__":
    {"setup": setup, "cleanup": cleanup}[sys.argv[1]]()
