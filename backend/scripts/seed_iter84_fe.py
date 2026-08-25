"""Seed / cleanup FE test data for iteration 84 (face diagnostics + attendance dedupe).

usage: python seed_iter84_fe.py [seed|clean]
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone

from dotenv import dotenv_values
from pymongo import MongoClient

env = dotenv_values("/app/backend/.env")
db = MongoClient(env["MONGO_URL"])[env["DB_NAME"]]

IST = timezone(timedelta(hours=5, minutes=30))
EMP = "TEST_FE84"
ENTITY = "entity_a1b1dc51"
DUP_DATE = "2026-08-17"


def clean():
    db.employees.delete_many({"employee_id": EMP})
    db.face_registrations.delete_many({"employee_id": EMP})
    db.attendance.delete_many({"employee_id": EMP})
    print("cleaned")


def seed():
    clean()
    db.employees.insert_one({
        "employee_id": EMP, "first_name": "TEST_FE84", "last_name": "Duplicate",
        "email": "test_fe84@example.com", "entity_id": ENTITY, "designation": "Tester",
        "department": "CSE", "status": "active", "employment_status": "active",
    })
    for i in range(3):
        db.face_registrations.insert_one({
            "registration_id": f"face_fe84_{i}_{uuid.uuid4().hex[:6]}",
            "employee_id": EMP, "descriptor": [0.01 * i] * 128, "face_snapshot": None,
            "status": "approved",
            "created_at": (datetime.now(IST) - timedelta(minutes=5 - i)).isoformat(),
        })
    for i, (ci, co) in enumerate((("09:20:00", "17:10:00"), ("08:50:00", None))):
        db.attendance.insert_one({
            "attendance_id": f"att_fe84_{i}", "employee_id": EMP, "entity_id": ENTITY,
            "date": DUP_DATE, "check_in": ci, "check_out": co, "work_hours": 0,
            "status": "present", "attendance_type": "face_geo",
            "created_at": f"2026-08-17T0{i + 3}:00:00+05:30",
        })
    print("seeded", EMP)


if __name__ == "__main__":
    (clean if len(sys.argv) > 1 and sys.argv[1] == "clean" else seed)()
