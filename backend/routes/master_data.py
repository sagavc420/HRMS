"""Master Data Management — HR/Admin curate the campus reference lists
(Department, Designation, Category, Appointment Type, Pay Scale, Bank,
Qualification, Blood Group) per institute / branch.

These lists are the single source of truth: when a list is populated, new and
bulk-uploaded staff are forced to use one of its values (see
`helpers/master_data.enforce_and_normalize`), so the same clean values flow into
every filter and report.
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.entity_tree import get_descendant_entity_ids
from helpers.master_data import MASTER_TYPES, ENFORCED_TYPES, FIELD_FOR_TYPE

logger = logging.getLogger(__name__)
router = APIRouter()

MANAGE_ROLES = ("super_admin", "admin", "hr", "institute_admin", "branch_admin", "principal")


def _can_manage(user: dict) -> bool:
    return (user.get("role") or "").lower() in MANAGE_ROLES


async def _assert_entity_scope(user: dict, entity_id: str):
    """Non-super-admins may only manage master data inside their own subtree."""
    if not entity_id:
        raise HTTPException(status_code=400, detail="Select an institute / branch first")
    role = (user.get("role") or "").lower()
    if role in ("super_admin", "admin"):
        return
    caller = user.get("entity_id")
    if not caller:
        raise HTTPException(status_code=403, detail="Your account is not scoped to any institute/branch")
    allowed = await get_descendant_entity_ids(caller)
    if entity_id not in allowed:
        raise HTTPException(status_code=403, detail="You can only manage master data for your own institute/branch")


def _valid_type(t: str) -> str:
    t = (t or "").strip().lower()
    if t not in MASTER_TYPES:
        raise HTTPException(status_code=400, detail=f"Unknown master type. Allowed: {', '.join(MASTER_TYPES)}")
    return t


async def _usage_counts(entity_id: str, data_type: str) -> dict:
    """value(lowercased) -> number of employees in this entity using it."""
    field = FIELD_FOR_TYPE[data_type]
    pipeline = [
        {"$match": {"entity_id": entity_id, field: {"$nin": [None, ""]}}},
        {"$group": {"_id": f"${field}", "n": {"$sum": 1}}},
    ]
    out = {}
    async for row in db.employees.aggregate(pipeline):
        key = (row.get("_id") or "")
        if isinstance(key, str) and key.strip():
            out[key.strip().lower()] = row.get("n", 0)
    return out


@router.get("/master-data")
async def list_master_data(entity_id: str, current_user: dict = Depends(get_current_user)):
    """All master lists for an entity, with per-value usage counts."""
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can view master data")
    await _assert_entity_scope(current_user, entity_id)

    rows = await db.master_data_entries.find(
        {"entity_id": entity_id}, {"_id": 0}
    ).to_list(20000)

    entries = {t: [] for t in MASTER_TYPES}
    for r in rows:
        t = r.get("type")
        if t in entries:
            entries[t].append(r)

    # attach usage counts per type
    data = {}
    for t in MASTER_TYPES:
        usage = await _usage_counts(entity_id, t)
        items = sorted(entries[t], key=lambda e: (
            e.get("display_order") if isinstance(e.get("display_order"), (int, float)) else 999999,
            (e.get("value") or "").lower(),
        ))
        for it in items:
            it["in_use"] = usage.get((it.get("value") or "").strip().lower(), 0)
        data[t] = items

    meta = [{"key": t, "label": MASTER_TYPES[t], "enforced": t in ENFORCED_TYPES,
             "field": FIELD_FOR_TYPE[t], "count": len(data[t])} for t in MASTER_TYPES]
    return {"entity_id": entity_id, "meta": meta, "entries": data}


@router.post("/master-data")
async def create_master_data(body: dict, current_user: dict = Depends(get_current_user)):
    """Add a value to a list. Body: {entity_id, type, value}."""
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit master data")
    entity_id = (body.get("entity_id") or "").strip()
    await _assert_entity_scope(current_user, entity_id)
    data_type = _valid_type(body.get("type"))
    value = (body.get("value") or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail="Value cannot be empty")

    dup = await db.master_data_entries.find_one(
        {"entity_id": entity_id, "type": data_type,
         "value": {"$regex": f"^{_escape(value)}$", "$options": "i"}}, {"_id": 0})
    if dup:
        raise HTTPException(status_code=409, detail=f"{MASTER_TYPES[data_type]} '{value}' already exists")

    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "entry_id": f"md_{uuid.uuid4().hex[:10]}",
        "entity_id": entity_id,
        "type": data_type,
        "value": value,
        "active": True,
        "display_order": int(body.get("display_order") or 0),
        "created_by": current_user.get("user_id"),
        "created_at": now,
        "updated_at": now,
    }
    await db.master_data_entries.insert_one(doc)
    doc.pop("_id", None)
    await log_audit(current_user, "create", "master_data", doc["entry_id"],
                    f"Added {MASTER_TYPES[data_type]} '{value}' for {entity_id}")
    return {"message": f"{MASTER_TYPES[data_type]} '{value}' added", "entry": doc}


@router.put("/master-data/{entry_id}")
async def update_master_data(entry_id: str, body: dict, current_user: dict = Depends(get_current_user)):
    """Rename / activate / reorder a value. Renaming cascades to every employee of the
    entity that currently uses the old value (so it stays consistent everywhere)."""
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit master data")
    entry = await db.master_data_entries.find_one({"entry_id": entry_id}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Master data entry not found")
    await _assert_entity_scope(current_user, entry["entity_id"])

    updates = {"updated_at": datetime.now(timezone.utc).isoformat()}
    cascaded = 0
    if "active" in body:
        updates["active"] = bool(body["active"])
    if "display_order" in body and body["display_order"] is not None:
        updates["display_order"] = int(body["display_order"])

    new_value = (body.get("value") or "").strip() if body.get("value") is not None else None
    if new_value and new_value != entry["value"]:
        clash = await db.master_data_entries.find_one(
            {"entity_id": entry["entity_id"], "type": entry["type"], "entry_id": {"$ne": entry_id},
             "value": {"$regex": f"^{_escape(new_value)}$", "$options": "i"}}, {"_id": 0})
        if clash:
            raise HTTPException(status_code=409, detail=f"'{new_value}' already exists in this list")
        # Cascade the rename onto employee records that use the old value.
        field = FIELD_FOR_TYPE[entry["type"]]
        res = await db.employees.update_many(
            {"entity_id": entry["entity_id"], field: entry["value"]},
            {"$set": {field: new_value}})
        cascaded = res.modified_count
        updates["value"] = new_value

    await db.master_data_entries.update_one({"entry_id": entry_id}, {"$set": updates})
    await log_audit(current_user, "update", "master_data", entry_id,
                    f"{MASTER_TYPES[entry['type']]} '{entry['value']}' → "
                    f"{updates.get('value', entry['value'])} ({cascaded} staff updated)")
    msg = "Master data updated"
    if cascaded:
        msg += f" — {cascaded} staff record(s) renamed to match"
    return {"message": msg, "cascaded": cascaded}


@router.delete("/master-data/{entry_id}")
async def delete_master_data(entry_id: str, force: bool = False,
                             current_user: dict = Depends(get_current_user)):
    """Delete a value. Blocked (409) when staff still use it, unless force=true."""
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can delete master data")
    entry = await db.master_data_entries.find_one({"entry_id": entry_id}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Master data entry not found")
    await _assert_entity_scope(current_user, entry["entity_id"])

    field = FIELD_FOR_TYPE[entry["type"]]
    in_use = await db.employees.count_documents(
        {"entity_id": entry["entity_id"], field: entry["value"]})
    if in_use > 0 and not force:
        raise HTTPException(
            status_code=409,
            detail=(f"{in_use} staff member(s) still use {MASTER_TYPES[entry['type']]} "
                    f"'{entry['value']}'. Reassign them first, or confirm force delete."))
    await db.master_data_entries.delete_one({"entry_id": entry_id})
    await log_audit(current_user, "delete", "master_data", entry_id,
                    f"Deleted {MASTER_TYPES[entry['type']]} '{entry['value']}' "
                    f"for {entry['entity_id']} (in_use={in_use}, force={force})")
    return {"message": f"{MASTER_TYPES[entry['type']]} '{entry['value']}' deleted",
            "in_use": in_use}


@router.post("/master-data/import-existing")
async def import_existing_values(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Seed the lists from the distinct values already present on staff records of this
    entity — the one-click way to bootstrap a clean master list without breaking uploads."""
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only HR / Admin can edit master data")
    await _assert_entity_scope(current_user, entity_id)

    now = datetime.now(timezone.utc).isoformat()
    added = {}
    for data_type in MASTER_TYPES:
        field = FIELD_FOR_TYPE[data_type]
        distinct = await db.employees.distinct(field, {"entity_id": entity_id})
        existing = {v.lower() for v in await _values_only(entity_id, data_type)}
        n = 0
        for raw in distinct:
            v = (raw or "").strip() if isinstance(raw, str) else ""
            if not v or v.lower() in existing:
                continue
            await db.master_data_entries.insert_one({
                "entry_id": f"md_{uuid.uuid4().hex[:10]}",
                "entity_id": entity_id, "type": data_type, "value": v,
                "active": True, "display_order": 0,
                "created_by": current_user.get("user_id"),
                "created_at": now, "updated_at": now, "imported": True,
            })
            existing.add(v.lower())
            n += 1
        if n:
            added[data_type] = n
    total = sum(added.values())
    await log_audit(current_user, "import", "master_data", entity_id,
                    f"Imported {total} value(s) from existing staff for {entity_id}: {added}")
    return {"message": f"Imported {total} value(s) from existing staff", "added": added}


async def _values_only(entity_id: str, data_type: str) -> list:
    rows = await db.master_data_entries.find(
        {"entity_id": entity_id, "type": data_type}, {"_id": 0, "value": 1}).to_list(5000)
    return [(r.get("value") or "").strip() for r in rows if (r.get("value") or "").strip()]


def _escape(s: str) -> str:
    import re
    return re.escape(s)
