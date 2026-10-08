"""Campus master data lists — the single source of truth for Department, Designation,
Category, Appointment Type, Pay Scale, Bank, Qualification and Blood Group.

Each list is scoped per entity (institute / branch), stored on `master_data_entries`:
    {entry_id, type, value, entity_id, active, display_order, ...}

When a list has at least one active entry for a (type, entity), new / bulk-uploaded
staff MUST use a value from it (strict consistency — the value is matched
case-insensitively and normalised to the stored casing). An empty list means the
type is not configured yet for that entity, so any value is accepted.
"""
from database import db

# type key -> human label
MASTER_TYPES = {
    "department": "Department",
    "designation": "Designation",
    "category": "Category",
    "appointment_type": "Appointment Type",
    "pay_scale": "Pay Scale",
    "bank": "Bank",
    "qualification": "Qualification",
    "blood_group": "Blood Group",
}

# Types that are strictly enforced on employee create / bulk upload.
ENFORCED_TYPES = ("department", "designation", "category", "appointment_type")

# Which employee field each master type maps to.
FIELD_FOR_TYPE = {
    "department": "department",
    "designation": "designation",
    "category": "category",
    "appointment_type": "appointment_type",
    "pay_scale": "pay_scale",
    "bank": "bank_name",
    "qualification": "highest_qualification",
    "blood_group": "blood_group",
}


async def get_master_values(data_type: str, entity_id: str) -> list:
    """Sorted list of active values for one (type, entity)."""
    if not entity_id:
        return []
    rows = await db.master_data_entries.find(
        {"type": data_type, "entity_id": entity_id, "active": {"$ne": False}},
        {"_id": 0, "value": 1},
    ).to_list(2000)
    return sorted({(r.get("value") or "").strip() for r in rows if (r.get("value") or "").strip()})


async def get_master_map(entity_id: str) -> dict:
    """All configured lists for an entity, grouped by type (every type key present)."""
    out = {t: [] for t in MASTER_TYPES}
    if not entity_id:
        return out
    rows = await db.master_data_entries.find(
        {"entity_id": entity_id, "active": {"$ne": False}}, {"_id": 0, "type": 1, "value": 1},
    ).to_list(10000)
    tmp = {t: set() for t in MASTER_TYPES}
    for r in rows:
        t = r.get("type")
        v = (r.get("value") or "").strip()
        if t in tmp and v:
            tmp[t].add(v)
    for t, vals in tmp.items():
        out[t] = sorted(vals)
    return out


async def enforce_and_normalize(entity_id: str, emp: dict):
    """Validate an employee dict's enforced fields against the master lists.

    Returns (updates, errors):
      * updates — {field: canonical_value} for fields whose casing needs normalising.
      * errors  — human-readable messages for values not present in a non-empty list.
    Enforcement is skipped for any (type, entity) whose list is empty.
    """
    updates, errors = {}, []
    for data_type in ENFORCED_TYPES:
        field = FIELD_FOR_TYPE[data_type]
        raw = emp.get(field)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        allowed = await get_master_values(data_type, entity_id)
        if not allowed:
            continue
        v = str(raw).strip()
        match = next((a for a in allowed if a.lower() == v.lower()), None)
        if match is None:
            errors.append(
                f"{MASTER_TYPES[data_type]} '{v}' is not in the master list for this "
                f"institute. Add it under Master Data first, or pick one of: {', '.join(allowed)}."
            )
        elif match != v:
            updates[field] = match
    return updates, errors
