"""One-time migration: adopt HR-assigned comp-off balances that have no ledger credit.

Comp-off is now driven by the `comp_off_credits` ledger. Balances granted by an older path
(imports, policy application, manual edits without a worked-on date) have no credit backing
them, so they are adopted here as a single non-expiring credit. Idempotent — safe to re-run.
"""
import asyncio, os, sys
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

sys.path.insert(0, '/app/backend')
load_dotenv('/app/backend/.env')

# Balances that were zeroed before the guard existed: {employee_id: (total, used)}
RESTORE = {
    "EMP87E47C64": (10.0, 0.0),
}


async def main():
    c = AsyncIOMotorClient(os.environ['MONGO_URL'])
    db = c[os.environ['DB_NAME']]
    from helpers import comp_off

    for eid, (total, used) in RESTORE.items():
        doc = await db.leave_balances.find_one(
            {"employee_id": eid, "leave_type": comp_off.COMP_REGEX}, {"_id": 0})
        if doc and float(doc.get("total") or 0) == 0 and \
                await db.comp_off_credits.count_documents({"employee_id": eid}) == 0:
            await db.leave_balances.update_one(
                {"employee_id": eid, "leave_type": doc["leave_type"]},
                {"$set": {"total": total, "used": used, "balance": total - used}})
            print(f"restored {eid}: total {total}, used {used}")

    rows = await db.leave_balances.find(
        {"leave_type": comp_off.COMP_REGEX}, {"_id": 0, "employee_id": 1, "total": 1}).to_list(20000)
    adopted = 0
    for r in rows:
        if float(r.get("total") or 0) <= 0:
            continue
        if await db.comp_off_credits.count_documents({"employee_id": r["employee_id"]}) > 0:
            continue
        await comp_off.sync_balance(r["employee_id"])   # bootstraps the credit
        adopted += 1
    print(f"adopted {adopted} unbacked comp-off balance(s) into the ledger")

asyncio.run(main())
