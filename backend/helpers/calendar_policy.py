"""Weekly-off + holiday calendar resolution — the SINGLE source of truth.

Every module that needs to know whether a date is a weekly off, an HR-declared holiday
or a normal working day must use `month_calendar()` from here, so the Monthly Approval
tab, the Monthly Status Report and payroll always agree.

Weekly-off policy is configurable per entity (stored on `entity_payroll_policy`):
    weekly_off_days : list[int]  — Python weekday ints that are off EVERY week (0=Mon … 6=Sun)
    saturday_rule   : 'none' | 'all' | '2_4' | '1_3'
                      extra rule applied to Saturdays when 5 is not in weekly_off_days
"""
import calendar as _cal
from datetime import date

from database import db

DEFAULT_WEEKLY_OFF = [6]          # Sunday
DEFAULT_SATURDAY_RULE = "none"
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SATURDAY_RULES = {
    "none": "No Saturday off",
    "all": "Every Saturday off",
    "2_4": "2nd & 4th Saturday off",
    "1_3": "1st & 3rd Saturday off",
}


def calendar_days(month: str) -> int:
    y, m = int(month[:4]), int(month[5:7])
    return _cal.monthrange(y, m)[1]


def month_dates(month: str) -> list:
    return [f"{month}-{d:02d}" for d in range(1, calendar_days(month) + 1)]


async def get_weekly_off_policy(entity_id: str) -> dict:
    row = await db.entity_payroll_policy.find_one({"entity_id": entity_id}, {"_id": 0}) or {}
    days = row.get("weekly_off_days")
    if not isinstance(days, list):
        days = list(DEFAULT_WEEKLY_OFF)
    days = sorted({int(d) for d in days if 0 <= int(d) <= 6})
    rule = (row.get("saturday_rule") or DEFAULT_SATURDAY_RULE).lower()
    if rule not in SATURDAY_RULES:
        rule = DEFAULT_SATURDAY_RULE
    return {"weekly_off_days": days, "saturday_rule": rule}


def policy_description(policy: dict) -> str:
    names = ", ".join(WEEKDAY_NAMES[d] for d in policy["weekly_off_days"]) or "None"
    extra = SATURDAY_RULES.get(policy["saturday_rule"], "")
    if policy["saturday_rule"] != "none" and 5 not in policy["weekly_off_days"]:
        return f"{names} + {extra}"
    return names


def weekly_off_dates(month: str, policy: dict) -> set:
    """All dates of the month that are a weekly off per the entity policy."""
    y, m = int(month[:4]), int(month[5:7])
    off = set(policy.get("weekly_off_days") or [])
    rule = policy.get("saturday_rule") or "none"
    out, sat_n = set(), 0
    for d in range(1, calendar_days(month) + 1):
        wd = date(y, m, d).weekday()
        iso = f"{month}-{d:02d}"
        if wd == 5:
            sat_n += 1
        if wd in off or (wd == 5 and (
            rule == "all"
            or (rule == "2_4" and sat_n in (2, 4))
            or (rule == "1_3" and sat_n in (1, 3))
        )):
            out.add(iso)
    return out


async def month_calendar(entity_id: str, month: str) -> dict:
    """Resolve the month into weekly offs / declared holidays / working days.

    `month_holidays` rows carry a `holiday_type`:
      * 'weekly_off'  → an extra weekly off HR marked by hand
      * 'working_day' → an exception: a policy weekly off that IS a working day this month
      * anything else → a declared paid holiday
    A date is never counted in two buckets.
    """
    policy = await get_weekly_off_policy(entity_id)
    rows = await db.month_holidays.find(
        {"entity_id": entity_id,
         "date": {"$gte": f"{month}-01", "$lte": f"{month}-{calendar_days(month):02d}"}},
        {"_id": 0, "date": 1, "label": 1, "holiday_type": 1},
    ).to_list(200)

    labels = {r["date"]: (r.get("label") or "Holiday") for r in rows}
    marked_week_off = {r["date"] for r in rows if (r.get("holiday_type") or "") == "weekly_off"}
    working_days_ex = {r["date"] for r in rows if (r.get("holiday_type") or "") == "working_day"}
    policy_dates = weekly_off_dates(month, policy)
    week_off = (policy_dates | marked_week_off) - working_days_ex
    holidays = {r["date"] for r in rows
                if (r.get("holiday_type") or "") not in ("weekly_off", "working_day")} - week_off

    total = calendar_days(month)
    return {
        "month": month,
        "month_days": total,
        "policy": policy,
        "policy_text": policy_description(policy),
        "policy_week_off_dates": policy_dates,
        "marked_week_off_dates": marked_week_off,
        "working_day_dates": working_days_ex,
        "week_off_dates": week_off,
        "holiday_dates": holidays,
        "labels": labels,
        "working_days": max(0, total - len(week_off) - len(holidays)),
    }
