"""In-app notification center (WhatsApp-style, private per employee) + daily jobs
(birthday celebrations & comp-off expiry/reminders)."""
from fastapi import APIRouter, HTTPException, Depends
from typing import Optional
from datetime import datetime, timezone, timedelta
import asyncio
import uuid
import logging
import re

from database import db
from auth import get_current_user

router = APIRouter()
logger = logging.getLogger(__name__)


async def push_notification(title: str, message: str, ntype: str = "general",
                            employee_id: Optional[str] = None, user_id: Optional[str] = None,
                            sender_name: str = "System"):
    """Create a private notification for one employee/user."""
    if not employee_id and not user_id:
        return
    await db.notifications.insert_one({
        "notification_id": f"ntf_{uuid.uuid4().hex[:12]}",
        "employee_id": employee_id, "user_id": user_id,
        "title": title, "message": message, "type": ntype,
        "sender_name": sender_name, "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })


async def push_notifications_bulk(docs: list):
    now = datetime.now(timezone.utc).isoformat()
    payload = [{"notification_id": f"ntf_{uuid.uuid4().hex[:12]}", "read": False,
                "created_at": now, **d} for d in docs]
    if payload:
        await db.notifications.insert_many(payload)


async def _my_identity(current_user: dict):
    """Resolve every employee_id linked to the logged-in user."""
    emp_ids = set()
    if current_user.get("employee_id"):
        emp_ids.add(current_user["employee_id"])
    e = (current_user.get("email") or "").strip().lower()
    if e:
        docs = await db.employees.find(
            {"email": {"$regex": f"^{re.escape(e)}$", "$options": "i"}},
            {"_id": 0, "employee_id": 1}).to_list(20)
        emp_ids.update(d["employee_id"] for d in docs if d.get("employee_id"))
    return list(emp_ids)


def _my_query(user_id: str, emp_ids: list) -> dict:
    ors = [{"user_id": user_id}]
    if emp_ids:
        ors.append({"employee_id": {"$in": emp_ids}})
    return {"$or": ors}


@router.get("/notifications")
async def get_my_notifications(limit: int = 50, current_user: dict = Depends(get_current_user)):
    emp_ids = await _my_identity(current_user)
    q = _my_query(current_user.get("user_id"), emp_ids)
    docs = await db.notifications.find(q, {"_id": 0}).sort("created_at", -1).to_list(min(limit, 100))
    return docs


@router.get("/notifications/unread-count")
async def get_unread_count(current_user: dict = Depends(get_current_user)):
    emp_ids = await _my_identity(current_user)
    q = {**_my_query(current_user.get("user_id"), emp_ids), "read": False}
    count = await db.notifications.count_documents(q)
    return {"unread": count}


@router.put("/notifications/read-all")
async def mark_all_read(current_user: dict = Depends(get_current_user)):
    emp_ids = await _my_identity(current_user)
    q = {**_my_query(current_user.get("user_id"), emp_ids), "read": False}
    r = await db.notifications.update_many(q, {"$set": {"read": True}})
    return {"marked": r.modified_count}


@router.put("/notifications/{notification_id}/read")
async def mark_one_read(notification_id: str, current_user: dict = Depends(get_current_user)):
    await db.notifications.update_one({"notification_id": notification_id}, {"$set": {"read": True}})
    return {"message": "read"}


# ==================== DAILY JOBS (birthdays + comp-off expiry/reminder) ====================

async def _job_already_ran(job: str, today: str) -> bool:
    doc = await db.system_jobs.find_one({"job": job}, {"_id": 0})
    return bool(doc and doc.get("last_run") == today)


async def _mark_job_ran(job: str, today: str):
    await db.system_jobs.update_one({"job": job}, {"$set": {"last_run": today}}, upsert=True)


async def run_birthday_job():
    today = datetime.now(timezone.utc)
    today_str = today.strftime("%Y-%m-%d")
    if await _job_already_ran("birthday", today_str):
        return
    employees = await db.employees.find(
        {"is_active": {"$ne": False}, "date_of_birth": {"$nin": [None, ""]}},
        {"_id": 0, "employee_id": 1, "first_name": 1, "last_name": 1,
         "date_of_birth": 1, "entity_id": 1, "department": 1}).to_list(5000)
    birthday_emps = []
    for emp in employees:
        try:
            dob = datetime.fromisoformat(str(emp["date_of_birth"]).replace("Z", "+00:00"))
            if dob.month == today.month and dob.day == today.day:
                birthday_emps.append(emp)
        except (ValueError, TypeError):
            continue
    docs = []
    for emp in birthday_emps:
        name = f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip()
        docs.append({"employee_id": emp["employee_id"],
                     "title": "🎂 Happy Birthday!",
                     "message": f"Dear {name}, wishing you a very Happy Birthday from the entire SGI family! 🎉 Have a wonderful year ahead.",
                     "type": "birthday", "sender_name": "SGI Family"})
    # Reminder list to HR / admins per entity
    if birthday_emps:
        hr_users = await db.users.find(
            {"role": {"$in": ["hr", "admin", "super_admin", "principal", "dean"]}, "is_active": {"$ne": False}},
            {"_id": 0, "user_id": 1, "role": 1, "entity_id": 1}).to_list(200)
        for u in hr_users:
            if u["role"] == "super_admin":
                mine = birthday_emps
            else:
                mine = [e for e in birthday_emps if e.get("entity_id") == u.get("entity_id")]
            if not mine:
                continue
            names = ", ".join(f"{e.get('first_name', '')} {e.get('last_name', '')}".strip() for e in mine)
            docs.append({"user_id": u["user_id"],
                         "title": f"🎂 Today's Birthdays ({len(mine)})",
                         "message": f"Birthday today: {names}. Don't forget to wish them!",
                         "type": "birthday", "sender_name": "SGI HRMS"})
    await push_notifications_bulk(docs)
    await _mark_job_ran("birthday", today_str)
    if docs:
        logger.info(f"Birthday job: sent {len(docs)} notifications")


async def run_comp_off_job():
    """Expire comp-off credits past validity; remind employees 3 days before expiry."""
    now = datetime.now(timezone.utc)
    today_str = now.strftime("%Y-%m-%d")
    if await _job_already_ran("comp_off", today_str):
        return
    docs = []
    # 1) Expire overdue credits
    expired = await db.comp_off_credits.find(
        {"expired": {"$ne": True}, "expires_at": {"$lt": today_str}}, {"_id": 0}).to_list(1000)
    for c in expired:
        days = float(c.get("days") or 0)
        bal = await db.leave_balances.find_one(
            {"employee_id": c["employee_id"], "leave_type": c["leave_type"]}, {"_id": 0})
        if bal:
            remove = min(days, max(float(bal.get("balance") or 0), 0))
            if remove > 0:
                await db.leave_balances.update_one(
                    {"employee_id": c["employee_id"], "leave_type": c["leave_type"]},
                    {"$inc": {"balance": -remove, "total": -remove}})
                docs.append({"employee_id": c["employee_id"],
                             "title": "⌛ Comp-Off Expired",
                             "message": f"{remove} compensatory off day(s) credited on {c.get('credited_on')} expired on {c.get('expires_at')} and were removed from your balance.",
                             "type": "comp_off", "sender_name": "SGI HRMS"})
        await db.comp_off_credits.update_one({"credit_id": c["credit_id"]}, {"$set": {"expired": True}})
    # 2) Remind credits expiring within 3 days
    remind_until = (now + timedelta(days=3)).strftime("%Y-%m-%d")
    expiring = await db.comp_off_credits.find(
        {"expired": {"$ne": True}, "reminded": {"$ne": True},
         "expires_at": {"$gte": today_str, "$lte": remind_until}}, {"_id": 0}).to_list(1000)
    for c in expiring:
        docs.append({"employee_id": c["employee_id"],
                     "title": "⏰ Comp-Off Expiring Soon",
                     "message": f"Your {c.get('days')} compensatory off day(s) will expire on {c.get('expires_at')} (1-month validity). Apply before then or the balance lapses.",
                     "type": "comp_off", "sender_name": "SGI HRMS"})
        await db.comp_off_credits.update_one({"credit_id": c["credit_id"]}, {"$set": {"reminded": True}})
    await push_notifications_bulk(docs)
    await _mark_job_ran("comp_off", today_str)
    if docs:
        logger.info(f"Comp-off job: sent {len(docs)} notifications")


async def daily_jobs_loop():
    while True:
        try:
            await run_birthday_job()
            await run_comp_off_job()
        except Exception as e:
            logger.error(f"Daily jobs error: {e}")
        await asyncio.sleep(3600)  # re-check hourly; jobs self-guard to once/day
