"""One-time seed of the two starter salary templates the campus uses:
  - Teaching (Engineering)  : standard teaching-staff columns, all from payroll fields
  - Gurumauli Services      : outsourced-agency columns (Washing/Service Charges/ESIC 3.25% etc.)

Idempotent: guarded by a `seed_salary_templates_v1` flag in `app_migrations`, so it runs
once per database (preview + production) and never recreates a template the user later deletes.
Appointment types are left EMPTY on purpose — HR assigns each template to its real appointment
type in the builder (so payroll is never mis-routed by a wrong guess).
"""
import logging
from datetime import datetime, timezone

from database import db

# Teaching (Engineering) — every column is a built-in payroll field (earned this month).
TEACHING_HEADS = [
    {"head_id": "tea_present", "label": "Present Days", "bucket": "info", "source_type": "field", "field_key": "present_days"},
    {"head_id": "tea_pay", "label": "Pay", "bucket": "earning", "source_type": "field", "field_key": "basic"},
    {"head_id": "tea_agp", "label": "A.G.P.", "bucket": "earning", "source_type": "field", "field_key": "agp"},
    {"head_id": "tea_da", "label": "D.A.", "bucket": "earning", "source_type": "field", "field_key": "da"},
    {"head_id": "tea_hra", "label": "H.R.A.", "bucket": "earning", "source_type": "field", "field_key": "hra"},
    {"head_id": "tea_cla", "label": "C.L.A.", "bucket": "earning", "source_type": "field", "field_key": "cla"},
    {"head_id": "tea_hod", "label": "H.O.D. Allowance", "bucket": "earning", "source_type": "field", "field_key": "hod_allowance"},
    {"head_id": "tea_special", "label": "Special Allowance", "bucket": "earning", "source_type": "field", "field_key": "special_allowance"},
    {"head_id": "tea_arrears", "label": "Arrears", "bucket": "earning", "source_type": "field", "field_key": "arrears"},
    {"head_id": "tea_pf", "label": "Provident Fund", "bucket": "deduction", "source_type": "field", "field_key": "pf"},
    {"head_id": "tea_pt", "label": "Profession Tax", "bucket": "deduction", "source_type": "field", "field_key": "professional_tax"},
    {"head_id": "tea_esic", "label": "ESIC", "bucket": "deduction", "source_type": "field", "field_key": "esic"},
    {"head_id": "tea_tds", "label": "TDS", "bucket": "deduction", "source_type": "field", "field_key": "tds"},
    {"head_id": "tea_advance", "label": "Advance", "bucket": "deduction", "source_type": "field", "field_key": "advance"},
    {"head_id": "tea_elec", "label": "Electricity", "bucket": "deduction", "source_type": "field", "field_key": "electricity"},
    {"head_id": "tea_lm", "label": "Local Mart Deduction", "bucket": "deduction", "source_type": "field", "field_key": "local_mart"},
]

# Gurumauli Services — Basic+DA & HRA from payroll, ESIC auto (3.25% of Basic+DA),
# agency-specific allowances/deductions entered per employee.
GURUMAULI_HEADS = [
    {"head_id": "gm_monthly", "label": "Monthly Days", "bucket": "info", "source_type": "field", "field_key": "monthly_days"},
    {"head_id": "gm_basicda", "label": "Earned Basic + D.A.", "bucket": "earning", "source_type": "field", "field_key": "basic_da"},
    {"head_id": "gm_hra", "label": "H.R.A.", "bucket": "earning", "source_type": "field", "field_key": "hra"},
    {"head_id": "gm_washing", "label": "Washing Allowance", "bucket": "earning", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_special", "label": "Special Allowance", "bucket": "earning", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_service", "label": "Service Charges", "bucket": "earning", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_arrears", "label": "Arrears", "bucket": "earning", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_esic", "label": "ESIC @3.25%", "bucket": "deduction", "source_type": "formula", "formula_base": "basic_da", "formula_percent": 3.25},
    {"head_id": "gm_bus", "label": "Bus Charges", "bucket": "deduction", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_canteen", "label": "Canteen Allowance", "bucket": "deduction", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_conveyance", "label": "Conveyance Allowance", "bucket": "deduction", "source_type": "fixed", "default_amount": 0},
    {"head_id": "gm_advance", "label": "Advance", "bucket": "deduction", "source_type": "fixed", "default_amount": 0},
]


def _full(heads):
    out = []
    for i, h in enumerate(heads):
        d = {"field_key": None, "formula_base": None, "formula_percent": None,
             "default_amount": 0, "prorate": False}
        d.update(h)
        d["order"] = i
        out.append(d)
    return out


async def ensure_default_salary_templates():
    try:
        now = datetime.now(timezone.utc).isoformat()
        # Backfill the new per-institute + lock fields on any pre-existing templates
        # (runs every startup, idempotent). Starter templates are locked so they keep
        # driving payroll; every other legacy template defaults to draft (unlocked).
        await db.salary_templates.update_many(
            {"entity_ids": {"$exists": False}}, {"$set": {"entity_ids": []}})
        await db.salary_templates.update_many(
            {"locked": {"$exists": False},
             "template_id": {"$in": ["tmpl_seed_teaching", "tmpl_seed_gurumauli"]}},
            {"$set": {"locked": True}})
        await db.salary_templates.update_many(
            {"locked": {"$exists": False}}, {"$set": {"locked": False}})

        if await db.app_migrations.find_one({"key": "seed_salary_templates_v1"}):
            return
        for tid, name, desc, heads in [
            ("tmpl_seed_teaching", "Teaching (Engineering)",
             "Standard teaching-staff salary sheet (engineering). Assign your teaching appointment type.", TEACHING_HEADS),
            ("tmpl_seed_gurumauli", "Gurumauli Services",
             "Outsourced Gurumauli services-staff salary sheet. Assign the Gurumauli/Services appointment type, "
             "then enter each person's Washing/Service/Bus/Canteen/Conveyance amounts.", GURUMAULI_HEADS),
        ]:
            if await db.salary_templates.find_one({"name": name}):
                continue
            await db.salary_templates.insert_one({
                "template_id": tid, "name": name, "description": desc,
                "entity_ids": [], "appointment_types": [], "heads": _full(heads),
                "is_active": True, "locked": True,
                "created_by": "System (starter template)", "created_at": now, "updated_at": now,
            })
        await db.app_migrations.insert_one({"key": "seed_salary_templates_v1", "done_at": now})
        logging.info("Seeded starter salary templates: Teaching (Engineering), Gurumauli Services")
    except Exception as e:
        logging.error(f"seed_salary_templates failed: {e}")
