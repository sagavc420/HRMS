"""Iter 83 FE seed — two comp-off employees for the approve-dialog test.

  python3 /app/backend/scripts/seed_iter83_fe.py          # seed
  python3 /app/backend/scripts/seed_iter83_fe.py clean    # remove
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pymongo
import requests
from dotenv import dotenv_values

fenv = dotenv_values("/app/frontend/.env")
API = fenv["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
benv = dotenv_values("/app/backend/.env")
DB = pymongo.MongoClient(benv["MONGO_URL"])[benv["DB_NAME"]]

ENTITY = "entity_a1b1dc51"
DEPT = "Computer Science"
COMP = "Compensatory Off"
TODAY = datetime.now(timezone.utc).date()
PREFIX = "TEST_I83FE"


def clean():
    q = {"employee_id": {"$regex": f"^{PREFIX}"}}
    for coll in ("employees", "comp_off_credits", "leave_balances", "leave_requests", "notifications"):
        r = DB[coll].delete_many(q)
        print(coll, r.deleted_count)


def login():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": "sagar.chavan@sginstitute.in",
                                          "password": "admin123"}, timeout=60)
    r.raise_for_status()
    s.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
    return s


def emp(tag, first, last):
    eid = f"{PREFIX}_{tag}"
    DB.employees.insert_one({
        "employee_id": eid, "first_name": first, "last_name": last,
        "email": f"{eid.lower()}@example.test", "entity_id": ENTITY, "department": DEPT,
        "designation": "Assistant Professor", "employment_type": "Teaching",
        "status": "active", "is_active": True, "date_of_joining": "2024-01-01",
        "created_at": datetime.now(timezone.utc).isoformat()})
    return eid


def credit(eid, worked, expires, days, expired):
    DB.comp_off_credits.insert_one({
        "credit_id": f"cok_{PREFIX}{uuid.uuid4().hex[:6]}", "employee_id": eid,
        "leave_type": COMP, "days": days, "consumed": 0.0, "consumptions": [],
        "worked_on": worked, "credited_on": worked, "expires_at": expires,
        "credited_by": f"{PREFIX} seed", "reminded": False, "expired": expired})


def leave(s, eid, start, days):
    r = s.post(f"{API}/leaves", json={"employee_id": eid, "entity_id": ENTITY,
                                      "leave_type": COMP, "start_date": start, "end_date": start,
                                      "days": days, "reason": f"{PREFIX} approve dialog test"},
               timeout=60)
    r.raise_for_status()
    lid = r.json()["leave_id"]
    DB.leave_requests.update_one({"leave_id": lid}, {"$set": {
        "status": "pending_l2", "current_approval_level": "L2", "department": DEPT}})
    return lid


def seed():
    clean()
    s = login()
    e1 = emp("EXP", "ZZFEexpired", "CompOff")
    credit(e1, "2026-05-10", "2026-06-10", 2.0, True)
    l1 = leave(s, e1, (TODAY + timedelta(days=15)).isoformat(), 2.0)
    e2 = emp("OK", "ZZFElive", "CompOff")
    credit(e2, (TODAY - timedelta(days=4)).isoformat(),
           (TODAY + timedelta(days=26)).isoformat(), 2.0, False)
    l2 = leave(s, e2, (TODAY + timedelta(days=16)).isoformat(), 1.0)
    for e in (e1, e2):
        s.post(f"{API}/comp-off/resync", json={"employee_id": e}, timeout=120)
    print("EXPIRED employee:", e1, "leave:", l1)
    print("LIVE employee:", e2, "leave:", l2)


if __name__ == "__main__":
    clean() if len(sys.argv) > 1 and sys.argv[1] == "clean" else seed()
