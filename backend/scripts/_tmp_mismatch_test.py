import asyncio, os, sys
from datetime import datetime, timezone
import requests
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
load_dotenv('/app/backend/.env')

API = open('/app/frontend/.env').read().split('REACT_APP_BACKEND_URL=')[1].split('\n')[0].strip()
ENT = "entity_a1b1dc51"
EMP = "EMP_TESTMIS"
MONTH = "2026-09"
MODE = sys.argv[1] if len(sys.argv) > 1 else "run"

def login(e, p):
    r = requests.post(f"{API}/api/auth/login", json={"email": e, "password": p})
    assert r.status_code == 200, r.text[:200]
    return {"Authorization": "Bearer " + r.json()["access_token"]}

async def seed():
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    now = datetime.now(timezone.utc).isoformat()
    await db.employees.delete_many({"employee_id": EMP})
    await db.employees.insert_one({"employee_id": EMP, "entity_id": ENT, "first_name": "Avinash",
        "last_name": "Mismatch", "email": "avinash.mis@test.local", "department": "ITI",
        "designation": "Instructor", "category": "Non-Teaching", "salary_type": "consolidated",
        "consolidated_salary": 25000, "is_active": True, "created_at": now})
    # 23 present days (1..23), one of them (Sep 15) also has an approved HALF-DAY casual leave
    await db.attendance.delete_many({"employee_id": EMP})
    rows = []
    for d in range(1, 24):
        rows.append({"attendance_id": f"att_MIS{d}", "employee_id": EMP, "entity_id": ENT,
                     "date": f"{MONTH}-{d:02d}", "check_in": "10:00:00", "check_out": "18:00:00",
                     "status": "present", "work_hours": 8.0})
    await db.attendance.insert_many(rows)
    await db.leave_requests.delete_many({"employee_id": EMP})
    await db.leave_requests.insert_one({"leave_id": "leave_MISHALF", "employee_id": EMP,
        "entity_id": ENT, "leave_type": "Casual Leave", "start_date": f"{MONTH}-15",
        "end_date": f"{MONTH}-15", "days": 0.5, "half_day": True, "half_day_session": "second_half",
        "paid_days": 0.5, "unpaid_days": 0.0, "status": "approved", "reason": "half day",
        "approval_history": [], "employee_name": "Avinash Mismatch", "created_at": now, "updated_at": now})
    await db.leave_balances.delete_many({"employee_id": EMP})
    await db.leave_balances.insert_one({"employee_id": EMP, "leave_type": "Casual Leave",
        "total": 12.0, "used": 0.5, "balance": 11.5})
    print("seeded: 23 present days, Sep-15 also has an approved HALF-DAY Casual Leave")

async def cleanup():
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    await db.employees.delete_many({"employee_id": EMP})
    await db.attendance.delete_many({"employee_id": EMP})
    await db.leave_requests.delete_many({"employee_id": EMP})
    await db.leave_balances.delete_many({"employee_id": EMP})
    await db.leave_policies.delete_many({"policy_id": {"$regex": "^pol_TEST"}})
    print("cleaned")

if MODE == "clean":
    asyncio.run(cleanup()); sys.exit()
if MODE == "seed":
    asyncio.run(seed()); sys.exit()

asyncio.run(seed())
H = login("sagar.chavan@sginstitute.in", "admin123")

print("\n--- A. MONTHLY REPORT vs MONTHLY APPROVAL ---")
r = requests.get(f"{API}/api/attendance/monthly-report?employee_id={EMP}&month={MONTH}", headers=H)
if r.status_code == 200:
    s = r.json().get("summary", {})
    print("   monthly-report summary:", {k: s.get(k) for k in ("present", "half_day", "on_leave", "absent", "week_off", "holiday")})
r = requests.get(f"{API}/api/attendance/monthly-approval/{ENT}/{MONTH}", headers=H)
row = [x for x in (r.json().get("preview") or []) if x["employee_id"] == EMP]
if row:
    x = row[0]
    print("   approval present:", x["present_days"], "| raw (report view):", x["attendance_present_raw"],
          "| paid leave:", x["approved_leave_days"], "| payable:", x["payable_days"])
    print("   report_match:", x["report_match"], "| week_off:", x["week_off_days"],
          "| leave_by_type:", x["leave_by_type"], "| absent:", x["absent_days"])
    print("   adjustments:", x["adjustments"])
    print("   calc_note:", x["calc_note"])
    assert x["present_days"] + x["approved_leave_days"] == 23.0, "0.5 day lost!"
    print("   ✓ present + paid leave = 23.0 (nothing lost)")

print("\n--- B. LEAVE POLICY EDIT REFLECTS ON STAFF ---")
r = requests.post(f"{API}/api/leave-policies", headers=H, json={
    "name": "TEST Policy", "appointment_type": "Regular", "entity_id": ENT,
    "leave_quotas": {"Casual Leave": 12, "Medical Leave": 6}})
print("   create policy:", r.status_code)
pid = r.json().get("policy_id") if r.status_code == 200 else None
if pid:
    asyncio.run(asyncio.sleep(0))
    import pymongo
    r2 = requests.post(f"{API}/api/employees/{EMP}/apply-leave-policy?policy_id={pid}", headers=H)
    print("   assign to staff:", r2.status_code)
    r3 = requests.put(f"{API}/api/leave-policies/{pid}", headers=H, json={
        "leave_quotas_replace": {"Casual Leave": 15, "Medical Leave": 0}, "propagate": True})
    print("   edit quota CL 12->15, ML off:", r3.status_code, "staff updated:", r3.json().get("employees_updated"))

    async def check():
        db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
        for lt in ("Casual Leave", "Medical Leave"):
            b = await db.leave_balances.find_one({"employee_id": EMP, "leave_type": lt},
                                                 {"_id": 0, "total": 1, "used": 1, "balance": 1, "is_applicable": 1})
            print(f"   {lt}: {b}")
        pol = await db.leave_policies.find_one({"policy_id": pid}, {"_id": 0, "leave_quotas": 1})
        print("   policy quotas now:", pol["leave_quotas"])
        await db.leave_policies.delete_many({"policy_id": pid})
    asyncio.run(check())

asyncio.run(cleanup())
