"""Reproduce and verify the comp-off mismatch reported from production.

Scenario (same shape as the screenshots): 3 credits (one already expired), 2 comp-off
leaves already taken, and a drifted leave_balances doc showing total 2 / used 2 / balance 0
even though live credits remain — so HR saw "0 / 2 INSUFFICIENT" and could not approve.
"""
import asyncio, json, os, sys, urllib.request
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

sys.path.insert(0, '/app/backend')
load_dotenv('/app/backend/.env')

EID = 'EMP_COMPOFF_TEST'
LT = 'Compensatory Off'
API = [l.split('=', 1)[1].strip() for l in open('/app/frontend/.env')
       if l.startswith('REACT_APP_BACKEND_URL=')][0].rstrip('/')


def call(method, path, tok=None, body=None, expect=200):
    r = urllib.request.Request(f"{API}{path}", method=method)
    r.add_header("Content-Type", "application/json")
    r.add_header("User-Agent", "Mozilla/5.0 Chrome/124")
    if tok:
        r.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(r, json.dumps(body).encode() if body is not None else None, timeout=90) as x:
            code, out = x.status, json.loads(x.read() or b'null')
    except urllib.error.HTTPError as e:
        code, out = e.code, e.read().decode()[:300]
    ok = code == expect
    print(f"{'PASS' if ok else 'FAIL'} {method} {path} -> {code}" + ("" if ok else f"  {out}"))
    if not ok:
        sys.exit(1)
    return out


async def seed(db):
    await db.employees.update_one({"employee_id": EID}, {"$set": {
        "employee_id": EID, "employee_code": "CO-TEST", "first_name": "CompOff", "last_name": "Tester",
        "department": "Computer Science", "designation": "Assistant Professor",
        "entity_id": "entity_a1b1dc51", "is_active": True, "email": "compoff.tester@sginstitute.in",
        "date_of_joining": "2020-01-01"}}, upsert=True)
    await db.comp_off_credits.delete_many({"employee_id": EID})
    await db.comp_off_credits.insert_many([
        {"credit_id": "cok_t_a", "employee_id": EID, "leave_type": LT, "days": 1.0,
         "worked_on": "2026-06-14", "credited_on": "2026-06-14", "expires_at": "2026-07-14",
         "credited_by": "HR", "expired": True},
        {"credit_id": "cok_t_b", "employee_id": EID, "leave_type": LT, "days": 1.0,
         "worked_on": "2026-07-25", "credited_on": "2026-07-25", "expires_at": "2026-08-24",
         "credited_by": "HR", "expired": False},
        {"credit_id": "cok_t_c", "employee_id": EID, "leave_type": LT, "days": 1.0,
         "worked_on": "2026-07-26", "credited_on": "2026-07-26", "expires_at": "2026-08-25",
         "credited_by": "HR", "expired": False},
    ])
    await db.leave_requests.delete_many({"employee_id": EID})
    await db.leave_requests.insert_many([
        {"leave_id": "lv_t_1", "employee_id": EID, "employee_name": "CompOff Tester", "leave_type": LT,
         "status": "approved", "days": 1, "start_date": "2026-07-10", "end_date": "2026-07-10",
         "entity_id": "entity_a1b1dc51"},
        {"leave_id": "lv_t_2", "employee_id": EID, "employee_name": "CompOff Tester", "leave_type": LT,
         "status": "approved", "days": 1, "start_date": "2026-08-01", "end_date": "2026-08-01",
         "entity_id": "entity_a1b1dc51"},
    ])
    # the drifted projection that caused the bug
    await db.leave_balances.update_one({"employee_id": EID, "leave_type": LT}, {"$set": {
        "employee_id": EID, "leave_type": LT, "total": 2, "used": 2, "balance": 0,
        "entity_id": "entity_a1b1dc51"}}, upsert=True)
    print("seeded: 3 credits (1 expired), 2 approved comp-off leaves, drifted balance 0/2")


async def main():
    c = AsyncIOMotorClient(os.environ['MONGO_URL'])
    db = c[os.environ['DB_NAME']]
    await seed(db)

    tok = call("POST", "/api/auth/login", body={"email": "sagar.chavan@sginstitute.in", "password": "admin123"})["access_token"]

    print("\n-- register BEFORE repair (should flag the drift)")
    rows = call("GET", "/api/comp-off/register?entity_id=entity_a1b1dc51", tok)
    row = next(r for r in rows if r["employee_id"] == EID)
    print(f"   credited={row['total_credited']} taken={row['taken_days']} ledger_taken={row['ledger_taken']} "
          f"balance={row['balance']} in_sync={row['in_sync']}")
    assert row["in_sync"] is False, "drift should be detected"

    print("\n-- HR recalculates")
    r = call("POST", "/api/comp-off/resync", tok, {"employee_id": EID})
    print("  ", r["results"][0])

    print("\n-- register AFTER repair")
    rows = call("GET", "/api/comp-off/register?entity_id=entity_a1b1dc51", tok)
    row = next(r for r in rows if r["employee_id"] == EID)
    print(f"   credited={row['total_credited']} taken={row['taken_days']} balance={row['balance']} "
          f"total={row['total']} lapsed={row['lapsed_days']} in_sync={row['in_sync']}")
    for cr in row["credits"]:
        print(f"     {cr['worked_on']} exp {cr['expires_at']}: {cr['days']}d used {cr['used_days']} "
              f"left {cr['remaining_days']} [{cr['status']}]")
    assert row["total_credited"] == 3, row["total_credited"]
    assert row["taken_days"] == 2 and row["ledger_taken"] == 2
    assert row["balance"] == 1, f"1 live credit day must remain, got {row['balance']}"
    assert row["total"] == 3 and row["lapsed_days"] == 0
    assert row["in_sync"] is True
    assert row["total_credited"] == row["taken_days"] + row["balance"] + row["lapsed_days"]
    print("   arithmetic closes: credited == taken + balance + lapsed")

    print("\n-- HR approval screen balance (this is what showed 0/2 INSUFFICIENT)")
    bals = call("GET", f"/api/leaves/balance/{EID}", tok)
    b = next(x for x in bals if "compensatory" in x["leave_type"].lower())
    print("  ", b)
    assert b["balance"] == 1 and b["used"] == 2 and b["total"] == 3

    print("\n-- taking one more day consumes the last live credit")
    from helpers import comp_off
    allocated = await comp_off.consume(EID, LT, 1, "lv_t_3")
    assert allocated == 1, allocated
    s = await comp_off.sync_balance(EID, LT)
    print("  ", s)
    assert s["available"] == 0 and s["consumed"] == 3

    print("\n-- expiring the now fully-used credit must NOT change anything")
    await db.comp_off_credits.update_one({"credit_id": "cok_t_c"}, {"$set": {"expires_at": "2026-01-01"}})
    from routes.notifications import run_comp_off_job
    await db.job_runs.delete_many({})
    await run_comp_off_job()
    s2 = await comp_off.sync_balance(EID, LT)
    print("  ", s2)
    assert s2["consumed"] == 3 and s2["available"] == 0 and s2["lapsed"] == 0, s2
    print("   no double penalty on expiry")

    print("\n-- releasing a rejected/deleted day gives it back")
    await comp_off.release(EID, LT, 1, "lv_t_3")
    s3 = await comp_off.sync_balance(EID, LT)
    print("  ", s3)
    assert s3["consumed"] == 2

    if '--keep' not in sys.argv:
        await db.employees.delete_one({"employee_id": EID})
        await db.comp_off_credits.delete_many({"employee_id": EID})
        await db.leave_requests.delete_many({"employee_id": EID})
        await db.leave_balances.delete_many({"employee_id": EID})
        print("\ncleaned up test data")
    print("\nALL COMP-OFF LEDGER CHECKS PASSED")

asyncio.run(main())
