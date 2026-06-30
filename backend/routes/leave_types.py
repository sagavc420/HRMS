"""
Leave Types — custom leave type management.

Allows Super Admin to create GLOBAL leave types and HR / Institute Admin to create
ENTITY-SPECIFIC types. Built-in legacy types live in config.LEAVE_TYPES and are
always returned alongside the custom ones.
"""
from fastapi import APIRouter, HTTPException, Depends
from typing import Optional, List
from datetime import datetime, timezone
import uuid
import logging

from database import db
from auth import get_current_user
from helpers.audit import log_audit
from helpers.entity_tree import get_descendant_entity_ids
from config import LEAVE_TYPES as BUILTIN_LEAVE_TYPES

logger = logging.getLogger(__name__)
router = APIRouter()


def _can_manage_global(user: dict) -> bool:
    return (user.get("role") or "").lower() in ("super_admin", "admin")


def _can_manage_entity(user: dict) -> bool:
    return (user.get("role") or "").lower() in (
        "super_admin", "admin", "hr", "institute_admin", "branch_admin"
    )


@router.get("/leaves/types")
async def list_leave_types(
    entity_id: Optional[str] = None,
    include_builtins: bool = True,
    include_inactive: bool = False,
    current_user: dict = Depends(get_current_user),
):
    """Return all leave types visible to the caller:
      - Built-in types (CL, EL, ML, etc.) when include_builtins=True
      - All GLOBAL custom types
      - ENTITY-specific types for the caller's entity sub-tree (or `entity_id` override)
    """
    query: dict = {}
    if not include_inactive:
        query["is_active"] = {"$ne": False}

    # Build entity filter
    scope_entity = entity_id or current_user.get("entity_id")
    role = (current_user.get("role") or "").lower()
    if role == "super_admin" and not entity_id:
        # super_admin sees everything if no entity filter passed
        entity_filter = None
    elif scope_entity:
        ids = await get_descendant_entity_ids(scope_entity)
        entity_filter = {"$or": [{"scope": "global"}, {"entity_id": {"$in": ids}}]}
    else:
        entity_filter = {"scope": "global"}

    if entity_filter:
        query = {"$and": [query, entity_filter]} if query else entity_filter

    custom = await db.leave_types.find(query, {"_id": 0}).sort([("scope", 1), ("name", 1)]).to_list(2000)

    result = []
    if include_builtins:
        for n in BUILTIN_LEAVE_TYPES:
            result.append({
                "id": f"builtin_{n.replace(' ', '_').lower()}",
                "name": n,
                "scope": "builtin",
                "entity_id": None,
                "default_quota": 12 if n in ("Casual Leave", "Earned Leave") else 10,
                "allow_negative_balance": False,
                "is_active": True,
                "editable": False,
            })
    for r in custom:
        r["editable"] = True
        result.append(r)
    return result


@router.post("/leaves/types")
async def create_leave_type(
    name: str,
    scope: str = "entity",
    entity_id: Optional[str] = None,
    default_quota: float = 0,
    allow_negative_balance: bool = False,
    description: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Create a new leave type.
    `scope` = 'global' (campus-wide; super_admin only) OR 'entity' (institute/branch).
    """
    scope = scope.lower().strip()
    if scope not in ("global", "entity"):
        raise HTTPException(status_code=400, detail="scope must be 'global' or 'entity'")

    if scope == "global":
        if not _can_manage_global(current_user):
            raise HTTPException(status_code=403, detail="Only Super Admin / Admin can create global leave types")
        target_entity = None
    else:
        if not _can_manage_entity(current_user):
            raise HTTPException(status_code=403, detail="Only HR / Admin can create entity leave types")
        target_entity = entity_id or current_user.get("entity_id")
        if not target_entity:
            raise HTTPException(status_code=400, detail="entity_id required for entity-scoped leave type")

    name = (name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    if name.lower() in [t.lower() for t in BUILTIN_LEAVE_TYPES]:
        raise HTTPException(status_code=409, detail=f"'{name}' is already a built-in leave type")

    # Uniqueness inside the scope
    dup_query = {"name": {"$regex": f"^{name}$", "$options": "i"}, "scope": scope}
    if scope == "entity":
        dup_query["entity_id"] = target_entity
    existing = await db.leave_types.find_one(dup_query)
    if existing:
        raise HTTPException(status_code=409, detail=f"Leave type '{name}' already exists in this scope")

    payload = {
        "id": f"lt_{uuid.uuid4().hex[:10]}",
        "name": name,
        "scope": scope,
        "entity_id": target_entity,
        "default_quota": float(default_quota or 0),
        "allow_negative_balance": bool(allow_negative_balance),
        "description": description,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.leave_types.insert_one(payload)
    payload.pop("_id", None)
    await log_audit(
        current_user, "create_leave_type", "leave_type", payload["id"],
        f"Created {scope} leave type '{name}'" + (f" for {target_entity}" if target_entity else ""),
    )
    return payload


@router.put("/leaves/types/{leave_type_id}")
async def update_leave_type(
    leave_type_id: str,
    name: Optional[str] = None,
    default_quota: Optional[float] = None,
    allow_negative_balance: Optional[bool] = None,
    description: Optional[str] = None,
    is_active: Optional[bool] = None,
    current_user: dict = Depends(get_current_user),
):
    existing = await db.leave_types.find_one({"id": leave_type_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Leave type not found")

    if existing["scope"] == "global":
        if not _can_manage_global(current_user):
            raise HTTPException(status_code=403, detail="Only Super Admin / Admin can edit global leave types")
    else:
        if not _can_manage_entity(current_user):
            raise HTTPException(status_code=403, detail="Only HR / Admin can edit entity leave types")
        if (current_user.get("role") or "").lower() != "super_admin":
            # Must be inside scope
            scope_entity = current_user.get("entity_id")
            ids = await get_descendant_entity_ids(scope_entity) if scope_entity else []
            if existing.get("entity_id") not in ids:
                raise HTTPException(status_code=403, detail="Leave type is outside your scope")

    updates: dict = {"updated_at": datetime.now(timezone.utc).isoformat(),
                     "updated_by": current_user.get("user_id")}
    if name is not None and name.strip():
        new_name = name.strip()
        if new_name.lower() in [t.lower() for t in BUILTIN_LEAVE_TYPES]:
            raise HTTPException(status_code=409, detail=f"'{new_name}' clashes with a built-in")
        # Uniqueness check in the same scope
        dup_query = {
            "name": {"$regex": f"^{new_name}$", "$options": "i"},
            "scope": existing["scope"],
            "id": {"$ne": leave_type_id},
        }
        if existing["scope"] == "entity":
            dup_query["entity_id"] = existing["entity_id"]
        dup = await db.leave_types.find_one(dup_query)
        if dup:
            raise HTTPException(status_code=409, detail=f"Another leave type named '{new_name}' already exists")
        updates["name"] = new_name
    if default_quota is not None:
        if default_quota < 0:
            raise HTTPException(status_code=400, detail="default_quota must be >= 0")
        updates["default_quota"] = float(default_quota)
    if allow_negative_balance is not None:
        updates["allow_negative_balance"] = bool(allow_negative_balance)
    if description is not None:
        updates["description"] = description
    if is_active is not None:
        updates["is_active"] = bool(is_active)

    await db.leave_types.update_one({"id": leave_type_id}, {"$set": updates})
    await log_audit(
        current_user, "update_leave_type", "leave_type", leave_type_id,
        f"Updated leave type {leave_type_id}: {list(updates.keys())}",
    )
    updated = await db.leave_types.find_one({"id": leave_type_id}, {"_id": 0})
    return updated


@router.delete("/leaves/types/{leave_type_id}")
async def delete_leave_type(
    leave_type_id: str,
    hard: bool = False,
    current_user: dict = Depends(get_current_user),
):
    """Soft-delete (default) by setting is_active=False. Pass hard=True for permanent delete
    (only when no leaves of this type exist)."""
    existing = await db.leave_types.find_one({"id": leave_type_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Leave type not found")

    if existing["scope"] == "global":
        if not _can_manage_global(current_user):
            raise HTTPException(status_code=403, detail="Only Super Admin / Admin can delete global leave types")
    else:
        if not _can_manage_entity(current_user):
            raise HTTPException(status_code=403, detail="Only HR / Admin can delete entity leave types")

    if hard:
        # Check that no leave requests use this name
        used = await db.leaves.count_documents({"leave_type": existing["name"]})
        if used:
            raise HTTPException(
                status_code=409,
                detail=f"{used} existing leave request(s) use this type. Soft-delete (deactivate) instead.",
            )
        await db.leave_types.delete_one({"id": leave_type_id})
    else:
        await db.leave_types.update_one(
            {"id": leave_type_id},
            {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc).isoformat(),
                      "updated_by": current_user.get("user_id")}},
        )
    await log_audit(
        current_user, "delete_leave_type", "leave_type", leave_type_id,
        f"{'Hard' if hard else 'Soft'}-deleted leave type {leave_type_id}",
    )
    return {"message": "Deleted" if hard else "Deactivated"}
