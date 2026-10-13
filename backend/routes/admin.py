from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging
import re as _re

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from config import ALL_PERMISSIONS, DEFAULT_ROLES, HIDEABLE_MODULES, HIDEABLE_MODULE_KEYS
from models import (Attendance, Department, DepartmentCreate, Employee, Entity, EntityCreate,
                    LeaveRequest, Role, RoleCreate, RoleUpdate, UserApproval, UserUpdate)
from config import LEAVE_TYPES
from pydantic import BaseModel, EmailStr
from helpers.audit import log_audit
from helpers.entity_tree import get_descendant_entity_ids

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== ROLE MANAGEMENT ENDPOINTS ====================

@router.get("/roles")
async def get_roles(entity_id: Optional[str] = None, current_user: dict = Depends(require_permission("roles.view"))):
    """Get all roles (system + custom), with any admin overrides already merged in."""
    overrides = {o["role_code"]: o for o in await db.role_overrides.find({}, {"_id": 0}).to_list(100)}
    system_roles = []
    for code, role_data in DEFAULT_ROLES.items():
        ov = overrides.get(code) or {}
        perms = ov["permissions"] if ov.get("permissions") is not None else role_data["permissions"]
        system_roles.append({
            "role_id": f"system_{code}",
            "code": code,
            "name": role_data["name"],
            "description": role_data["description"],
            "permissions": perms,
            "default_permissions": role_data["permissions"],
            "hidden_modules": ov.get("hidden_modules", []),
            "is_system_role": True,
            "is_customized": bool(ov),
            "is_active": True
        })

    # Get custom roles
    query = {}
    if entity_id:
        query["$or"] = [{"entity_id": entity_id}, {"entity_id": None}]

    custom_roles = await db.roles.find(query, {"_id": 0}).to_list(100)
    for r in custom_roles:
        r.setdefault("hidden_modules", [])

    return {"system_roles": system_roles, "custom_roles": custom_roles}


@router.get("/role-modules")
async def get_role_modules(current_user: dict = Depends(require_permission("roles.view"))):
    """The list of modules that can be hidden per-role (key + label)."""
    return [{"key": m["key"], "label": m["label"]} for m in HIDEABLE_MODULES]


class BuiltinRoleUpdate(BaseModel):
    permissions: Optional[List[str]] = None
    hidden_modules: Optional[List[str]] = None


@router.put("/roles/builtin/{role_code}")
async def update_builtin_role(role_code: str, body: BuiltinRoleUpdate,
                              current_user: dict = Depends(require_permission("roles.edit"))):
    """Edit a built-in (system) role's permissions and/or hidden modules. Stored as an override;
    the config defaults stay intact so the role can always be reset."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only super admin can edit built-in roles")
    if role_code not in DEFAULT_ROLES:
        raise HTTPException(status_code=404, detail="Unknown built-in role")
    if role_code == "super_admin":
        raise HTTPException(status_code=400, detail="The Super Administrator role cannot be restricted")

    set_fields = {"role_code": role_code, "updated_at": datetime.now(timezone.utc).isoformat(),
                  "updated_by": current_user.get("user_id")}
    if body.permissions is not None:
        invalid = [p for p in body.permissions if p not in ALL_PERMISSIONS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid permissions: {invalid}")
        set_fields["permissions"] = body.permissions
    if body.hidden_modules is not None:
        invalid = [m for m in body.hidden_modules if m not in HIDEABLE_MODULE_KEYS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Unknown modules: {invalid}")
        set_fields["hidden_modules"] = body.hidden_modules

    await db.role_overrides.update_one({"role_code": role_code}, {"$set": set_fields}, upsert=True)
    await log_audit(current_user, "update", "role", f"system_{role_code}",
                    f"Edited built-in role '{role_code}'")
    return await db.role_overrides.find_one({"role_code": role_code}, {"_id": 0})


@router.post("/roles/builtin/{role_code}/reset")
async def reset_builtin_role(role_code: str,
                             current_user: dict = Depends(require_permission("roles.edit"))):
    """Reset a built-in role back to its original defaults (removes any override)."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only super admin can reset built-in roles")
    if role_code not in DEFAULT_ROLES:
        raise HTTPException(status_code=404, detail="Unknown built-in role")
    await db.role_overrides.delete_one({"role_code": role_code})
    await log_audit(current_user, "reset", "role", f"system_{role_code}",
                    f"Reset built-in role '{role_code}' to defaults")
    return {"message": f"Role '{role_code}' reset to defaults",
            "permissions": DEFAULT_ROLES[role_code]["permissions"], "hidden_modules": []}

@router.post("/roles")
async def create_role(role_data: RoleCreate, current_user: dict = Depends(require_permission("roles.add"))):
    """Create a custom role"""
    # Only super_admin can create global roles
    if role_data.entity_id is None and current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only super admin can create global roles")
    
    # Check if code already exists
    existing = await db.roles.find_one({"code": role_data.code}, {"_id": 0})
    if existing or role_data.code in DEFAULT_ROLES:
        raise HTTPException(status_code=400, detail="Role code already exists")
    
    # Validate permissions
    invalid_perms = [p for p in role_data.permissions if p not in ALL_PERMISSIONS]
    if invalid_perms:
        raise HTTPException(status_code=400, detail=f"Invalid permissions: {invalid_perms}")
    
    role = Role(
        name=role_data.name,
        code=role_data.code,
        description=role_data.description,
        entity_id=role_data.entity_id,
        permissions=role_data.permissions,
        hidden_modules=role_data.hidden_modules,
        is_system_role=False,
        created_by=current_user.get("user_id")
    )
    
    role_dict = role.model_dump()
    role_dict["created_at"] = role_dict["created_at"].isoformat()
    await db.roles.insert_one(role_dict)
    
    await log_audit(current_user, "create", "role", role.role_id, f"Created role: {role_data.name}")
    return role

@router.put("/roles/{role_id}")
async def update_role(role_id: str, role_data: RoleUpdate, current_user: dict = Depends(require_permission("roles.edit"))):
    """Update a custom role"""
    role = await db.roles.find_one({"role_id": role_id}, {"_id": 0})
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    
    if role.get("is_system_role"):
        raise HTTPException(status_code=403, detail="Cannot modify system roles")
    
    update_data = {}
    if role_data.name:
        update_data["name"] = role_data.name
    if role_data.description is not None:
        update_data["description"] = role_data.description
    if role_data.permissions is not None:
        invalid_perms = [p for p in role_data.permissions if p not in ALL_PERMISSIONS]
        if invalid_perms:
            raise HTTPException(status_code=400, detail=f"Invalid permissions: {invalid_perms}")
        update_data["permissions"] = role_data.permissions
    if role_data.hidden_modules is not None:
        invalid = [m for m in role_data.hidden_modules if m not in HIDEABLE_MODULE_KEYS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Unknown modules: {invalid}")
        update_data["hidden_modules"] = role_data.hidden_modules
    if role_data.is_active is not None:
        update_data["is_active"] = role_data.is_active
    
    if update_data:
        await db.roles.update_one({"role_id": role_id}, {"$set": update_data})
    
    return await db.roles.find_one({"role_id": role_id}, {"_id": 0})

@router.delete("/roles/{role_id}")
async def delete_role(role_id: str, current_user: dict = Depends(require_permission("roles.delete"))):
    """Delete a custom role"""
    role = await db.roles.find_one({"role_id": role_id}, {"_id": 0})
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    
    if role.get("is_system_role"):
        raise HTTPException(status_code=403, detail="Cannot delete system roles")
    
    # Check if any users have this role
    users_with_role = await db.users.count_documents({"role_id": role_id})
    if users_with_role > 0:
        raise HTTPException(status_code=400, detail=f"{users_with_role} users have this role. Reassign them first.")
    
    await db.roles.delete_one({"role_id": role_id})
    await log_audit(current_user, "delete", "role", role_id, f"Deleted role: {role.get('name')}")
    return {"message": "Role deleted"}

@router.get("/permissions")
async def get_all_permissions(current_user: dict = Depends(get_current_user)):
    """Get all available permissions"""
    permissions = []
    categories = {
        "users": "User Management",
        "roles": "Role Management",
        "entities": "Entity Management",
        "employees": "Employee Management",
        "attendance": "Attendance Management",
        "leaves": "Leave Management",
        "payroll": "Payroll Management",
        "reports": "Reports & Analytics",
        "settings": "Settings",
        "recruitment": "Recruitment / ATS",
        "performance": "Performance Reviews",
        "documents": "Documents",
        "notices": "Notices / Announcements",
        "lnd": "Learning & Development",
        "audit": "Audit Trail",
        "data_integrity": "Data Integrity",
        "salary_revision": "Salary Revisions",
        "branches": "Branches / Multi-City",
        "leave_policy": "Leave Policies",
        "ai_report": "AI Reports",
    }
    
    for perm in ALL_PERMISSIONS:
        category_code = perm.split(".")[0]
        permissions.append({
            "code": perm,
            "name": perm.replace(".", " ").replace("_", " ").title(),
            "category": categories.get(category_code, "Other"),
            "category_code": category_code
        })
    
    return permissions


# ==================== USER MANAGEMENT ENDPOINTS ====================

@router.get("/users")
async def get_users(
    entity_id: Optional[str] = None,
    role: Optional[str] = None,
    approval_status: Optional[str] = None,
    current_user: dict = Depends(require_permission("users.view"))
):
    """Get all users"""
    query = {}
    
    # Non-super-admins can only see users in their entity
    if current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    elif entity_id:
        query["entity_id"] = entity_id
    
    if role:
        query["role"] = role
    if approval_status:
        query["approval_status"] = approval_status
    
    users = await db.users.find(query, {"_id": 0, "password_hash": 0}).to_list(1000)
    
    # Add permissions to each user
    for user in users:
        user["permissions"] = await get_user_permissions(user)
    
    return users

@router.get("/users/pending-approval")
async def get_pending_users(current_user: dict = Depends(require_permission("users.approve"))):
    """Get users pending approval"""
    query = {"approval_status": "pending"}
    
    if current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        query["entity_id"] = current_user["entity_id"]
    
    users = await db.users.find(query, {"_id": 0, "password_hash": 0}).to_list(100)
    return users

@router.post("/users/{user_id}/approve")
async def approve_user(user_id: str, approval: UserApproval, current_user: dict = Depends(require_permission("users.approve"))):
    """Approve or reject a user"""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.get("approval_status") != "pending":
        raise HTTPException(status_code=400, detail="User is not pending approval")
    
    # HR can only approve users in their entity
    if current_user.get("role") != "super_admin":
        if user.get("entity_id") != current_user.get("entity_id"):
            raise HTTPException(status_code=403, detail="Cannot approve users from other entities")
    
    update_data = {
        "approval_status": "approved" if approval.action == "approve" else "rejected",
        "is_approved": approval.action == "approve",
        "approved_by": current_user.get("user_id"),
        "approved_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.users.update_one({"user_id": user_id}, {"$set": update_data})
    
    await log_audit(current_user, f"user_{approval.action}", "user", user_id, f"User {approval.action}d: {user.get('email')}")
    return {"message": f"User {approval.action}d successfully"}

@router.put("/users/{user_id}")
async def update_user(user_id: str, user_data: UserUpdate, current_user: dict = Depends(require_permission("users.edit"))):
    """Update user details and permissions"""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Can't modify super_admin unless you're super_admin
    if user.get("role") == "super_admin" and current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Cannot modify super admin")

    # Super Admin demotion allowed only by a super_admin, and never for the LAST one
    if user.get("role") == "super_admin" and user_data.role and user_data.role != "super_admin":
        other_supers = await db.users.count_documents(
            {"role": "super_admin", "user_id": {"$ne": user_id}, "is_active": {"$ne": False}})
        if other_supers == 0:
            raise HTTPException(
                status_code=403,
                detail="Cannot change the last Super Admin's role — first assign Super Admin to another user, then change this one.")
    
    # Only super_admin can change roles to admin/hr
    if user_data.role and user_data.role in ["super_admin", "admin"] and current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Only super admin can assign admin roles")
    
    update_data = {}
    if user_data.name:
        update_data["name"] = user_data.name
    if user_data.role:
        update_data["role"] = user_data.role
    if user_data.role_id is not None:
        update_data["role_id"] = user_data.role_id
    if user_data.entity_id is not None:
        update_data["entity_id"] = user_data.entity_id
    if user_data.extra_entity_ids is not None:
        update_data["extra_entity_ids"] = [e for e in user_data.extra_entity_ids if e]
    if user_data.department is not None:
        update_data["department"] = user_data.department
    if user_data.reports_to is not None:
        update_data["reports_to"] = user_data.reports_to
    if user_data.is_active is not None:
        update_data["is_active"] = user_data.is_active
    if user_data.custom_permissions is not None:
        # Validate permissions
        invalid = [p for p in user_data.custom_permissions if p not in ALL_PERMISSIONS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid permissions: {invalid}")
        update_data["custom_permissions"] = user_data.custom_permissions
    if user_data.revoked_permissions is not None:
        invalid = [p for p in user_data.revoked_permissions if p not in ALL_PERMISSIONS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid permissions: {invalid}")
        update_data["revoked_permissions"] = user_data.revoked_permissions
    
    if update_data:
        await db.users.update_one({"user_id": user_id}, {"$set": update_data})
    
    updated_user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    updated_user["permissions"] = await get_user_permissions(updated_user)
    await log_audit(current_user, "update", "user", user_id, f"Updated user: {user.get('email')}, fields: {list(update_data.keys())}")
    return updated_user

@router.delete("/users/{user_id}")
async def delete_user(user_id: str, current_user: dict = Depends(require_permission("users.delete"))):
    """Deactivate a user"""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.get("role") == "super_admin":
        raise HTTPException(status_code=403, detail="Cannot delete super admin")
    
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"is_active": False}}
    )
    await log_audit(current_user, "deactivate", "user", user_id, f"Deactivated user: {user.get('email')}")
    return {"message": "User deactivated"}


# ==================== ENTITY ENDPOINTS (Super Admin Only) ====================

@router.post("/entities")
async def create_entity(entity_data: EntityCreate, current_user: dict = Depends(get_current_user)):
    """Create a new entity. Super Admin: full access. Branch Admin: can only create
    entities under their own subtree (parent_entity_id must be self or a descendant)."""
    role = current_user.get("role")
    if role not in ("super_admin", "admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized")

    # Branch admin scope check: their entity_id must be in the ancestors chain of the new entity
    if role == "branch_admin":
        if not entity_data.parent_entity_id:
            raise HTTPException(status_code=403, detail="Branch admins must create entities under their own institute")
        own_id = current_user.get("entity_id")
        if not own_id:
            raise HTTPException(status_code=403, detail="No entity scope assigned")
        from helpers.entity_tree import get_descendant_entity_ids
        allowed = await get_descendant_entity_ids(own_id)
        if entity_data.parent_entity_id not in allowed:
            raise HTTPException(status_code=403, detail="Cannot create entity outside your institute's subtree")

    # Resolve ancestors + level from parent
    ancestors: list = []
    level = 0
    if entity_data.parent_entity_id:
        parent = await db.entities.find_one({"entity_id": entity_data.parent_entity_id}, {"_id": 0})
        if not parent:
            raise HTTPException(status_code=400, detail="parent_entity_id does not exist")
        ancestors = (parent.get("ancestors") or []) + [parent["entity_id"]]
        level = int(parent.get("level", 0)) + 1

    entity = Entity(
        **entity_data.model_dump(),
        created_by=current_user.get("user_id"),
    )
    entity_dict = entity.model_dump()
    entity_dict["created_at"] = entity_dict["created_at"].isoformat()
    entity_dict["ancestors"] = ancestors
    entity_dict["level"] = level
    await db.entities.insert_one(entity_dict)
    await log_audit(current_user, "create", "entity", entity.entity_id, f"Created entity: {entity_data.name}")
    entity_dict.pop("_id", None)
    # Inherit settings (leave policies, approval hierarchies, geofence) from nearest configured ancestor
    try:
        from helpers.settings_inheritance import inherit_settings_for_entity
        entity_dict["_inheritance"] = await inherit_settings_for_entity(entity_dict, created_by=current_user.get("user_id"))
    except Exception:
        pass
    return entity_dict

@router.get("/entities")
async def get_entities(current_user: dict = Depends(get_current_user)):
    """Get entities visible to the caller: their institute + any additionally assigned
    institutes (`extra_entity_ids`) + all descendants. Super admins see everything."""
    if current_user.get("role") != "super_admin" and (current_user.get("primary_entity_id") or current_user.get("entity_id")):
        from helpers.entity_tree import get_user_entity_scope
        scoped_user = {**current_user, "entity_id": current_user.get("primary_entity_id") or current_user.get("entity_id")}
        scope = await get_user_entity_scope(scoped_user)
        entities = await db.entities.find({"entity_id": {"$in": scope}}, {"_id": 0}).to_list(2000)
    else:
        entities = await db.entities.find({}, {"_id": 0}).to_list(2000)
    return entities

@router.put("/entities/{entity_id}")
async def update_entity(entity_id: str, entity_data: dict, current_user: dict = Depends(require_permission("entities.edit"))):
    """Update entity details. If parent_entity_id changes, also recompute ancestors + level
    for THIS entity AND all of its descendants (so the tree stays consistent)."""
    entity_data.pop("_id", None)
    existing = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Entity not found")

    new_parent_provided = "parent_entity_id" in entity_data
    if new_parent_provided:
        new_parent_id = entity_data.get("parent_entity_id") or None
        if new_parent_id == entity_id:
            raise HTTPException(status_code=400, detail="An entity cannot be its own parent")
        if new_parent_id:
            parent = await db.entities.find_one({"entity_id": new_parent_id}, {"_id": 0})
            if not parent:
                raise HTTPException(status_code=400, detail="parent_entity_id does not exist")
            # Cycle check: new parent must not be a descendant of this entity
            if entity_id in (parent.get("ancestors") or []):
                raise HTTPException(status_code=400, detail="Cannot move entity under one of its own descendants")
            new_ancestors = (parent.get("ancestors") or []) + [parent["entity_id"]]
            new_level = int(parent.get("level", 0)) + 1
        else:
            new_ancestors = []
            new_level = 0
        entity_data["ancestors"] = new_ancestors
        entity_data["level"] = new_level

    await db.entities.update_one({"entity_id": entity_id}, {"$set": entity_data})

    # If parent changed, cascade ancestors/level to all descendants
    if new_parent_provided:
        new_ancestors_chain = entity_data["ancestors"] + [entity_id]
        # Find every descendant
        descendants = await db.entities.find({"ancestors": entity_id}, {"_id": 0}).to_list(2000)
        for d in descendants:
            d_anc = d.get("ancestors") or []
            # Replace the prefix [...old chain up to entity_id] with new chain
            try:
                idx = d_anc.index(entity_id)
                tail = d_anc[idx + 1:]
                replaced = new_ancestors_chain + tail
            except ValueError:
                replaced = new_ancestors_chain + d_anc
            new_d_level = len(replaced)
            await db.entities.update_one({"entity_id": d["entity_id"]},
                                         {"$set": {"ancestors": replaced, "level": new_d_level}})

    await log_audit(current_user, "update", "entity", entity_id, f"Updated entity fields: {list(entity_data.keys())}")
    return await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})

@router.delete("/entities/{entity_id}")
async def delete_entity(
    entity_id: str,
    force: bool = False,
    current_user: dict = Depends(require_permission("entities.delete")),
):
    """Delete an entity (Super Admin only).

    Default behaviour blocks deletion if the entity has any users assigned or any
    descendant entities. Pass `force=true` to cascade-delete: the entity, every
    descendant entity (children, grandchildren, …), every user assigned to any of
    them, and every employee record attached. Use with care — irreversible.
    """
    target = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})
    if not target:
        raise HTTPException(status_code=404, detail="Entity not found")

    # Collect this entity + all descendants (BFS over parent_entity_id)
    to_delete_ids = {entity_id}
    frontier = [entity_id]
    while frontier:
        children = await db.entities.find(
            {"parent_entity_id": {"$in": frontier}}, {"_id": 0, "entity_id": 1}
        ).to_list(2000)
        new_ids = [c["entity_id"] for c in children if c["entity_id"] not in to_delete_ids]
        if not new_ids:
            break
        to_delete_ids.update(new_ids)
        frontier = new_ids

    user_count = await db.users.count_documents({"entity_id": {"$in": list(to_delete_ids)}})
    employee_count = await db.employees.count_documents({"entity_id": {"$in": list(to_delete_ids)}})
    child_count = len(to_delete_ids) - 1

    if not force:
        if child_count > 0 or user_count > 0 or employee_count > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot delete: {child_count} child entit{'y' if child_count == 1 else 'ies'}, "
                    f"{user_count} user{'s' if user_count != 1 else ''}, "
                    f"{employee_count} employee{'s' if employee_count != 1 else ''} attached. "
                    "Pass force=true to cascade-delete everything underneath."
                ),
            )
        # Safe path — no children, no users, no employees
        await db.entities.delete_one({"entity_id": entity_id})
        await log_audit(current_user, "delete", "entity", entity_id, f"Deleted entity {entity_id}")
        return {"message": "Entity deleted successfully", "force": False}

    # Force cascade — delete users, employees, then entities
    ids_list = list(to_delete_ids)
    deleted_users = (await db.users.delete_many({"entity_id": {"$in": ids_list}})).deleted_count
    deleted_employees = (await db.employees.delete_many({"entity_id": {"$in": ids_list}})).deleted_count
    deleted_entities = (await db.entities.delete_many({"entity_id": {"$in": ids_list}})).deleted_count
    await log_audit(
        current_user, "force-delete", "entity", entity_id,
        f"Force-deleted {deleted_entities} entit(y/ies), {deleted_users} users, {deleted_employees} employees",
    )
    return {
        "message": "Entity force-deleted with cascade",
        "force": True,
        "deleted_entities": deleted_entities,
        "deleted_users": deleted_users,
        "deleted_employees": deleted_employees,
    }

@router.post("/entities/{entity_id}/assign-hr")
async def assign_hr_to_entity(entity_id: str, hr_user_id: str, current_user: dict = Depends(require_permission("entities.edit"))):
    """Assign HR to an entity - Super Admin only"""
    # Verify user exists and is HR
    hr_user = await db.users.find_one({"user_id": hr_user_id}, {"_id": 0})
    if not hr_user:
        raise HTTPException(status_code=404, detail="HR user not found")
    
    # Update user role to HR and assign to entity
    await db.users.update_one(
        {"user_id": hr_user_id},
        {"$set": {"role": "hr", "entity_id": entity_id, "is_approved": True, "approval_status": "approved"}}
    )
    
    # Update entity with HR
    await db.entities.update_one(
        {"entity_id": entity_id},
        {"$set": {"hr_user_id": hr_user_id}}
    )
    
    return {"message": f"HR assigned to entity successfully"}

# ==================== DEPARTMENT ENDPOINTS ====================

@router.post("/departments")
async def create_department(dept_data: DepartmentCreate, current_user: dict = Depends(require_permission("employees.add"))):
    dept = Department(**dept_data.model_dump())
    dept_dict = dept.model_dump()
    dept_dict["created_at"] = dept_dict["created_at"].isoformat()
    await db.departments.insert_one(dept_dict)
    return dept

async def _revert_acting_hod(d: dict):
    """Restore original HOD and demote the acting user's role (unless they head another dept)."""
    await db.departments.update_one(
        {"department_id": d["department_id"]},
        {"$set": {"hod_id": d.get("original_hod_id")},
         "$unset": {"acting_hod_id": "", "acting_hod_name": "", "acting_from": "", "acting_to": "",
                    "original_hod_id": "", "acting_user_id": "", "acting_original_role": ""}}
    )
    acting_user_id = d.get("acting_user_id")
    prior_role = d.get("acting_original_role")
    if acting_user_id and prior_role and prior_role != "hod":
        still_hod = await db.departments.find_one(
            {"hod_id": acting_user_id, "department_id": {"$ne": d["department_id"]}}, {"_id": 1}
        )
        if not still_hod:
            await db.users.update_one({"user_id": acting_user_id}, {"$set": {"role": prior_role}})


@router.get("/departments")
async def get_departments(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {}
    if entity_id:
        query["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        query["entity_id"] = current_user["entity_id"]
    departments = await db.departments.find(query, {"_id": 0}).to_list(100)
    # Lazily apply / revert time-bound acting-HOD periods
    today = datetime.now(timezone.utc).date().isoformat()
    for d in departments:
        if not d.get("acting_hod_id"):
            continue
        if d.get("acting_to") and d["acting_to"] < today:
            # Period over — restore the original HOD
            await _revert_acting_hod(d)
            d["hod_id"] = d.get("original_hod_id")
            for k in ("acting_hod_id", "acting_hod_name", "acting_from", "acting_to", "original_hod_id",
                      "acting_user_id", "acting_original_role"):
                d.pop(k, None)
        elif (not d.get("acting_from") or d["acting_from"] <= today) and d.get("hod_id") != d["acting_hod_id"]:
            # Period started — put the acting HOD in charge
            await db.departments.update_one(
                {"department_id": d["department_id"]}, {"$set": {"hod_id": d["acting_hod_id"]}}
            )
            d["hod_id"] = d["acting_hod_id"]
    return departments


@router.put("/departments/{department_id}/acting-hod")
async def set_acting_hod(department_id: str, body: dict, current_user: dict = Depends(require_permission("employees.edit"))):
    """Assign a temporary (acting) HOD for a specific period.
    Body: {"hod_employee_id": "...", "from_date": "YYYY-MM-DD", "to_date": "YYYY-MM-DD"}.
    The original HOD is restored automatically after to_date."""
    dept = await db.departments.find_one({"department_id": department_id}, {"_id": 0})
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    hod_emp_id = body.get("hod_employee_id")
    from_date = (body.get("from_date") or "").strip()
    to_date = (body.get("to_date") or "").strip()
    if not hod_emp_id or not to_date:
        raise HTTPException(status_code=400, detail="hod_employee_id and to_date are required")
    hod_emp = await db.employees.find_one({"employee_id": hod_emp_id}, {"_id": 0})
    if not hod_emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    acting_id = hod_emp.get("user_id") or hod_emp_id
    acting_name = f"{hod_emp.get('first_name', '')} {hod_emp.get('last_name', '')}".strip()
    today = datetime.now(timezone.utc).date().isoformat()
    prior_role = None
    if hod_emp.get("user_id"):
        u = await db.users.find_one({"user_id": hod_emp["user_id"]}, {"_id": 0, "role": 1})
        prior_role = (u or {}).get("role")
    update = {
        "acting_hod_id": acting_id,
        "acting_hod_name": acting_name,
        "acting_from": from_date or today,
        "acting_to": to_date,
        "original_hod_id": dept.get("original_hod_id") or dept.get("hod_id"),
        "acting_user_id": hod_emp.get("user_id"),
        "acting_original_role": dept.get("acting_original_role") or prior_role,
    }
    if (from_date or today) <= today:
        update["hod_id"] = acting_id
    await db.departments.update_one({"department_id": department_id}, {"$set": update})
    if hod_emp.get("user_id"):
        await db.users.update_one({"user_id": hod_emp["user_id"]}, {"$set": {"role": "hod"}})
    await log_audit(current_user, "update", "department", department_id,
                    f"Acting HOD {acting_name} for '{dept.get('name')}' from {update['acting_from']} to {to_date}")
    return {"message": f"{acting_name} set as acting HOD of {dept.get('name')} until {to_date}", **update}


@router.delete("/departments/{department_id}/acting-hod")
async def clear_acting_hod(department_id: str, current_user: dict = Depends(require_permission("employees.edit"))):
    """End an acting-HOD period immediately and restore the original HOD."""
    dept = await db.departments.find_one({"department_id": department_id}, {"_id": 0})
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    if not dept.get("acting_hod_id"):
        raise HTTPException(status_code=400, detail="No acting HOD is set for this department")
    await _revert_acting_hod(dept)
    await log_audit(current_user, "update", "department", department_id,
                    f"Acting HOD cleared for '{dept.get('name')}', original HOD restored")
    return {"message": "Acting HOD removed — original HOD restored"}

@router.put("/departments/{department_id}")
async def update_department(department_id: str, request: Request, current_user: dict = Depends(require_permission("employees.edit"))):
    """Update a department's name / code / entity. If the name changes, every
    Employee currently using the old name is renamed to the new one so payroll,
    leave-policy and reporting joins keep working."""
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    dept = await db.departments.find_one({"department_id": department_id}, {"_id": 0})
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")

    old_name = dept.get("name")
    update = {}
    new_name = (body.get("name") or "").strip()
    new_code = (body.get("code") or "").strip()
    new_entity = body.get("entity_id")
    if new_name and new_name != old_name:
        # Refuse duplicate name within the same entity
        scope_q = {"name": {"$regex": f"^{_re.escape(new_name)}$", "$options": "i"}, "department_id": {"$ne": department_id}}
        if dept.get("entity_id"):
            scope_q["entity_id"] = dept.get("entity_id")
        dup = await db.departments.find_one(scope_q, {"_id": 0})
        if dup:
            raise HTTPException(status_code=409, detail=f"Another department named '{new_name}' already exists in this institute.")
        update["name"] = new_name
    if new_code and new_code != dept.get("code"):
        update["code"] = new_code.upper()
    if new_entity is not None and new_entity != dept.get("entity_id"):
        update["entity_id"] = new_entity or None

    if not update:
        return {"updated": False, "message": "Nothing to update"}

    await db.departments.update_one({"department_id": department_id}, {"$set": update})

    # Cascade rename so Employees still match
    employees_renamed = 0
    if "name" in update:
        r = await db.employees.update_many({"department": old_name}, {"$set": {"department": update["name"]}})
        employees_renamed = r.modified_count
        # Also update Users' cached department field
        await db.users.update_many({"department": old_name}, {"$set": {"department": update["name"]}})

    await log_audit(
        current_user, "update_department", "department", department_id,
        f"Updated {old_name}: {update}. {employees_renamed} employee(s) renamed."
    )

    new_doc = await db.departments.find_one({"department_id": department_id}, {"_id": 0})
    return {"updated": True, "department": new_doc, "employees_renamed": employees_renamed}


@router.put("/departments/{department_id}/assign-hod")
async def assign_hod(department_id: str, hod_user_id: str, current_user: dict = Depends(require_permission("roles.assign"))):
    """Assign HOD to a department"""
    await db.departments.update_one(
        {"department_id": department_id},
        {"$set": {"hod_id": hod_user_id}}
    )
    
    # Update user role to HOD
    await db.users.update_one(
        {"user_id": hod_user_id},
        {"$set": {"role": "hod"}}
    )
    
    return {"message": "HOD assigned successfully"}


@router.delete("/departments/{department_id}")
async def delete_department(department_id: str, force: bool = False, current_user: dict = Depends(require_permission("employees.delete"))):
    """Delete a department. By default refuses if any employee is assigned to it.
    Pass ?force=true to bypass the safety check (mostly for super admin cleanup)."""
    dept = await db.departments.find_one({"department_id": department_id}, {"_id": 0})
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    in_use = await db.employees.count_documents({"department": dept.get("name"), "is_active": True})
    if in_use > 0 and not force:
        raise HTTPException(status_code=409, detail=f"{in_use} active employee(s) are assigned to '{dept.get('name')}'. Reassign them first, or pass force=true.")
    await db.departments.delete_one({"department_id": department_id})
    await log_audit(current_user, "delete_department", "department", department_id, f"Deleted department: {dept.get('name')}")
    return {"deleted": True, "department_id": department_id, "name": dept.get("name"), "had_employees": in_use}


@router.post("/departments/cleanup-unused")
async def cleanup_unused_departments(entity_id: Optional[str] = None, current_user: dict = Depends(require_permission("employees.delete"))):
    """Bulk-delete every department record that has ZERO active employees.
    If entity_id is provided, scope the cleanup to that institute."""
    q = {}
    if entity_id:
        q["entity_id"] = entity_id
    elif current_user.get("entity_id") and current_user.get("role") != "super_admin":
        q["entity_id"] = current_user["entity_id"]
    depts = await db.departments.find(q, {"_id": 0}).to_list(500)
    deleted, kept = 0, 0
    for d in depts:
        cnt = await db.employees.count_documents({"department": d.get("name"), "is_active": True})
        if cnt == 0:
            await db.departments.delete_one({"department_id": d["department_id"]})
            deleted += 1
        else:
            kept += 1
    await log_audit(current_user, "cleanup_departments", "department", "BULK",
                    f"Deleted {deleted} unused departments, kept {kept}")
    return {"deleted": deleted, "kept": kept}


@router.post("/departments/bulk-assign")
async def bulk_assign_departments(request: Request, current_user: dict = Depends(get_current_user)):
    """One-shot department + HOD mapping.

    Body:
      {
        "entity_id": "entity_xxx",            # optional; defaults to caller's scope
        "new_departments": [                  # optional — create new depts on the fly
          {"name": "Diploma-Mech", "code": "DME"}
        ],
        "employee_assignments": [             # employee_id -> department (name)
          {"employee_id": "EMP123", "department": "CSE"}
        ],
        "hod_assignments": [                  # department -> HOD (employee_id)
          {"department": "CSE", "hod_employee_id": "EMP999"}
        ]
      }

    Returns per-item results so the UI can highlight failures.

    Access: super_admin / admin / hr / institute_admin / branch_admin only.
    """
    role = (current_user.get("role") or "").lower()
    if role not in ("super_admin", "admin", "hr", "institute_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Only HR / Admin can bulk-assign departments")

    body = await request.json()
    entity_id = body.get("entity_id") or current_user.get("entity_id")
    if not entity_id and role != "super_admin":
        raise HTTPException(status_code=400, detail="entity_id required")

    results = {
        "new_departments": [],
        "employee_assignments": [],
        "hod_assignments": [],
        "created": 0,
        "assigned": 0,
        "hods_set": 0,
        "errors": [],
    }

    # 1) Create new departments (idempotent — skip if name already exists in entity)
    for nd in body.get("new_departments", []) or []:
        try:
            name = (nd.get("name") or "").strip()
            code = (nd.get("code") or "").strip().upper() or name[:6].upper().replace(" ", "")
            target_entity = nd.get("entity_id") or entity_id
            if not name:
                continue
            existing = await db.departments.find_one({
                "name": {"$regex": f"^{name}$", "$options": "i"},
                "entity_id": target_entity,
            })
            if existing:
                results["new_departments"].append({"name": name, "created": False, "reason": "already exists"})
                continue
            dept = {
                "department_id": f"dept_{uuid.uuid4().hex[:8]}",
                "name": name,
                "code": code,
                "entity_id": target_entity,
                "hod_id": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "created_by": current_user.get("user_id"),
            }
            await db.departments.insert_one(dept)
            results["new_departments"].append({"name": name, "code": code, "created": True,
                                                "department_id": dept["department_id"]})
            results["created"] += 1
        except Exception as e:
            results["errors"].append({"stage": "create_department", "name": nd.get("name"), "error": str(e)})

    # 2) Assign employees to departments
    for ea in body.get("employee_assignments", []) or []:
        try:
            emp_id = ea.get("employee_id")
            new_dept = (ea.get("department") or "").strip()
            if not emp_id or not new_dept:
                continue
            emp = await db.employees.find_one({"employee_id": emp_id}, {"_id": 0})
            if not emp:
                results["errors"].append({"stage": "assign_employee", "employee_id": emp_id, "error": "employee not found"})
                continue

            # Scope check for non-super-admin
            if role != "super_admin":
                allowed = await get_descendant_entity_ids(entity_id)
                if emp.get("entity_id") not in allowed:
                    results["errors"].append({"stage": "assign_employee", "employee_id": emp_id, "error": "employee outside your scope"})
                    continue

            if emp.get("department") == new_dept:
                results["employee_assignments"].append({"employee_id": emp_id, "department": new_dept, "changed": False})
                continue

            await db.employees.update_one({"employee_id": emp_id},
                                          {"$set": {"department": new_dept}})
            # Mirror to user (if linked) so /leaves HOD filter works
            if emp.get("user_id"):
                await db.users.update_one({"user_id": emp["user_id"]},
                                          {"$set": {"department": new_dept}})
            results["employee_assignments"].append({
                "employee_id": emp_id,
                "employee_name": f"{emp.get('first_name','')} {emp.get('last_name','')}".strip(),
                "department": new_dept,
                "previous_department": emp.get("department") or "",
                "changed": True,
            })
            results["assigned"] += 1
        except Exception as e:
            results["errors"].append({"stage": "assign_employee", "employee_id": ea.get("employee_id"), "error": str(e)})

    # 3) Assign HODs
    for ha in body.get("hod_assignments", []) or []:
        try:
            dept_name = (ha.get("department") or "").strip()
            hod_emp_id = ha.get("hod_employee_id")
            if not dept_name or not hod_emp_id:
                continue

            dept = await db.departments.find_one({
                "name": {"$regex": f"^{dept_name}$", "$options": "i"},
                "entity_id": ha.get("entity_id") or entity_id,
            })
            if not dept:
                results["errors"].append({"stage": "assign_hod", "department": dept_name, "error": "department not found"})
                continue

            hod_emp = await db.employees.find_one({"employee_id": hod_emp_id}, {"_id": 0})
            if not hod_emp:
                results["errors"].append({"stage": "assign_hod", "department": dept_name, "error": "HOD employee not found"})
                continue

            hod_user_id = hod_emp.get("user_id")
            await db.departments.update_one({"department_id": dept["department_id"]},
                                             {"$set": {"hod_id": hod_user_id or hod_emp_id}})

            if hod_user_id:
                # Elevate the user to HOD role and align department
                await db.users.update_one({"user_id": hod_user_id},
                                          {"$set": {"role": "hod", "department": dept["name"]}})
            results["hod_assignments"].append({
                "department": dept_name,
                "hod_employee_id": hod_emp_id,
                "hod_user_id": hod_user_id,
                "hod_name": f"{hod_emp.get('first_name','')} {hod_emp.get('last_name','')}".strip(),
            })
            results["hods_set"] += 1
        except Exception as e:
            results["errors"].append({"stage": "assign_hod", "department": ha.get("department"), "error": str(e)})

    await log_audit(current_user, "bulk_assign_departments", "department", "BULK",
                    f"Bulk mapping: {results['created']} new depts, {results['assigned']} reassigned, "
                    f"{results['hods_set']} HODs set, {len(results['errors'])} errors")
    return results



# ==================== FINANCE MANAGER ACCOUNT SETUP ====================

@router.post("/setup-finance-manager")
async def setup_finance_manager(current_user: dict = Depends(get_current_user)):
    """Create finance manager accounts for each entity - Super Admin only"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    
    entities = await db.entities.find({}, {"_id": 0}).to_list(100)
    created = []
    
    for entity in entities:
        code = entity.get("code", "").lower()
        email = f"finance.{code}@sgi.edu"
        existing = await db.users.find_one({"email": email})
        if existing:
            created.append({"email": email, "action": "already_exists"})
            continue
        
        user = {
            "user_id": f"user_finance_{code}",
            "email": email,
            "name": f"Finance Manager ({entity.get('code', '')})",
            "role": "finance",
            "entity_id": entity["entity_id"],
            "department": "Finance",
            "password_hash": hash_password("finance123"),
            "is_active": True, "is_approved": True, "approval_status": "approved",
            "custom_permissions": [], "revoked_permissions": [],
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        await db.users.insert_one(user)
        
        emp = Employee(
            entity_id=entity["entity_id"], first_name="Finance", last_name=f"Manager ({entity.get('code','')})",
            email=email, category="Non-Teaching", department="Finance",
            designation="Finance Manager", date_of_joining=datetime.now().strftime("%Y-%m-%d"),
            appointment_type="Permanent", basic_salary=65000
        )
        emp_dict = emp.model_dump()
        emp_dict["created_at"] = emp_dict["created_at"].isoformat()
        emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
        emp_dict["user_id"] = user["user_id"]
        await db.employees.insert_one(emp_dict)
        created.append({"email": email, "password": "finance123", "entity": entity.get("code",""), "action": "created"})
    
    return {"message": "Finance managers setup complete", "accounts": created}



# ==================== SEED DATA ====================

@router.post("/seed-data")
async def seed_initial_data():
    """Seed initial data for demo with complete hierarchy"""
    existing_entities = await db.entities.count_documents({})
    if existing_entities > 0:
        return {"message": "Data already seeded"}
    
    # Use SGI Engineering College as main demo entity
    main_entity_id = f"entity_{uuid.uuid4().hex[:8]}"
    
    # Create super admin
    super_admin = {
        "user_id": f"user_admin",
        "email": "admin@sgi.edu",
        "name": "System Administrator",
        "role": "super_admin",
        "password_hash": hash_password("admin123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(super_admin)
    
    # Create entities
    entities_data = [
        {"name": "SGI International School", "type": "International School", "code": "SGIS", "compliance_body": "CBSE/IB"},
        {"name": "SGI JEE/NEET Academy", "type": "JEE/NEET Coaching Academy", "code": "SGIJEE", "compliance_body": "Internal"},
        {"name": "Sanjay Ghodawat University", "type": "University (UGC)", "code": "SGU", "compliance_body": "UGC"},
        {"name": "SGI Engineering College", "type": "Engineering/Polytechnic (AICTE)", "code": "SGIEC", "compliance_body": "AICTE/MSBTE"},
    ]
    
    entities = []
    for i, ed in enumerate(entities_data):
        entity_id = main_entity_id if ed["code"] == "SGIEC" else f"entity_{uuid.uuid4().hex[:8]}"
        entity = Entity(
            entity_id=entity_id,
            name=ed["name"],
            type=ed["type"],
            code=ed["code"],
            compliance_body=ed["compliance_body"],
            created_by=super_admin["user_id"]
        )
        entity_dict = entity.model_dump()
        entity_dict["created_at"] = entity_dict["created_at"].isoformat()
        await db.entities.insert_one(entity_dict)
        entities.append(entity)
    
    # Get main entity (SGI Engineering College) for demo users
    main_entity = next(e for e in entities if e.code == "SGIEC")
    
    # Create departments for main entity
    departments_data = [
        ("Computer Science", "CS"), ("Electronics", "ECE"), ("Mechanical", "ME"),
        ("Civil", "CE"), ("Mathematics", "MATH"), ("Physics", "PHY")
    ]
    
    dept_ids = {}
    for dept_name, dept_code in departments_data:
        dept = Department(entity_id=main_entity.entity_id, name=dept_name, code=dept_code)
        dept_dict = dept.model_dump()
        dept_dict["created_at"] = dept_dict["created_at"].isoformat()
        await db.departments.insert_one(dept_dict)
        dept_ids[dept_code] = dept.department_id
    
    # Also create departments for other entities
    for entity in entities:
        if entity.entity_id != main_entity.entity_id:
            for dept_name, dept_code in departments_data:
                dept = Department(entity_id=entity.entity_id, name=dept_name, code=dept_code)
                dept_dict = dept.model_dump()
                dept_dict["created_at"] = dept_dict["created_at"].isoformat()
                await db.departments.insert_one(dept_dict)
    
    # ========== CREATE DEMO USERS FOR MAIN ENTITY ==========
    
    # 1. HR Manager
    hr_user = {
        "user_id": "user_hr",
        "email": "hr@sgi.edu",
        "name": "Meera Kulkarni (HR Manager)",
        "role": "hr",
        "entity_id": main_entity.entity_id,
        "department": "Administration",
        "password_hash": hash_password("hr123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(hr_user)
    await db.entities.update_one({"entity_id": main_entity.entity_id}, {"$set": {"hr_user_id": hr_user["user_id"]}})
    
    # 2. Principal/Dean
    principal_user = {
        "user_id": "user_principal",
        "email": "principal@sgi.edu",
        "name": "Dr. Sanjay Patil (Principal)",
        "role": "principal",
        "entity_id": main_entity.entity_id,
        "password_hash": hash_password("principal123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(principal_user)
    
    # 3. HOD - Computer Science Department
    hod_cs_user = {
        "user_id": "user_hod_cs",
        "email": "hod.cs@sgi.edu",
        "name": "Dr. Rajesh Sharma (HOD - CS)",
        "role": "hod",
        "entity_id": main_entity.entity_id,
        "department": "Computer Science",
        "password_hash": hash_password("hod123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(hod_cs_user)
    
    # Update CS department with HOD
    await db.departments.update_one(
        {"department_id": dept_ids["CS"]},
        {"$set": {"hod_id": hod_cs_user["user_id"]}}
    )
    
    # 4. HOD - Electronics Department
    hod_ece_user = {
        "user_id": "user_hod_ece",
        "email": "hod.ece@sgi.edu",
        "name": "Dr. Priya Patel (HOD - ECE)",
        "role": "hod",
        "entity_id": main_entity.entity_id,
        "department": "Electronics",
        "password_hash": hash_password("hod123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(hod_ece_user)
    await db.departments.update_one(
        {"department_id": dept_ids["ECE"]},
        {"$set": {"hod_id": hod_ece_user["user_id"]}}
    )
    
    # 5. Finance Manager
    finance_user = {
        "user_id": "user_finance",
        "email": "finance@sgi.edu",
        "name": "Anil Deshmukh (Finance Manager)",
        "role": "finance",
        "entity_id": main_entity.entity_id,
        "department": "Administration",
        "password_hash": hash_password("finance123"),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(finance_user)
    
    # 6-8. Regular Employees (with user accounts)
    employee_users = [
        {
            "user_id": "user_emp1",
            "email": "amit.kumar@sgi.edu",
            "name": "Amit Kumar (Assistant Professor - CS)",
            "role": "employee",
            "entity_id": main_entity.entity_id,
            "department": "Computer Science",
            "reports_to": hod_cs_user["user_id"],
            "password_hash": hash_password("emp123"),
        },
        {
            "user_id": "user_emp2",
            "email": "sunita.verma@sgi.edu",
            "name": "Sunita Verma (Lecturer - ECE)",
            "role": "employee",
            "entity_id": main_entity.entity_id,
            "department": "Electronics",
            "reports_to": hod_ece_user["user_id"],
            "password_hash": hash_password("emp123"),
        },
        {
            "user_id": "user_emp3",
            "email": "rahul.joshi@sgi.edu",
            "name": "Rahul Joshi (Lab Instructor - CS)",
            "role": "employee",
            "entity_id": main_entity.entity_id,
            "department": "Computer Science",
            "reports_to": hod_cs_user["user_id"],
            "password_hash": hash_password("emp123"),
        }
    ]
    
    for emp_user in employee_users:
        emp_user["is_active"] = True
        emp_user["is_approved"] = True
        emp_user["approval_status"] = "approved"
        emp_user["custom_permissions"] = []
        emp_user["revoked_permissions"] = []
        emp_user["created_at"] = datetime.now(timezone.utc).isoformat()
        await db.users.insert_one(emp_user)
    
    # Create HR users for other entities too
    for entity in entities:
        if entity.entity_id != main_entity.entity_id:
            other_hr = {
                "user_id": f"user_{uuid.uuid4().hex[:12]}",
                "email": f"hr.{entity.code.lower()}@sgi.edu",
                "name": f"HR Manager - {entity.name}",
                "role": "hr",
                "entity_id": entity.entity_id,
                "password_hash": hash_password("hr123"),
                "is_active": True,
                "is_approved": True,
                "approval_status": "approved",
                "custom_permissions": [],
                "revoked_permissions": [],
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.users.insert_one(other_hr)
            await db.entities.update_one({"entity_id": entity.entity_id}, {"$set": {"hr_user_id": other_hr["user_id"]}})
    
    # ========== CREATE EMPLOYEES WITH USER LINKS ==========
    
    sample_employees = [
        # CS Department employees
        {"first_name": "Rajesh", "last_name": "Sharma", "category": "Professor", "department": "Computer Science", 
         "designation": "HOD & Professor", "basic_salary": 150000, "user_id": hod_cs_user["user_id"]},
        {"first_name": "Amit", "last_name": "Kumar", "category": "Assistant Professor", "department": "Computer Science", 
         "designation": "Assistant Professor", "basic_salary": 80000, "user_id": "user_emp1"},
        {"first_name": "Rahul", "last_name": "Joshi", "category": "Lab Instructor", "department": "Computer Science", 
         "designation": "Lab Assistant", "basic_salary": 35000, "user_id": "user_emp3"},
        # ECE Department employees
        {"first_name": "Priya", "last_name": "Patel", "category": "Associate Professor", "department": "Electronics", 
         "designation": "HOD & Associate Professor", "basic_salary": 120000, "user_id": hod_ece_user["user_id"]},
        {"first_name": "Sunita", "last_name": "Verma", "category": "Lecturer", "department": "Electronics", 
         "designation": "Senior Lecturer", "basic_salary": 60000, "user_id": "user_emp2"},
        # Other departments
        {"first_name": "Vikram", "last_name": "Singh", "category": "Assistant Professor", "department": "Mechanical", 
         "designation": "Assistant Professor", "basic_salary": 75000},
        {"first_name": "Neha", "last_name": "Gupta", "category": "Lecturer", "department": "Civil", 
         "designation": "Lecturer", "basic_salary": 55000},
        {"first_name": "Meera", "last_name": "Kulkarni", "category": "Non-teaching Staff", "department": "Administration", 
         "designation": "HR Manager", "basic_salary": 70000, "user_id": hr_user["user_id"]},
        {"first_name": "Sanjay", "last_name": "Patil", "category": "Professor", "department": "Administration", 
         "designation": "Principal", "basic_salary": 200000, "user_id": principal_user["user_id"]},
        {"first_name": "Anil", "last_name": "Deshmukh", "category": "Non-teaching Staff", "department": "Administration", 
         "designation": "Finance Manager", "basic_salary": 65000, "user_id": finance_user["user_id"]},
    ]
    
    employee_ids = {}
    for emp_data in sample_employees:
        user_id = emp_data.pop("user_id", None)
        emp = Employee(
            entity_id=main_entity.entity_id,
            email=f"{emp_data['first_name'].lower()}.{emp_data['last_name'].lower()}@sgi.edu",
            date_of_joining="2023-01-15",
            appointment_type="Permanent",
            experience_years=8,
            highest_qualification="PhD" if emp_data["category"] in ["Professor", "Associate Professor"] else "M.Tech",
            user_id=user_id,
            **emp_data
        )
        emp_dict = emp.model_dump()
        emp_dict["created_at"] = emp_dict["created_at"].isoformat()
        emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
        await db.employees.insert_one(emp_dict)
        
        employee_ids[emp.email] = emp.employee_id
        
        # Create leave balances
        for leave_type in LEAVE_TYPES:
            balance = {"employee_id": emp.employee_id, "leave_type": leave_type, "total": 12, "used": 0, "balance": 12}
            await db.leave_balances.insert_one(balance)
        
        # Create attendance for last 30 days
        for day_offset in range(30):
            date = (datetime.now(timezone.utc) - timedelta(days=day_offset)).strftime("%Y-%m-%d")
            weekday = (datetime.now(timezone.utc) - timedelta(days=day_offset)).weekday()
            if weekday < 5:
                status = "present" if day_offset % 7 != 0 else "absent"
                att = Attendance(
                    employee_id=emp.employee_id,
                    entity_id=main_entity.entity_id,
                    date=date,
                    check_in="09:00:00" if status == "present" else None,
                    check_out="17:30:00" if status == "present" else None,
                    status=status,
                    work_hours=8.5 if status == "present" else 0,
                    late_mark=day_offset % 10 == 0
                )
                att_dict = att.model_dump()
                att_dict["created_at"] = att_dict["created_at"].isoformat()
                await db.attendance.insert_one(att_dict)
    
    # Create a sample pending leave request for demo
    sample_leave = LeaveRequest(
        employee_id=employee_ids["amit.kumar@sgi.edu"],
        entity_id=main_entity.entity_id,
        leave_type="Casual Leave",
        start_date=(datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d"),
        end_date=(datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d"),
        days=3,
        reason="Family function - need to attend a wedding",
        status="pending",
        current_approval_level="L1"
    )
    leave_dict = sample_leave.model_dump()
    leave_dict["created_at"] = leave_dict["created_at"].isoformat()
    leave_dict["updated_at"] = leave_dict["updated_at"].isoformat()
    await db.leave_requests.insert_one(leave_dict)
    
    return {
        "message": "Demo data seeded successfully with complete hierarchy",
        "demo_credentials": {
            "super_admin": {"email": "admin@sgi.edu", "password": "admin123", "role": "Super Administrator"},
            "hr": {"email": "hr@sgi.edu", "password": "hr123", "role": "HR Manager (L3 Approval)"},
            "principal": {"email": "principal@sgi.edu", "password": "principal123", "role": "Principal (L2 Approval)"},
            "hod_cs": {"email": "hod.cs@sgi.edu", "password": "hod123", "role": "HOD Computer Science (L1 Approval)"},
            "hod_ece": {"email": "hod.ece@sgi.edu", "password": "hod123", "role": "HOD Electronics (L1 Approval)"},
            "finance": {"email": "finance@sgi.edu", "password": "finance123", "role": "Finance Manager"},
            "employee1": {"email": "amit.kumar@sgi.edu", "password": "emp123", "role": "Employee (CS Dept)"},
            "employee2": {"email": "sunita.verma@sgi.edu", "password": "emp123", "role": "Employee (ECE Dept)"},
            "employee3": {"email": "rahul.joshi@sgi.edu", "password": "emp123", "role": "Employee (CS Dept)"}
        },
        "leave_approval_flow": "Employee → HOD (L1) → Principal (L2) → HR (L3)"
    }


# ==================== RESET DEMO USERS ====================

# ==================== SUPER ADMIN: PASSWORD RESET ====================

class AdminCreateUser(BaseModel):
    email: EmailStr
    password: str
    name: str
    role: str = "employee"
    entity_id: Optional[str] = None
    department: Optional[str] = None
    designation: Optional[str] = None
    category: Optional[str] = None
    appointment_type: Optional[str] = "Permanent"
    date_of_joining: Optional[str] = None
    create_employee_record: bool = True  # auto-create employee for faculty roles
    custom_permissions: Optional[List[str]] = None  # extra modules to grant on top of role defaults

@router.post("/admin/create-user")
async def admin_create_user(data: AdminCreateUser, current_user: dict = Depends(get_current_user)):
    """Super Admin or Branch (Institute) Admin creates a pre-approved user with any role.
    For branch_admin, the target entity_id MUST be inside their own subtree.
    Idempotent: if email already exists, updates password/role/entity rather than erroring.
    Now ALSO auto-creates an Employee record for faculty-class roles so the user
    appears in the Employees tab and gets access to leave/payroll/attendance flows."""
    user_role = current_user.get("role")
    if user_role not in ("super_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Super Admin or Institute (Branch) Admin only")

    # Scope check for branch_admin: target entity must be within their subtree
    if user_role == "branch_admin":
        if not current_user.get("entity_id"):
            raise HTTPException(status_code=403, detail="Branch admin has no entity assigned")
        if not data.entity_id:
            # Default to the branch admin's own entity if none specified
            data.entity_id = current_user["entity_id"]
        from helpers.entity_tree import get_descendant_entity_ids
        allowed = await get_descendant_entity_ids(current_user["entity_id"])
        if data.entity_id not in allowed:
            raise HTTPException(status_code=403, detail="You can only create users inside your own institute / branches")
        # Branch admins cannot create super_admin or other branch_admin accounts
        if data.role in ("super_admin",):
            raise HTTPException(status_code=403, detail="Cannot create Super Admin from Institute Admin")
    import re
    email = (data.email or "").strip().lower()
    existing = await db.users.find_one(
        {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}},
        {"_id": 0}
    )
    if existing:
        # Idempotent update — preserve user_id but refresh credentials & role
        update_doc = {
            "email": email,
            "name": data.name or existing.get("name"),
            "role": data.role,
            "entity_id": data.entity_id or "",
            "department": data.department or "",
            "password_hash": hash_password(data.password),
            "is_active": True,
            "is_approved": True,
            "approval_status": "approved",
            "must_change_password": False,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if data.custom_permissions is not None:
            update_doc["custom_permissions"] = data.custom_permissions
        await db.users.update_one({"user_id": existing["user_id"]}, {"$set": update_doc})
        await log_audit(current_user, "update_user", "user", existing["user_id"], f"Reset credentials for: {email} with role {data.role}")
        result = {"message": f"User {email} updated successfully", "user_id": existing["user_id"], "updated": True}
    else:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        new_user = {
            "user_id": user_id,
            "email": email,
            "name": data.name,
            "role": data.role,
            "entity_id": data.entity_id or "",
            "department": data.department or "",
            "password_hash": hash_password(data.password),
            "is_active": True,
            "is_approved": True,
            "approval_status": "approved",
            "custom_permissions": data.custom_permissions or [],
            "revoked_permissions": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.users.insert_one(new_user)
        await log_audit(current_user, "create_user", "user", user_id, f"Created user: {email} with role {data.role}")
        result = {"message": f"User {email} created successfully", "user_id": user_id}

    # Auto-create matching Employee record for faculty/staff roles (so they appear in Employees tab)
    FACULTY_ROLES = {"employee", "hod", "principal", "hr", "finance", "finance_head"}
    if data.create_employee_record and data.role in FACULTY_ROLES:
        existing_emp = await db.employees.find_one({"email": email}, {"_id": 0, "employee_id": 1})
        if not existing_emp:
            # Parse name into first/last
            parts = (data.name or "").strip().split()
            first_name = parts[0] if parts else "Staff"
            last_name = " ".join(parts[1:]) if len(parts) > 1 else "—"
            employee_id = f"EMP{uuid.uuid4().hex[:8].upper()}"
            user_id_for_link = result.get("user_id")
            employee_doc = {
                "employee_id": employee_id,
                "user_id": user_id_for_link,
                "entity_id": data.entity_id or "",
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "phone": "",
                "category": data.category or "Faculty",
                "department": data.department or "",
                "designation": data.designation or data.role.title(),
                "date_of_joining": data.date_of_joining or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "appointment_type": data.appointment_type or "Permanent",
                "salary_type": "breakdown",
                "consolidated_salary": 0,
                "basic_salary": 0,
                "gross_salary": 0,
                "is_active": True,
                "created_by": current_user.get("user_id"),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            await db.employees.insert_one(employee_doc)
            # Seed leave balances for all LEAVE_TYPES
            try:
                bals = [{"employee_id": employee_id, "leave_type": lt, "total": 0, "used": 0, "balance": 0} for lt in LEAVE_TYPES]
                if bals:
                    await db.leave_balances.insert_many(bals)
            except Exception:
                pass
            # Link the user to the employee
            await db.users.update_one({"email": email}, {"$set": {"employee_id": employee_id}})
            result["employee_id"] = employee_id
            result["employee_created"] = True
            await log_audit(current_user, "auto_create_employee", "employee", employee_id, f"Auto-created Employee from user-creation flow: {email}")
        else:
            # Already had an employee — make sure user-employee link exists
            result["employee_id"] = existing_emp["employee_id"]
            result["employee_created"] = False
            await db.users.update_one({"email": email}, {"$set": {"employee_id": existing_emp["employee_id"]}})

    return result


@router.post("/admin/bulk-create-employee-accounts")
async def bulk_create_employee_accounts(current_user: dict = Depends(get_current_user)):
    """Create login accounts for all employees who don't have one. Links user_id to employee record."""
    if current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="Super Admin/Admin only")

    employees = await db.employees.find({"is_active": True}, {"_id": 0}).to_list(5000)
    results = {"created": 0, "skipped": 0, "errors": [], "accounts": []}

    import re
    for emp in employees:
        raw_email = emp.get("email", "").strip()
        if not raw_email:
            results["errors"].append(f"{emp['employee_id']}: No email address")
            continue
        # Always store user email in canonical lowercase to prevent case-mismatch bugs
        email = raw_email.lower()
        # Also normalize the employee record if it stored mixed case
        if raw_email != email:
            await db.employees.update_one(
                {"employee_id": emp["employee_id"]},
                {"$set": {"email": email}}
            )

        # Case-insensitive existence check
        existing_user = await db.users.find_one(
            {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}},
            {"_id": 0}
        )
        if existing_user:
            # Normalize user email to lowercase too
            if existing_user.get("email") != email:
                await db.users.update_one({"user_id": existing_user["user_id"]}, {"$set": {"email": email}})
            # Link user_id to employee if not already linked
            if not emp.get("user_id"):
                await db.employees.update_one(
                    {"employee_id": emp["employee_id"]},
                    {"$set": {"user_id": existing_user["user_id"]}}
                )
            results["skipped"] += 1
            continue

        # Generate a default password: first 4 chars of name (lowercase) + last 4 of employee_id
        first_name = emp.get("first_name", "emp").strip()
        default_pwd = (first_name[:4].lower() + emp["employee_id"][-4:]).replace(" ", "")
        if len(default_pwd) < 4:
            default_pwd = "emp" + emp["employee_id"][-4:]

        user_id = f"user_{uuid.uuid4().hex[:12]}"
        new_user = {
            "user_id": user_id,
            "email": email,
            "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "role": "employee",
            "entity_id": emp.get("entity_id", ""),
            "department": emp.get("department", ""),
            "password_hash": hash_password(default_pwd),
            "is_active": True,
            "is_approved": True,
            "approval_status": "approved",
            "must_change_password": True,
            "custom_permissions": [],
            "revoked_permissions": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.users.insert_one(new_user)

        # Link user_id to employee record
        await db.employees.update_one(
            {"employee_id": emp["employee_id"]},
            {"$set": {"user_id": user_id}}
        )

        results["created"] += 1
        results["accounts"].append({
            "employee_id": emp["employee_id"],
            "name": new_user["name"],
            "email": email,
            "password": default_pwd,
            "entity_id": emp.get("entity_id", ""),
        })

    await log_audit(current_user, "bulk_create_accounts", "user", "bulk", f"Created {results['created']} employee accounts")
    return results


async def _get_all_employee_credentials(entity_id: str = None):
    """Reconstruct employee credentials from employee + user records."""
    emp_query = {"is_active": True}
    if entity_id:
        emp_query["entity_id"] = entity_id
    employees = await db.employees.find(emp_query, {"_id": 0}).to_list(5000)
    entities = await db.entities.find({}, {"_id": 0}).to_list(100)
    entity_map = {e["entity_id"]: e.get("name", "") for e in entities}

    creds = []
    for emp in employees:
        email = emp.get("email", "").strip()
        if not email:
            continue
        user = await db.users.find_one({"email": email}, {"_id": 0})
        if not user:
            continue
        first_name = emp.get("first_name", "emp").strip()
        default_pwd = (first_name[:4].lower() + emp["employee_id"][-4:]).replace(" ", "")
        if len(default_pwd) < 4:
            default_pwd = "emp" + emp["employee_id"][-4:]
        creds.append({
            "employee_id": emp["employee_id"],
            "name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
            "email": email,
            "password": default_pwd,
            "department": emp.get("department", ""),
            "designation": emp.get("designation", ""),
            "entity": entity_map.get(emp.get("entity_id", ""), emp.get("entity_id", "")),
        })
    return creds


@router.get("/admin/employee-credentials/pdf")
async def download_credentials_pdf(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Download all employee login credentials as a branded PDF."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Super Admin/Admin/HR only")

    creds = await _get_all_employee_credentials(entity_id)
    if not creds:
        raise HTTPException(status_code=404, detail="No employee accounts found")

    import io
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=1.5*cm, bottomMargin=1.5*cm, leftMargin=1.5*cm, rightMargin=1.5*cm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Title2', fontSize=18, leading=22, textColor=colors.HexColor("#DC2626"), fontName='Helvetica-Bold', spaceAfter=4))
    styles.add(ParagraphStyle(name='Sub', fontSize=10, textColor=colors.HexColor("#64748B"), spaceAfter=12))
    styles.add(ParagraphStyle(name='Footer', fontSize=8, textColor=colors.HexColor("#94A3B8"), alignment=TA_CENTER))

    elements = []
    elements.append(Paragraph("SGI HRMS — Employee Login Credentials", styles['Title2']))
    elements.append(Paragraph(f"Generated on {datetime.now().strftime('%d %B %Y, %I:%M %p')}  |  Total: {len(creds)} employees  |  CONFIDENTIAL", styles['Sub']))

    header = ["#", "Employee ID", "Name", "Email", "Password", "Department", "Institute"]
    data = [header]
    for i, c in enumerate(creds, 1):
        data.append([str(i), c["employee_id"], c["name"], c["email"], c["password"], c["department"], c["entity"]])

    col_widths = [25, 80, 120, 180, 80, 100, 140]
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#DC2626")),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('FONTSIZE', (0, 1), (-1, -1), 7),
        ('BACKGROUND', (0, 1), (-1, -1), colors.white),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('ALIGN', (0, 0), (0, -1), 'CENTER'),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 20))
    elements.append(Paragraph("This document is confidential. Please distribute credentials securely to respective employees.", styles['Footer']))
    elements.append(Paragraph("Employees should change their default password upon first login via Settings.", styles['Footer']))

    doc.build(elements)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf",
                             headers={"Content-Disposition": "attachment; filename=SGI_HRMS_Employee_Credentials.pdf"})


@router.get("/admin/employee-credentials/excel")
async def download_credentials_excel(entity_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Download all employee login credentials as CSV/Excel."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Super Admin/Admin/HR only")

    creds = await _get_all_employee_credentials(entity_id)
    if not creds:
        raise HTTPException(status_code=404, detail="No employee accounts found")

    import io, csv
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["#", "Employee ID", "Name", "Email", "Password", "Department", "Designation", "Institute"])
    for i, c in enumerate(creds, 1):
        writer.writerow([i, c["employee_id"], c["name"], c["email"], c["password"], c["department"], c["designation"], c["entity"]])

    output = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    return StreamingResponse(output, media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=SGI_HRMS_Employee_Credentials.csv"})


class PasswordResetRequest(BaseModel):
    user_id: str
    new_password: str

@router.post("/admin/reset-password")
async def admin_reset_password(data: PasswordResetRequest, current_user: dict = Depends(get_current_user)):
    """Super Admin resets any user's password."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    user = await db.users.find_one({"user_id": data.user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    await db.users.update_one({"user_id": data.user_id}, {"$set": {"password_hash": hash_password(data.new_password)}})
    await log_audit(current_user, "reset_password", "user", data.user_id, f"Password reset for {user.get('email')}")
    return {"message": f"Password reset for {user.get('email')}"}


# ==================== SUPER ADMIN: CLEAR ALL DATA ====================

@router.post("/admin/clear-all-data")
async def clear_all_data(current_user: dict = Depends(get_current_user)):
    """Super Admin removes ALL data from the system."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    collections = [
        "entities", "users", "departments", "employees", "leave_requests",
        "leave_balances", "payroll", "attendance", "performance_appraisals",
        "documents", "notices", "events", "service_book_entries",
        "ats_positions", "ats_applicants", "geo_configs", "lnd_activities",
        "salary_revisions", "audit_logs", "leave_policies", "leave_policy_logs",
        "roles", "exit_records", "onboarding_data",
    ]
    counts = {}
    for col in collections:
        result = await db[col].delete_many({})
        counts[col] = result.deleted_count
    return {"message": "All data cleared", "deleted_counts": counts}


# ==================== SUPER ADMIN: LOAD DEMO DATA ====================

@router.post("/admin/load-demo-data")
async def load_demo_data(current_user: dict = Depends(get_current_user)):
    """Super Admin clears everything and seeds fresh demo data with new credentials."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    # Clear all first
    collections = [
        "entities", "users", "departments", "employees", "leave_requests",
        "leave_balances", "payroll", "attendance", "performance_appraisals",
        "documents", "notices", "events", "service_book_entries",
        "ats_positions", "ats_applicants", "geo_configs", "lnd_activities",
        "salary_revisions", "audit_logs", "leave_policies", "leave_policy_logs",
        "roles", "exit_records", "onboarding_data",
    ]
    for col in collections:
        await db[col].delete_many({})

    main_entity_id = f"entity_{uuid.uuid4().hex[:8]}"

    # Super Admin with new credentials
    super_admin = {
        "user_id": "user_admin",
        "email": "admin@sgi.in",
        "name": "System Administrator",
        "role": "super_admin",
        "password_hash": hash_password("Sgi@555#@!"),
        "is_active": True, "is_approved": True, "approval_status": "approved",
        "custom_permissions": [], "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(super_admin)

    # Entities
    entities_data = [
        {"name": "SGI International School", "type": "International School", "code": "SGIS", "compliance_body": "CBSE/IB"},
        {"name": "SGI JEE/NEET Academy", "type": "JEE/NEET Coaching Academy", "code": "SGIJEE", "compliance_body": "Internal"},
        {"name": "Sanjay Ghodawat University", "type": "University (UGC)", "code": "SGU", "compliance_body": "UGC"},
        {"name": "SGI Engineering College", "type": "Engineering/Polytechnic (AICTE)", "code": "SGIEC", "compliance_body": "AICTE/MSBTE"},
    ]
    entities = []
    for ed in entities_data:
        eid = main_entity_id if ed["code"] == "SGIEC" else f"entity_{uuid.uuid4().hex[:8]}"
        entity = Entity(entity_id=eid, name=ed["name"], type=ed["type"], code=ed["code"],
                        compliance_body=ed["compliance_body"], created_by=super_admin["user_id"])
        ed_dict = entity.model_dump()
        ed_dict["created_at"] = ed_dict["created_at"].isoformat()
        await db.entities.insert_one(ed_dict)
        entities.append(entity)

    main_entity = next(e for e in entities if e.code == "SGIEC")

    # Departments
    dept_names = [("Computer Science", "CS"), ("Electronics", "ECE"), ("Mechanical", "ME"),
                  ("Civil", "CE"), ("Mathematics", "MATH"), ("Physics", "PHY")]
    dept_ids = {}
    for entity in entities:
        for dn, dc in dept_names:
            dept = Department(entity_id=entity.entity_id, name=dn, code=dc)
            dd = dept.model_dump()
            dd["created_at"] = dd["created_at"].isoformat()
            await db.departments.insert_one(dd)
            if entity.entity_id == main_entity.entity_id:
                dept_ids[dc] = dept.department_id

    # Demo users
    demo_users = [
        {"user_id": "user_hr", "email": "hr@sgi.in", "name": "Meera Kulkarni (HR Manager)", "role": "hr",
         "entity_id": main_entity.entity_id, "department": "Administration", "password": "hr123"},
        {"user_id": "user_principal", "email": "principal@sgi.in", "name": "Dr. Sanjay Patil (Principal)", "role": "principal",
         "entity_id": main_entity.entity_id, "password": "principal123"},
        {"user_id": "user_hod_cs", "email": "hod.cs@sgi.in", "name": "Dr. Rajesh Sharma (HOD - CS)", "role": "hod",
         "entity_id": main_entity.entity_id, "department": "Computer Science", "password": "hod123"},
        {"user_id": "user_hod_ece", "email": "hod.ece@sgi.in", "name": "Dr. Priya Patel (HOD - ECE)", "role": "hod",
         "entity_id": main_entity.entity_id, "department": "Electronics", "password": "hod123"},
        {"user_id": "user_finance", "email": "finance@sgi.in", "name": "Anil Deshmukh (Finance Manager)", "role": "finance",
         "entity_id": main_entity.entity_id, "department": "Administration", "password": "finance123"},
        {"user_id": "user_emp1", "email": "amit.kumar@sgi.in", "name": "Amit Kumar (Asst Prof - CS)", "role": "employee",
         "entity_id": main_entity.entity_id, "department": "Computer Science", "reports_to": "user_hod_cs", "password": "emp123"},
        {"user_id": "user_emp2", "email": "sunita.verma@sgi.in", "name": "Sunita Verma (Lecturer - ECE)", "role": "employee",
         "entity_id": main_entity.entity_id, "department": "Electronics", "reports_to": "user_hod_ece", "password": "emp123"},
        {"user_id": "user_emp3", "email": "rahul.joshi@sgi.in", "name": "Rahul Joshi (Lab Instructor - CS)", "role": "employee",
         "entity_id": main_entity.entity_id, "department": "Computer Science", "reports_to": "user_hod_cs", "password": "emp123"},
    ]

    for u in demo_users:
        pwd = u.pop("password")
        user_doc = {**u, "password_hash": hash_password(pwd), "is_active": True, "is_approved": True,
                    "approval_status": "approved", "custom_permissions": [], "revoked_permissions": [],
                    "created_at": datetime.now(timezone.utc).isoformat()}
        await db.users.insert_one(user_doc)

    await db.entities.update_one({"entity_id": main_entity.entity_id}, {"$set": {"hr_user_id": "user_hr"}})
    await db.departments.update_one({"department_id": dept_ids.get("CS")}, {"$set": {"hod_id": "user_hod_cs"}})
    await db.departments.update_one({"department_id": dept_ids.get("ECE")}, {"$set": {"hod_id": "user_hod_ece"}})

    # HR for other entities
    for entity in entities:
        if entity.entity_id != main_entity.entity_id:
            hr_id = f"user_{uuid.uuid4().hex[:12]}"
            hr_doc = {
                "user_id": hr_id, "email": f"hr.{entity.code.lower()}@sgi.in",
                "name": f"HR Manager - {entity.name}", "role": "hr", "entity_id": entity.entity_id,
                "password_hash": hash_password("hr123"), "is_active": True, "is_approved": True,
                "approval_status": "approved", "custom_permissions": [], "revoked_permissions": [],
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            await db.users.insert_one(hr_doc)
            await db.entities.update_one({"entity_id": entity.entity_id}, {"$set": {"hr_user_id": hr_id}})

    # Employees
    sample_emps = [
        {"first_name": "Rajesh", "last_name": "Sharma", "category": "Professor", "department": "Computer Science",
         "designation": "HOD & Professor", "basic_salary": 150000, "user_id": "user_hod_cs"},
        {"first_name": "Amit", "last_name": "Kumar", "category": "Assistant Professor", "department": "Computer Science",
         "designation": "Assistant Professor", "basic_salary": 80000, "user_id": "user_emp1"},
        {"first_name": "Rahul", "last_name": "Joshi", "category": "Lab Instructor", "department": "Computer Science",
         "designation": "Lab Assistant", "basic_salary": 35000, "user_id": "user_emp3"},
        {"first_name": "Priya", "last_name": "Patel", "category": "Associate Professor", "department": "Electronics",
         "designation": "HOD & Associate Professor", "basic_salary": 120000, "user_id": "user_hod_ece"},
        {"first_name": "Sunita", "last_name": "Verma", "category": "Lecturer", "department": "Electronics",
         "designation": "Senior Lecturer", "basic_salary": 60000, "user_id": "user_emp2"},
        {"first_name": "Vikram", "last_name": "Singh", "category": "Assistant Professor", "department": "Mechanical",
         "designation": "Assistant Professor", "basic_salary": 75000},
        {"first_name": "Neha", "last_name": "Gupta", "category": "Lecturer", "department": "Civil",
         "designation": "Lecturer", "basic_salary": 55000},
        {"first_name": "Meera", "last_name": "Kulkarni", "category": "Non-teaching Staff", "department": "Administration",
         "designation": "HR Manager", "basic_salary": 70000, "user_id": "user_hr"},
        {"first_name": "Sanjay", "last_name": "Patil", "category": "Professor", "department": "Administration",
         "designation": "Principal", "basic_salary": 200000, "user_id": "user_principal"},
        {"first_name": "Anil", "last_name": "Deshmukh", "category": "Non-teaching Staff", "department": "Administration",
         "designation": "Finance Manager", "basic_salary": 65000, "user_id": "user_finance"},
    ]
    for ed in sample_emps:
        uid = ed.pop("user_id", None)
        emp = Employee(
            entity_id=main_entity.entity_id,
            email=f"{ed['first_name'].lower()}.{ed['last_name'].lower()}@sgi.in",
            date_of_joining="2023-01-15", appointment_type="Permanent", experience_years=8,
            highest_qualification="PhD" if ed["category"] in ["Professor", "Associate Professor"] else "M.Tech",
            user_id=uid, **ed,
        )
        emp_d = emp.model_dump()
        emp_d["created_at"] = emp_d["created_at"].isoformat()
        emp_d["updated_at"] = emp_d["updated_at"].isoformat()
        await db.employees.insert_one(emp_d)
        for lt in LEAVE_TYPES:
            await db.leave_balances.insert_one({"employee_id": emp.employee_id, "leave_type": lt, "total": 12, "used": 0, "balance": 12})

    return {
        "message": "Demo data loaded with new credentials",
        "credentials": {
            "super_admin": {"email": "admin@sgi.in", "password": "Sgi@555#@!"},
            "hr": {"email": "hr@sgi.in", "password": "hr123"},
            "principal": {"email": "principal@sgi.in", "password": "principal123"},
            "hod_cs": {"email": "hod.cs@sgi.in", "password": "hod123"},
            "hod_ece": {"email": "hod.ece@sgi.in", "password": "hod123"},
            "finance": {"email": "finance@sgi.in", "password": "finance123"},
            "employee1": {"email": "amit.kumar@sgi.in", "password": "emp123"},
            "employee2": {"email": "sunita.verma@sgi.in", "password": "emp123"},
            "employee3": {"email": "rahul.joshi@sgi.in", "password": "emp123"},
        },
    }


# ==================== SUPER ADMIN: UNIVERSAL RECORD DELETE ====================

@router.delete("/admin/records/{collection}/{record_id}")
async def admin_delete_record(collection: str, record_id: str, current_user: dict = Depends(get_current_user)):
    """Super Admin deletes any record from any collection."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    COLLECTION_ID_MAP = {
        "employees": "employee_id", "users": "user_id", "entities": "entity_id",
        "departments": "department_id", "leave_requests": "leave_id", "payroll": "payroll_id",
        "attendance": "record_id", "lnd_activities": "activity_id", "salary_revisions": "revision_id",
        "ats_positions": "position_id", "ats_applicants": "applicant_id",
        "performance_appraisals": "appraisal_id", "documents": "document_id",
        "notices": "notice_id", "events": "event_id", "service_book_entries": "entry_id",
        "geo_configs": "config_id", "leave_policies": "policy_id", "roles": "role_id",
    }
    id_field = COLLECTION_ID_MAP.get(collection)
    if not id_field:
        raise HTTPException(status_code=400, detail=f"Unknown collection: {collection}")

    result = await db[collection].delete_one({id_field: record_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Record not found")
    await log_audit(current_user, "delete", collection, record_id, f"Super Admin deleted {collection}/{record_id}")
    return {"message": f"Deleted {collection}/{record_id}"}


# ==================== SUPER ADMIN: UNIVERSAL RECORD UPDATE ====================

@router.put("/admin/records/{collection}/{record_id}")
async def admin_update_record(collection: str, record_id: str, request: Request, current_user: dict = Depends(get_current_user)):
    """Super Admin updates any record in any collection."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    COLLECTION_ID_MAP = {
        "employees": "employee_id", "users": "user_id", "entities": "entity_id",
        "departments": "department_id", "leave_requests": "leave_id", "payroll": "payroll_id",
        "attendance": "record_id", "lnd_activities": "activity_id", "salary_revisions": "revision_id",
        "ats_positions": "position_id", "ats_applicants": "applicant_id",
        "performance_appraisals": "appraisal_id", "documents": "document_id",
        "notices": "notice_id", "events": "event_id", "service_book_entries": "entry_id",
        "geo_configs": "config_id", "leave_policies": "policy_id", "roles": "role_id",
    }
    id_field = COLLECTION_ID_MAP.get(collection)
    if not id_field:
        raise HTTPException(status_code=400, detail=f"Unknown collection: {collection}")

    body = await request.json()
    body.pop("_id", None)
    body.pop(id_field, None)  # prevent changing the ID
    body["updated_at"] = datetime.now(timezone.utc).isoformat()

    result = await db[collection].update_one({id_field: record_id}, {"$set": body})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Record not found")
    updated = await db[collection].find_one({id_field: record_id}, {"_id": 0})
    await log_audit(current_user, "update", collection, record_id, f"Super Admin updated {collection}/{record_id}: {list(body.keys())}")
    return updated


# ==================== SUPER ADMIN: BULK OPERATIONS ====================

@router.post("/admin/bulk-delete")
async def admin_bulk_delete(request: Request, current_user: dict = Depends(get_current_user)):
    """Super Admin bulk deletes records. Body: {collection, record_ids: []}"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    body = await request.json()
    collection = body.get("collection")
    record_ids = body.get("record_ids", [])

    COLLECTION_ID_MAP = {
        "employees": "employee_id", "users": "user_id", "entities": "entity_id",
        "departments": "department_id", "leave_requests": "leave_id", "payroll": "payroll_id",
        "attendance": "record_id", "lnd_activities": "activity_id", "salary_revisions": "revision_id",
    }
    id_field = COLLECTION_ID_MAP.get(collection)
    if not id_field:
        raise HTTPException(status_code=400, detail=f"Unknown collection: {collection}")

    result = await db[collection].delete_many({id_field: {"$in": record_ids}})
    await log_audit(current_user, "bulk_delete", collection, None, f"Bulk deleted {result.deleted_count} records from {collection}")
    return {"message": f"Deleted {result.deleted_count} records", "deleted_count": result.deleted_count}


@router.post("/admin/bulk-update")
async def admin_bulk_update(request: Request, current_user: dict = Depends(get_current_user)):
    """Super Admin bulk updates records. Body: {collection, record_ids: [], update_fields: {}}"""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    body = await request.json()
    collection = body.get("collection")
    record_ids = body.get("record_ids", [])
    update_fields = body.get("update_fields", {})

    COLLECTION_ID_MAP = {
        "employees": "employee_id", "users": "user_id", "entities": "entity_id",
        "departments": "department_id", "leave_requests": "leave_id", "payroll": "payroll_id",
        "attendance": "record_id", "lnd_activities": "activity_id", "salary_revisions": "revision_id",
    }
    id_field = COLLECTION_ID_MAP.get(collection)
    if not id_field:
        raise HTTPException(status_code=400, detail=f"Unknown collection: {collection}")

    update_fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db[collection].update_many({id_field: {"$in": record_ids}}, {"$set": update_fields})
    await log_audit(current_user, "bulk_update", collection, None, f"Bulk updated {result.modified_count} records in {collection}")
    return {"message": f"Updated {result.modified_count} records", "modified_count": result.modified_count}


@router.post("/reset-demo-users")
async def reset_demo_users(current_user: dict = Depends(require_permission("entities.edit"))):
    """Reset/Create demo users for testing leave approval workflow"""
    
    # Get main entity (SGI Engineering College)
    main_entity = await db.entities.find_one({"code": "SGIEC"}, {"_id": 0})
    if not main_entity:
        raise HTTPException(status_code=404, detail="Main entity (SGIEC) not found")
    
    main_entity_id = main_entity["entity_id"]
    
    # Get CS department
    cs_dept = await db.departments.find_one({"entity_id": main_entity_id, "code": "CS"}, {"_id": 0})
    cs_dept_id = cs_dept["department_id"] if cs_dept else None
    
    demo_users_created = []
    
    # Demo user definitions
    demo_users = [
        {
            "user_id": "user_principal",
            "email": "principal@sgi.edu",
            "name": "Dr. Sanjay Patil (Principal)",
            "role": "principal",
            "entity_id": main_entity_id,
            "department": None,
        },
        {
            "user_id": "user_hod_cs",
            "email": "hod.cs@sgi.edu",
            "name": "Dr. Rajesh Sharma (HOD - CS)",
            "role": "hod",
            "entity_id": main_entity_id,
            "department": "Computer Science",
        },
        {
            "user_id": "user_emp1",
            "email": "employee@sgi.edu",
            "name": "Amit Kumar (Employee - CS)",
            "role": "employee",
            "entity_id": main_entity_id,
            "department": "Computer Science",
            "reports_to": "user_hod_cs",
        },
    ]
    
    passwords = {
        "principal@sgi.edu": "principal123",
        "hod.cs@sgi.edu": "hod123",
        "employee@sgi.edu": "emp123",
    }
    
    for user_data in demo_users:
        # Check if user already exists
        existing = await db.users.find_one({"email": user_data["email"]}, {"_id": 0})
        if existing:
            # Update the existing user to ensure correct settings
            await db.users.update_one(
                {"email": user_data["email"]},
                {"$set": {
                    "role": user_data["role"],
                    "entity_id": user_data["entity_id"],
                    "department": user_data.get("department"),
                    "reports_to": user_data.get("reports_to"),
                    "is_active": True,
                    "is_approved": True,
                    "approval_status": "approved",
                    "password_hash": hash_password(passwords[user_data["email"]])
                }}
            )
            demo_users_created.append({"email": user_data["email"], "action": "updated"})
        else:
            # Create new user
            new_user = {
                **user_data,
                "password_hash": hash_password(passwords[user_data["email"]]),
                "is_active": True,
                "is_approved": True,
                "approval_status": "approved",
                "custom_permissions": [],
                "revoked_permissions": [],
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.users.insert_one(new_user)
            demo_users_created.append({"email": user_data["email"], "action": "created"})
    
    # Update CS department with HOD
    if cs_dept_id:
        await db.departments.update_one(
            {"department_id": cs_dept_id},
            {"$set": {"hod_id": "user_hod_cs"}}
        )
    
    # Create employee records if they don't exist
    emp_exists = await db.employees.find_one({"email": "employee@sgi.edu"}, {"_id": 0})
    if not emp_exists:
        emp = Employee(
            entity_id=main_entity_id,
            first_name="Amit",
            last_name="Kumar",
            email="employee@sgi.edu",
            category="Assistant Professor",
            department="Computer Science",
            designation="Assistant Professor",
            date_of_joining="2023-01-15",
            appointment_type="Permanent",
            basic_salary=80000,
            highest_qualification="M.Tech",
            experience_years=5,
            user_id="user_emp1"
        )
        emp_dict = emp.model_dump()
        emp_dict["created_at"] = emp_dict["created_at"].isoformat()
        emp_dict["updated_at"] = emp_dict["updated_at"].isoformat()
        await db.employees.insert_one(emp_dict)
        
        # Create leave balances
        for leave_type in LEAVE_TYPES:
            balance = {"employee_id": emp.employee_id, "leave_type": leave_type, "total": 12, "used": 0, "balance": 12}
            await db.leave_balances.insert_one(balance)
        
        demo_users_created.append({"email": "employee@sgi.edu", "employee_id": emp.employee_id, "action": "employee_record_created"})
    
    return {
        "message": "Demo users reset successfully",
        "users_processed": demo_users_created,
        "credentials": {
            "principal": {"email": "principal@sgi.edu", "password": "principal123", "role": "Principal (L2 Approval)"},
            "hod": {"email": "hod.cs@sgi.edu", "password": "hod123", "role": "HOD CS (L1 Approval)"},
            "employee": {"email": "employee@sgi.edu", "password": "emp123", "role": "Employee"},
            "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123", "role": "HR Manager (L3 Approval)"}
        },
        "leave_approval_flow": "Employee applies → HOD (L1) approves → Principal (L2) approves → HR (L3) approves"
    }

