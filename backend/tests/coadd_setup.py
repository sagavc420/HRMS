# Setup/inspect/cleanup helper for Comp-Off Register "Add Comp-Off" UI test (iter 98)
import os, sys, asyncio, requests
from datetime import datetime, timedelta
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
load_dotenv('/app/backend/.env')
load_dotenv('/app/frontend/.env')
BASE = os.environ['REACT_APP_BACKEND_URL'].rstrip('/')
db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
EID = "TESTCOADD01"


def token():
    r = requests.post(f"{BASE}/api/auth/login", json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"})
    return r.json()["access_token"]


async def setup():
    await cleanup()
    await db.employees.insert_one({
        "employee_id": EID, "entity_id": "entity_a1b1dc51", "first_name": "TESTCoAdd", "last_name": "Staff",
        "email": "testcoadd01@test.com", "category": "Teaching", "department": "CSE", "designation": "Lecturer",
        "date_of_joining": "2024-01-01", "appointment_type": "Regular", "is_active": True, "status": "active",
        "created_at": datetime.utcnow().isoformat()})
    wd = (datetime.utcnow() - timedelta(days=5)).strftime("%Y-%m-%d")
    r = requests.put(f"{BASE}/api/employees/{EID}/leave-balance",
                     params={"leave_type": "Compensatory Off", "add_days": 1, "comp_off_date": wd, "reason": "seed"},
                     headers={"Authorization": f"Bearer {token()}"})
    print("seed", r.status_code, r.text[:200])
    await show()


async def show():
    async for c in db.comp_off_credits.find({"employee_id": EID}, {"_id": 0}):
        print("CREDIT", c)
    print("BAL", await db.leave_balances.find_one({"employee_id": EID, "leave_type": "Compensatory Off"}, {"_id": 0}))
    r = requests.get(f"{BASE}/api/comp-off/register", params={"entity_id": "entity_a1b1dc51"},
                     headers={"Authorization": f"Bearer {token()}"})
    row = [x for x in r.json() if x["employee_id"] == EID]
    print("REGISTER", r.status_code, row)


async def cleanup():
    for col in ["employees", "comp_off_credits", "leave_balances", "leave_policy_logs", "notifications"]:
        res = await db[col].delete_many({"employee_id": EID})
        print("cleanup", col, res.deleted_count)

asyncio.run({"setup": setup, "show": show, "cleanup": cleanup}[sys.argv[1]]())
