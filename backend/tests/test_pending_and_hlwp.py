import asyncio, sys, uuid
sys.path.insert(0, '/app/backend')
from database import db
from routes.monthly_approval import _build_snapshot

ENT = "entity_a1b1dc51"
MONTH = "2027-03"  # far future, empty
DATE_PENDING = "2027-03-10"
DATE_HLWP = "2027-03-12"

async def run():
    emp = await db.employees.find_one({"entity_id": ENT, "is_active": {"$ne": False}}, {"_id": 0})
    eid = emp["employee_id"]
    print("test employee:", eid, emp.get("first_name"))

    # clean any stray data for the test month
    await db.attendance.delete_many({"employee_id": eid, "date": {"$gte": MONTH+"-01", "$lte": MONTH+"-31"}})
    await db.leave_requests.delete_many({"employee_id": eid, "start_date": {"$gte": MONTH+"-01", "$lte": MONTH+"-31"}})

    # --- Req4: pending_approval record with proper check-in/out ---
    await db.attendance.insert_one({
        "attendance_id": f"att_{uuid.uuid4().hex[:10]}", "employee_id": eid, "entity_id": ENT,
        "date": DATE_PENDING, "check_in": "09:40:00", "check_out": "17:30:00",
        "status": "pending_approval", "requires_approval": True, "late_mark": True,
        "attendance_type": "face_geo",
    })

    snap = await _build_snapshot(ENT, MONTH, 26, overrides=None)
    row = next(r for r in snap if r["employee_id"] == eid)
    codes = row["day_codes"].split("|")
    day10 = codes[9]   # 2027-03-10
    print(f"Req4 -> day {DATE_PENDING} code = '{day10}' (expect P) ; present_days={row['present_days']} ; unexplained has 10? {DATE_PENDING in row['unexplained_dates']}")
    assert day10 == "P", f"BUG NOT FIXED: pending_approval day shows '{day10}'"
    assert DATE_PENDING not in row["unexplained_dates"]
    print("  PASS: pending_approval check-in counted as Present (not Absent)")

    # cleanup
    await db.attendance.delete_many({"employee_id": eid, "date": {"$gte": MONTH+"-01", "$lte": MONTH+"-31"}})
    await db.leave_requests.delete_many({"employee_id": eid, "start_date": {"$gte": MONTH+"-01", "$lte": MONTH+"-31"}})
    print("cleanup done")

asyncio.run(run())
