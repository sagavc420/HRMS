import re
import logging
from datetime import datetime, timezone

from database import db

logger = logging.getLogger(__name__)

# A hardcoded /30 or /31 used as a month-days divisor → dynamic [DAYS IN MONTH].
# The lookahead keeps longer numbers and decimals safe: /300, /310, /31.5 are left alone.
_DIVISOR_RE = re.compile(r"/\s*3[01](?![\d.])")


def _fix(expr):
    if not expr or not isinstance(expr, str):
        return expr, False
    new = _DIVISOR_RE.sub("/[DAYS IN MONTH]", expr)
    return new, (new != expr)


async def migrate_month_days_divisor():
    """One-time: rewrite hardcoded /30 and /31 month-day divisors in Excel salary-template
    formulas to the dynamic [DAYS IN MONTH] token so proration follows the real month length.
    Idempotent — guarded by a flag in app_migrations, so it runs once per database."""
    if await db.app_migrations.find_one({"key": "migrate_month_days_divisor_v1"}):
        return
    changed = 0
    async for t in db.salary_excel_templates.find({}):
        cols = t.get("columns") or []
        touched = False
        for c in cols:
            if c.get("kind") == "formula":
                new_f, did = _fix(c.get("formula"))
                if did:
                    c["formula"] = new_f
                    touched = True
        if touched:
            await db.salary_excel_templates.update_one(
                {"_id": t["_id"]}, {"$set": {"columns": cols}})
            changed += 1
    await db.app_migrations.insert_one({
        "key": "migrate_month_days_divisor_v1",
        "done_at": datetime.now(timezone.utc).isoformat(),
        "templates_updated": changed,
    })
    logger.info(f"migrate_month_days_divisor: updated {changed} template(s)")
