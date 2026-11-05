"""One-time migration: convert stored Excel-salary-template formulas from cell-letter form
(=D2+E2+F2) to the name-based form (=[Basic]+[DA]+[HRA]). Safe to run repeatedly."""
import asyncio

from database import db
from helpers.excel_salary import normalize_formula


async def main():
    tmpls = await db.salary_excel_templates.find({}).to_list(1000)
    changed = 0
    for t in tmpls:
        cols = t.get("columns") or []
        touched = False
        for c in cols:
            if c.get("kind") == "formula" and c.get("formula"):
                new = normalize_formula(c["formula"], cols)
                if new != (c["formula"] or "").lstrip("="):
                    c["formula"] = new
                    touched = True
        if touched:
            await db.salary_excel_templates.update_one(
                {"template_id": t["template_id"]}, {"$set": {"columns": cols}})
            changed += 1
            print(f"migrated: {t.get('name')} ({t['template_id']})")
    print(f"done. templates updated: {changed}/{len(tmpls)}")


if __name__ == "__main__":
    asyncio.run(main())
