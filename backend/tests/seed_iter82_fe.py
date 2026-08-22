"""Seed / cleanup a known leave-balance mismatch for the frontend audit-dialog test."""
import sys
from datetime import datetime, timezone
from dotenv import dotenv_values
from pymongo import MongoClient

be = dotenv_values("/app/backend/.env")
db = MongoClient(be["MONGO_URL"])[be["DB_NAME"]]
EMP = "TESTQA_FE_AUDIT"
ENTITY = "entity_a1b1dc51"
POLICY = "pol_bcc8111a34"

if sys.argv[1:2] == ["clean"]:
    for c in (db.employees, db.leave_balances, db.leave_requests):
        print(c.name, c.delete_many({"employee_id": EMP}).deleted_count)
    sys.exit()

db.employees.delete_many({"employee_id": EMP})
db.leave_balances.delete_many({"employee_id": EMP})
db.leave_requests.delete_many({"employee_id": EMP})
db.employees.insert_one({"employee_id": EMP, "first_name": "ZzQaFe", "last_name": "AuditCase",
                         "email": "testqa.fe.audit@example.test", "entity_id": ENTITY,
                         "department": "CSE", "designation": "Tester", "is_active": True,
                         "leave_policy_id": POLICY, "date_of_joining": "2024-01-01"})
db.leave_balances.insert_one({"employee_id": EMP, "leave_type": "Casual Leave",
                             "total": 10, "used": 8, "balance": 2, "entity_id": ENTITY})
for i, (d, s) in enumerate(((2, "2026-02-03"), (1, "2026-02-10"))):
    db.leave_requests.insert_one({"leave_id": f"lv_qa_fe_{i}", "employee_id": EMP,
                                  "entity_id": ENTITY, "employee_name": "ZzQaFe AuditCase",
                                  "leave_type": "Casual Leave", "days": d,
                                  "start_date": s, "end_date": s, "status": "approved",
                                  "reason": "TEST_qa", "created_at": datetime.now(timezone.utc).isoformat()})
print("seeded: recorded used=8, actual approved=3, expected balance=7")
print("audit-wide mismatches now:",
      db.leave_balances.count_documents({}), "balance rows total")
