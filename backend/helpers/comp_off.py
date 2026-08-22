"""Compensatory off ledger.

`comp_off_credits` is the single source of truth for comp-off. Each credit carries
`days` and `consumed`; a credit lapses when it passes `expires_at` with days still
unconsumed. The `leave_balances` document for a compensatory leave type is only a
projection of that ledger, kept in sync by `sync_balance()`:

    total   = credited - lapsed      (what the employee ever really had)
    used    = consumed              (what was actually taken)
    balance = available             (unconsumed days on live credits)

Everything (HR approval screen, employee dashboard, comp-off register) therefore
shows the same number, and an expiring credit can never silently eat a day that
was already taken.
"""
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
import calendar
import logging
import uuid

from database import db

logger = logging.getLogger(__name__)

COMP_REGEX = {"$regex": "compensatory|comp[- ]?off", "$options": "i"}


def is_comp_off(leave_type: Optional[str]) -> bool:
    lt = (leave_type or "").lower()
    return "compensatory" in lt or "comp off" in lt or "comp-off" in lt


def expiry_from(worked_on: Optional[str]) -> str:
    """Validity runs from the worked date to the SAME DATE NEXT MONTH (inclusive).
    e.g. worked 15-Jan -> valid till 15-Feb. If the next month is shorter, the last
    day of that month is used (31-Jan -> 28/29-Feb)."""
    if not worked_on:
        return "9999-12-31"
    try:
        base = datetime.strptime(str(worked_on)[:10], "%Y-%m-%d")
    except ValueError:
        return "9999-12-31"
    y, m = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
    last_day = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-{min(base.day, last_day):02d}"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _remaining(c: dict) -> float:
    return round(float(c.get("days") or 0) - float(c.get("consumed") or 0), 2)


def _is_expired(c: dict, today: str) -> bool:
    return bool(c.get("expired")) or (c.get("expires_at") or "9999-12-31") < today


async def expire_due_credits(employee_id: Optional[str] = None) -> int:
    """Flag credits that are past their validity. No balance arithmetic here —
    the balance is always recomputed from the ledger."""
    q: Dict[str, Any] = {"expired": {"$ne": True}, "expires_at": {"$lt": _today()}}
    if employee_id:
        q["employee_id"] = employee_id
    r = await db.comp_off_credits.update_many(q, {"$set": {"expired": True}})
    return r.modified_count


async def credits_of(employee_id: str) -> List[dict]:
    return await db.comp_off_credits.find(
        {"employee_id": employee_id}, {"_id": 0}).sort("expires_at", 1).to_list(500)


def summarise(credits: List[dict], today: Optional[str] = None) -> Dict[str, float]:
    today = today or _today()
    credited = consumed = lapsed = available = 0.0
    for c in credits:
        credited += float(c.get("days") or 0)
        consumed += float(c.get("consumed") or 0)
        rem = max(_remaining(c), 0)
        if _is_expired(c, today):
            lapsed += rem
        else:
            available += rem
    return {
        "credited": round(credited, 2),
        "consumed": round(consumed, 2),
        "lapsed": round(lapsed, 2),
        "available": round(available, 2),
    }


def baseline_consumed(credits: List[dict]) -> float:
    """Historic 'used' carried over from balances migrated into the ledger — no leave
    record backs these days, so they must not be treated as a mismatch."""
    return round(sum(float(c.get("baseline_consumed") or 0) for c in credits), 2)


async def consume(employee_id: str, leave_type: str, days: float, leave_id: Optional[str] = None,
                  allow_expired: bool = False) -> float:
    """Spend `days` from the employee's live credits, earliest expiry first.
    With `allow_expired` (HR/Super-Admin special provision) any shortfall is taken
    from credits that have already lapsed, so a request that was filed in time can
    still be granted after the validity window closed.
    Returns how many days could actually be allocated."""
    remaining = round(float(days or 0), 2)
    if remaining <= 0:
        return 0.0
    await expire_due_credits(employee_id)
    today = _today()
    allocated = 0.0

    async def _spend(credits, expired_pass: bool):
        nonlocal remaining, allocated
        for c in credits:
            if remaining <= 0:
                break
            if _is_expired(c, today) is not expired_pass:
                continue
            take = min(_remaining(c), remaining)
            if take <= 0:
                continue
            update: Dict[str, Any] = {
                "$inc": {"consumed": take},
                "$push": {"consumptions": {"leave_id": leave_id, "days": take, "on": today,
                                           **({"special_provision": True} if expired_pass else {})}},
            }
            if expired_pass:
                update["$set"] = {"special_provision": True}
            await db.comp_off_credits.update_one({"credit_id": c["credit_id"]}, update)
            remaining = round(remaining - take, 2)
            allocated = round(allocated + take, 2)

    credits = await credits_of(employee_id)
    await _spend(credits, expired_pass=False)
    if remaining > 0 and allow_expired:
        await _spend(await credits_of(employee_id), expired_pass=True)
        if remaining > 0:
            # No credit on record at all (or fully consumed) — HR is granting it anyway,
            # so book a special-provision credit for the shortfall to keep the ledger square.
            await db.comp_off_credits.insert_one({
                "credit_id": f"cok_{uuid.uuid4().hex[:10]}",
                "employee_id": employee_id, "leave_type": leave_type,
                "days": remaining, "consumed": remaining,
                "consumptions": [{"leave_id": leave_id, "days": remaining, "on": today,
                                  "special_provision": True}],
                "worked_on": None, "credited_on": today, "expires_at": today,
                "credited_by": "HR special provision (expired comp-off approved as-is)",
                "special_provision": True, "reminded": False, "expired": True,
            })
            logger.info(f"comp-off special provision for {employee_id}: booked {remaining} day(s) "
                        f"with no live credit (leave {leave_id})")
            allocated = round(allocated + remaining, 2)
            remaining = 0.0
    await sync_balance(employee_id, leave_type, _healed=True)
    return allocated


async def redate_expiries(employee_id: Optional[str] = None) -> Dict[str, Any]:
    """One-time migration: re-derive every credit's expiry with the current rule
    (worked date -> same date next month) and revive credits that only lapsed because
    of the older 30-day window."""
    q: Dict[str, Any] = {"worked_on": {"$nin": [None, ""]}}
    if employee_id:
        q["employee_id"] = employee_id
    today = _today()
    changed = revived = 0
    touched = set()
    for c in await db.comp_off_credits.find(q, {"_id": 0}).to_list(20000):
        new_exp = expiry_from(c.get("worked_on"))
        if new_exp == "9999-12-31" or new_exp == c.get("expires_at"):
            continue
        set_doc: Dict[str, Any] = {"expires_at": new_exp, "expiry_rule": "next_month_same_date"}
        if new_exp >= today and c.get("expired"):
            set_doc["expired"] = False
            revived += 1
        elif new_exp < today and not c.get("expired"):
            set_doc["expired"] = True
        await db.comp_off_credits.update_one({"credit_id": c["credit_id"]}, {"$set": set_doc})
        changed += 1
        touched.add(c["employee_id"])
    for emp in touched:
        await sync_balance(emp, _healed=True)
    return {"credits_updated": changed, "revived": revived, "employees_resynced": len(touched)}


async def release(employee_id: str, leave_type: str, days: float, leave_id: Optional[str] = None) -> float:
    """Give days back (leave rejected / deleted / edited), latest-consumed first."""
    remaining = round(float(days or 0), 2)
    if remaining <= 0:
        return 0.0
    released = 0.0
    credits = list(reversed(await credits_of(employee_id)))
    for c in credits:
        if remaining <= 0:
            break
        used = float(c.get("consumed") or 0)
        give = min(used, remaining)
        if give <= 0:
            continue
        await db.comp_off_credits.update_one(
            {"credit_id": c["credit_id"]}, {"$inc": {"consumed": -give}})
        remaining = round(remaining - give, 2)
        released = round(released + give, 2)
    await sync_balance(employee_id, leave_type, _healed=True)
    return released


async def sync_balance(employee_id: str, leave_type: Optional[str] = None, _healed: bool = False) -> Dict[str, float]:
    """Rewrite the leave_balances projection from the credit ledger.

    If the ledger records fewer consumed days than the approved comp-off leaves show
    (legacy rows written before the ledger existed), it repairs itself first — otherwise
    an employee who already took their comp-off would appear to still have it."""
    await expire_due_credits(employee_id)
    credits = await credits_of(employee_id)
    existing = await db.leave_balances.find_one(
        {"employee_id": employee_id, "leave_type": COMP_REGEX}, {"_id": 0})
    if not credits and existing and float(existing.get("total") or 0) > 0:
        # Legacy / imported balance that HR granted without a worked-on date: adopt it into
        # the ledger instead of letting the projection zero it out. No worked date is known,
        # so it is created without an expiry — HR can edit or expire it explicitly.
        days = round(float(existing.get("total") or 0), 2)
        used = min(round(float(existing.get("used") or 0), 2), days)
        await db.comp_off_credits.insert_one({
            "credit_id": f"cok_{uuid.uuid4().hex[:10]}",
            "employee_id": employee_id,
            "leave_type": existing.get("leave_type") or leave_type or "Compensatory Off",
            "days": days, "consumed": used,
            "baseline_consumed": used,
            "worked_on": None,
            "credited_on": (existing.get("updated_at") or _today())[:10],
            "expires_at": "9999-12-31",
            "credited_by": "Migrated from existing balance",
            "bootstrapped": True, "reminded": False, "expired": False,
        })
        logger.info(f"comp-off bootstrap for {employee_id}: adopted {days} day(s) ({used} used) into the ledger")
        credits = await credits_of(employee_id)
    s = summarise(credits)
    if not _healed and credits:
        taken = await approved_comp_off_days(employee_id)
        if s["consumed"] - baseline_consumed(credits) + 0.01 < taken:
            logger.info(f"comp-off self-heal for {employee_id}: ledger {s['consumed']} < taken {taken}")
            return await rebuild_from_leaves(employee_id, _healed=True)
    lt = leave_type
    if not lt:
        lt = next((c.get("leave_type") for c in credits if c.get("leave_type")), None)
    if not lt:
        lt = (existing or {}).get("leave_type") or "Compensatory Off"
    emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0, "entity_id": 1})
    await db.leave_balances.update_one(
        {"employee_id": employee_id, "leave_type": lt},
        {"$set": {
            "total": round(s["credited"] - s["lapsed"], 2),
            "used": s["consumed"],
            "balance": s["available"],
            "entity_id": (emp or {}).get("entity_id"),
            "comp_off_synced_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True)
    return s


async def approved_comp_off_days(employee_id: str) -> float:
    """Days actually taken according to the approved leave records."""
    leaves = await db.leave_requests.find(
        {"employee_id": employee_id, "status": "approved", "leave_type": COMP_REGEX},
        {"_id": 0, "days": 1, "paid_days": 1, "start_date": 1}).to_list(500)
    total = 0.0
    for lv in leaves:
        d = lv.get("paid_days") if lv.get("paid_days") is not None else lv.get("days") or 0
        total += float(d or 0)
    return round(total, 2)


async def rebuild_from_leaves(employee_id: str, _healed: bool = False) -> Dict[str, Any]:
    """Repair pass: recompute every credit's `consumed` from the approved comp-off leave
    records (a credit is preferred when the leave date falls inside its validity window,
    otherwise earliest expiry first), then resync the balance.

    This heals historic data written before the ledger existed — the case where the
    register showed credits still available while HR saw a zero balance."""
    credits = await credits_of(employee_id)
    if not credits:
        await sync_balance(employee_id, leave_type=None, _healed=True)
        return {"employee_id": employee_id, "credits": 0, **summarise(await credits_of(employee_id))}
    for c in credits:
        # A migrated balance carries its historic "used" count as a baseline that no leave
        # record backs — keep it, only re-derive the days taken on top of it.
        c["consumed"] = float(c.get("baseline_consumed") or 0)
    leaves = await db.leave_requests.find(
        {"employee_id": employee_id, "status": "approved", "leave_type": COMP_REGEX},
        {"_id": 0, "leave_id": 1, "days": 1, "paid_days": 1, "start_date": 1}).sort("start_date", 1).to_list(500)

    for lv in leaves:
        need = float(lv.get("paid_days") if lv.get("paid_days") is not None else lv.get("days") or 0)
        start = (lv.get("start_date") or "")[:10]
        # 1st choice: credits whose validity window covers the leave date
        in_window = [c for c in credits
                     if (c.get("credited_on") or "0000") <= start <= (c.get("expires_at") or "9999")]
        for bucket in (in_window, credits):
            for c in bucket:
                if need <= 0:
                    break
                take = min(_remaining(c), need)
                if take > 0:
                    c["consumed"] = round(float(c["consumed"]) + take, 2)
                    need = round(need - take, 2)
            if need <= 0:
                break

    for c in credits:
        await db.comp_off_credits.update_one(
            {"credit_id": c["credit_id"]}, {"$set": {"consumed": float(c["consumed"])}})
    lt = next((c.get("leave_type") for c in credits if c.get("leave_type")), None)
    s = await sync_balance(employee_id, lt, _healed=True)
    return {"employee_id": employee_id, "credits": len(credits),
            "taken_per_leaves": await approved_comp_off_days(employee_id), **s}
