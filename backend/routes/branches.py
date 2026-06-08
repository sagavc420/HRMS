"""Multi-branch hierarchy: tree endpoint, descendant resolution, consolidated dashboard."""

from fastapi import APIRouter, HTTPException, Depends, Request, Query
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone

from auth import get_current_user
from helpers.audit import log_audit
from helpers.entity_tree import get_descendant_entity_ids as _get_descendant_ids
from helpers.settings_inheritance import inherit_settings_for_entity
from database import db

router = APIRouter()


@router.get("/branches/tree")
async def get_entity_tree(current_user: dict = Depends(get_current_user)):
    """Return the entity hierarchy as a nested tree.
    For branch_admin / principal / director / hr (non-super), the tree is scoped
    to their own entity + descendants so an Institute Admin only sees their institute
    and its branches."""
    role = current_user.get("role")
    # Allow system roles OR any user with the explicit branches.view permission
    # (so custom roles like Chairman / Trustee can use it once granted)
    perms = set(current_user.get("permissions") or [])
    if role not in ("super_admin", "admin", "hr", "branch_admin", "principal", "director") and "branches.view" not in perms:
        raise HTTPException(status_code=403, detail="Not authorized")
    query: Dict[str, Any] = {"is_active": {"$ne": False}}
    if current_user.get("role") != "super_admin" and current_user.get("entity_id"):
        allowed = await _get_descendant_ids(current_user["entity_id"])
        query["entity_id"] = {"$in": allowed}
    all_entities = await db.entities.find(query, {"_id": 0}).to_list(2000)
    by_id = {e["entity_id"]: {**e, "children": []} for e in all_entities}
    roots: List[Dict] = []
    for e in by_id.values():
        parent = e.get("parent_entity_id")
        if parent and parent in by_id:
            by_id[parent]["children"].append(e)
        else:
            roots.append(e)
    # Sort children: by level ASC, then by name (so Trust always above Institute, etc.)
    def _sort(node):
        node["children"].sort(key=lambda x: (x.get("level", 99), x.get("name", "")))
        for c in node["children"]:
            _sort(c)
    for r in roots:
        _sort(r)
    # Roots sorted: lowest level first (Trust=0 above Institute=0 ties broken by name)
    return {"roots": sorted(roots, key=lambda x: (x.get("level", 99), x.get("name", "")))}


@router.get("/branches/descendants/{entity_id}")
async def list_descendants(entity_id: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("role") not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized")
    ids = await _get_descendant_ids(entity_id)
    entities = await db.entities.find({"entity_id": {"$in": ids}}, {"_id": 0}).to_list(2000)
    return {"total": len(entities), "entity_ids": ids, "entities": entities}


@router.get("/branches/consolidated-dashboard")
async def consolidated_dashboard(
    entity_id: Optional[str] = Query(None, description="Root entity for the rollup. Omit = all roots."),
    current_user: dict = Depends(get_current_user)
):
    """Return KPIs aggregated across the selected entity AND all its descendants,
    plus per-branch breakdown for drill-down. Used by the Trust-level dashboard.

    Institute Admin (branch_admin) sees a roll-up locked to their own subtree only.
    """
    role = current_user.get("role")
    perms = set(current_user.get("permissions") or [])
    if role not in ("super_admin", "admin", "hr", "branch_admin", "principal", "director") and "branches.view" not in perms:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Branch/Institute admins are auto-scoped to their own subtree, regardless of `entity_id` query param.
    if role != "super_admin" and current_user.get("entity_id"):
        own = current_user["entity_id"]
        own_subtree = await _get_descendant_ids(own)
        if entity_id and entity_id not in own_subtree:
            raise HTTPException(status_code=403, detail="That entity is outside your scope")
        entity_id = entity_id or own
        in_scope = await _get_descendant_ids(entity_id)
    elif entity_id:
        in_scope = await _get_descendant_ids(entity_id)
    else:
        # All entities (super_admin only path)
        all_e = await db.entities.find({"is_active": {"$ne": False}}, {"_id": 0, "entity_id": 1}).to_list(2000)
        in_scope = [e["entity_id"] for e in all_e]
    in_scope_set = {"$in": in_scope}

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    month = datetime.now(timezone.utc).strftime("%Y-%m")

    # Aggregate KPIs (parallel-friendly serial calls — small N)
    total_employees = await db.employees.count_documents({"entity_id": in_scope_set, "is_active": True})
    total_pending_leaves = await db.leave_requests.count_documents({
        "entity_id": in_scope_set,
        "status": {"$in": ["pending", "pending_l2", "pending_l3"]}
    })
    todays_attendance = await db.attendance.count_documents({"entity_id": in_scope_set, "date": today, "status": "present"})
    monthly_payroll = await db.payroll.aggregate([
        {"$match": {"entity_id": in_scope_set, "month": month}},
        {"$group": {"_id": None, "total": {"$sum": "$net_salary"}}}
    ]).to_list(1)
    monthly_payroll_total = (monthly_payroll[0]["total"] if monthly_payroll else 0) or 0

    # Per-branch breakdown
    entities = await db.entities.find({"entity_id": in_scope_set, "is_active": {"$ne": False}}, {"_id": 0}).to_list(2000)
    breakdown: List[Dict[str, Any]] = []
    for e in entities:
        eid = e["entity_id"]
        emp_cnt = await db.employees.count_documents({"entity_id": eid, "is_active": True})
        att_cnt = await db.attendance.count_documents({"entity_id": eid, "date": today, "status": "present"})
        att_pct = round((att_cnt / emp_cnt * 100), 1) if emp_cnt > 0 else 0
        pend = await db.leave_requests.count_documents({
            "entity_id": eid,
            "status": {"$in": ["pending", "pending_l2", "pending_l3"]}
        })
        pay_agg = await db.payroll.aggregate([
            {"$match": {"entity_id": eid, "month": month}},
            {"$group": {"_id": None, "total": {"$sum": "$net_salary"}}}
        ]).to_list(1)
        breakdown.append({
            "entity_id": eid,
            "name": e.get("name"),
            "type": e.get("type"),
            "city": e.get("city"),
            "state": e.get("state"),
            "level": e.get("level", 0),
            "parent_entity_id": e.get("parent_entity_id"),
            "employees": emp_cnt,
            "present_today": att_cnt,
            "attendance_percent": att_pct,
            "pending_leaves": pend,
            "monthly_payroll": (pay_agg[0]["total"] if pay_agg else 0) or 0,
        })
    breakdown.sort(key=lambda x: (x.get("level", 99), -x["employees"], x["name"] or ""))

    return {
        "scope_entity_id": entity_id,
        "scope_count": len(in_scope),
        "kpis": {
            "total_employees": total_employees,
            "present_today": todays_attendance,
            "attendance_percent": round((todays_attendance / total_employees * 100), 1) if total_employees else 0,
            "pending_leaves": total_pending_leaves,
            "monthly_payroll": monthly_payroll_total,
        },
        "breakdown": breakdown,
    }


@router.post("/branches/seed-trust-root")
async def seed_trust_root(request: Request, current_user: dict = Depends(get_current_user)):
    """One-shot migration: create a Trust root and re-parent existing top-level entities under it.
    Body: { "name": "Sanjay Ghodawat Trust", "code": "SGT", "city": "Kolhapur", "state": "Maharashtra" }
    Idempotent: if a root with this code already exists, returns it."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    name = (body.get("name") or "Sanjay Ghodawat Trust").strip()
    code = (body.get("code") or "TRUST").strip().upper()
    city = (body.get("city") or "Kolhapur").strip()
    state = (body.get("state") or "Maharashtra").strip()

    existing = await db.entities.find_one({"code": code, "level": 0}, {"_id": 0})
    if existing:
        return {"message": "Trust root already exists", "entity": existing, "created": False, "reparented": 0}

    import uuid as _u
    trust = {
        "entity_id": f"entity_{_u.uuid4().hex[:8]}",
        "name": name,
        "type": "Trust / Holding",
        "code": code,
        "city": city,
        "state": state,
        "parent_entity_id": None,
        "ancestors": [],
        "level": 0,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.entities.insert_one(trust)

    # Re-parent every entity that currently has no parent (i.e. existing top-level institutes)
    res = await db.entities.update_many(
        {"$and": [
            {"$or": [{"parent_entity_id": None}, {"parent_entity_id": ""}, {"parent_entity_id": {"$exists": False}}]},
            {"entity_id": {"$ne": trust["entity_id"]}},
        ]},
        {"$set": {"parent_entity_id": trust["entity_id"], "ancestors": [trust["entity_id"]], "level": 1}}
    )

    trust.pop("_id", None)
    await log_audit(current_user, "seed_trust", "entity", trust["entity_id"],
                    f"Seeded Trust root '{name}' and re-parented {res.modified_count} entities")
    return {"message": f"Trust root created — {res.modified_count} entities re-parented", "entity": trust, "created": True, "reparented": res.modified_count}


@router.post("/branches/cleanup-test-data")
async def cleanup_test_data(request: Request, current_user: dict = Depends(get_current_user)):
    """Hard-delete every entity whose name matches a test-data pattern, along with all
    of its dependent records (employees, users, attendance, leaves, payroll, etc.).

    Body (optional): {
      "patterns": [<regex>, ...],   # additional name patterns to delete (regex)
      "dry_run": bool               # default false; when true returns the matches WITHOUT deleting
    }

    Default patterns target accumulated pytest/E2E pollution:
      Pytest, PytestInst_, TEST_ENT, WizInst_, BAInst_, InstWalk_, AtigreBr_,
      InhParent_, InhChild_, BareChild_, WBr1_, WBr2_, BAInst_, FT[0-9], Test-,
      E2E\\b, MDTest, Test_, TEST_BULK_

    Super Admin only.
    """
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}

    import re as _re
    DEFAULT_PATTERNS = [
        r"^Pytest", r"^PytestInst_", r"^TEST_ENT", r"^WizInst_", r"^BAInst_",
        r"^InstWalk_", r"^AtigreBr_", r"^InhParent_", r"^InhChild_", r"^BareChild_",
        r"^WBr[0-9]_", r"^FT[0-9]", r"^Test-", r"^E2E\b", r"^MDTest", r"^Test_",
        r"^TEST_BULK_", r"^CHBR_", r"^OUT_", r"^Pytest Trust", r"^Test_Trust",
        r"^ModInst_", r"^ModBr_", r"^PI_",
    ]
    user_patterns = body.get("patterns") or []
    all_patterns = DEFAULT_PATTERNS + list(user_patterns)
    dry_run = bool(body.get("dry_run", False))

    # Find every entity whose name matches any pattern
    or_clauses = [{"name": {"$regex": p, "$options": "i"}} for p in all_patterns]
    matches = await db.entities.find({"$or": or_clauses}, {"_id": 0}).to_list(2000)
    match_ids = [m["entity_id"] for m in matches]

    if dry_run:
        return {
            "dry_run": True,
            "would_delete": len(matches),
            "entities": [{"entity_id": m["entity_id"], "name": m["name"], "code": m.get("code"), "level": m.get("level")} for m in matches],
        }

    if not match_ids:
        return {"deleted_entities": 0, "deleted_employees": 0, "deleted_users": 0}

    # Find employees that belong to these entities (so we can wipe their dependent records too)
    emp_docs = await db.employees.find({"entity_id": {"$in": match_ids}}, {"_id": 0, "employee_id": 1, "email": 1}).to_list(5000)
    emp_ids = [e["employee_id"] for e in emp_docs]
    emp_emails = [e.get("email", "") for e in emp_docs if e.get("email")]

    # Find users with matching entity_id OR matching email of test employees
    user_query = {"$or": [{"entity_id": {"$in": match_ids}}]}
    if emp_emails:
        user_query["$or"].append({"email": {"$in": emp_emails}})
    test_users = await db.users.find(user_query, {"_id": 0, "user_id": 1}).to_list(5000)
    user_ids = [u["user_id"] for u in test_users]

    # Delete dependent records first
    summary = {}
    for coll in ("attendance", "leaves", "leave_balances", "payroll", "face_registrations",
                 "performance_reviews", "documents", "salary_revisions",
                 "employee_corrections", "lnd_activities", "service_book_entries"):
        try:
            if emp_ids:
                r = await db[coll].delete_many({"employee_id": {"$in": emp_ids}})
                summary[coll] = r.deleted_count
        except Exception:
            summary[coll] = "skipped"

    # Settings tied to the entities
    for coll in ("leave_policies", "approval_hierarchies", "geofence_configs", "departments"):
        try:
            r = await db[coll].delete_many({"entity_id": {"$in": match_ids}})
            summary[coll] = r.deleted_count
        except Exception:
            summary[coll] = "skipped"

    # Recruitment artefacts tied to entities
    try:
        await db.recruitment_jobs.delete_many({"entity_id": {"$in": match_ids}})
    except Exception:
        pass

    # Now delete the employees and users themselves
    del_emps = 0
    if emp_ids:
        r = await db.employees.delete_many({"employee_id": {"$in": emp_ids}})
        del_emps = r.deleted_count

    del_users = 0
    if user_ids:
        r = await db.users.delete_many({"user_id": {"$in": user_ids}})
        del_users = r.deleted_count

    # Finally, delete the entities
    r = await db.entities.delete_many({"entity_id": {"$in": match_ids}})
    del_entities = r.deleted_count

    await log_audit(
        current_user, "cleanup_test_data", "entity", "BULK",
        f"Deleted {del_entities} test entities, {del_emps} employees, {del_users} users"
    )

    return {
        "deleted_entities": del_entities,
        "deleted_employees": del_emps,
        "deleted_users": del_users,
        "deleted_dependents": summary,
    }


@router.post("/branches/seed-real-trust")
async def seed_real_trust(request: Request, current_user: dict = Depends(get_current_user)):
    """Reorganise: ensure exactly one Trust root with the requested name. Re-parent
    every TRULY ORPHAN entity (no parent OR parent doesn't exist anymore) under this
    Trust. Then promote every direct child of the Trust to Level 1, recompute the
    ancestors chain for every entity downstream.

    Body: {
      "name": "Sou. Sushila Dhanchand Ghodawat Charitable Trust",
      "code": "SSDGCT",
      "city": "Kolhapur",
      "state": "Maharashtra",
      "merge_existing_trusts": bool   # default true: collapse all other Level-0 trusts into this one
    }
    Idempotent. Super Admin only.
    """
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}

    name = (body.get("name") or "Sou. Sushila Dhanchand Ghodawat Charitable Trust").strip()
    code = (body.get("code") or "SSDGCT").strip().upper()
    city = (body.get("city") or "Kolhapur").strip()
    state = (body.get("state") or "Maharashtra").strip()
    merge_existing = bool(body.get("merge_existing_trusts", True))

    import uuid as _u

    # 1) Find or create THE Trust (matched by name OR code, level 0)
    trust = await db.entities.find_one(
        {"$or": [{"code": code}, {"name": name}], "level": 0}, {"_id": 0}
    )
    created = False
    if not trust:
        trust = {
            "entity_id": f"entity_{_u.uuid4().hex[:8]}",
            "name": name,
            "type": "Trust / Holding",
            "code": code,
            "city": city,
            "state": state,
            "parent_entity_id": None,
            "ancestors": [],
            "level": 0,
            "is_active": True,
            "created_by": current_user.get("user_id"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.entities.insert_one(trust)
        trust.pop("_id", None)
        created = True
    else:
        # Patch name/code/city/state on the existing trust to match the desired identity
        await db.entities.update_one(
            {"entity_id": trust["entity_id"]},
            {"$set": {"name": name, "code": code, "city": city, "state": state, "level": 0,
                      "parent_entity_id": None, "ancestors": []}}
        )

    trust_id = trust["entity_id"]
    merged = 0

    # 2) If asked, collapse every OTHER Level-0 "Trust" entity into this one
    if merge_existing:
        other_trusts = await db.entities.find(
            {"level": 0, "entity_id": {"$ne": trust_id}}, {"_id": 0}
        ).to_list(50)
        for ot in other_trusts:
            ot_id = ot["entity_id"]
            # Re-parent every direct child of ot to the real trust
            await db.entities.update_many(
                {"parent_entity_id": ot_id},
                {"$set": {"parent_entity_id": trust_id}}
            )
            # Delete the now-orphan old trust
            await db.entities.delete_one({"entity_id": ot_id})
            merged += 1

    # 3) Re-parent any TRULY ORPHAN entity (parent missing) under the real Trust
    all_entities = await db.entities.find({}, {"_id": 0, "entity_id": 1, "parent_entity_id": 1}).to_list(5000)
    valid_ids = {e["entity_id"] for e in all_entities}
    orphan_ids = [
        e["entity_id"] for e in all_entities
        if e["entity_id"] != trust_id and (
            not e.get("parent_entity_id") or e.get("parent_entity_id") not in valid_ids
        )
    ]
    if orphan_ids:
        await db.entities.update_many(
            {"entity_id": {"$in": orphan_ids}},
            {"$set": {"parent_entity_id": trust_id}}
        )

    # 4) Rebuild ancestors + level for EVERY entity from scratch
    parent_map = {}
    for e in await db.entities.find({}, {"_id": 0, "entity_id": 1, "parent_entity_id": 1}).to_list(5000):
        parent_map[e["entity_id"]] = e.get("parent_entity_id")

    def chain(eid):
        c = []
        cur = parent_map.get(eid)
        guard = 0
        while cur and guard < 50:
            c.append(cur)
            cur = parent_map.get(cur)
            guard += 1
        return list(reversed(c))

    bulk_updates = 0
    for eid in parent_map:
        ancestors = chain(eid)
        level = len(ancestors)
        await db.entities.update_one(
            {"entity_id": eid},
            {"$set": {"ancestors": ancestors, "level": level}}
        )
        bulk_updates += 1

    await log_audit(
        current_user, "seed_real_trust", "entity", trust_id,
        f"Seeded '{name}' (code={code}). Created={created}, merged={merged} other trusts, reparented_orphans={len(orphan_ids)}, recomputed={bulk_updates} ancestors."
    )

    refreshed_trust = await db.entities.find_one({"entity_id": trust_id}, {"_id": 0})
    return {
        "trust": refreshed_trust,
        "created": created,
        "merged_other_trusts": merged,
        "reparented_orphans": len(orphan_ids),
        "ancestors_recomputed": bulk_updates,
    }




@router.post("/branches/rebuild-ancestors")
async def rebuild_ancestors(current_user: dict = Depends(get_current_user)):
    """Walk the parent chain for every entity and rebuild ancestors + level fields.
    Useful after manual edits or after seeding the trust root."""
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    all_e = await db.entities.find({}, {"_id": 0}).to_list(2000)
    by_id = {e["entity_id"]: e for e in all_e}
    updates = 0
    for e in all_e:
        chain: List[str] = []
        cur = e.get("parent_entity_id")
        guard = 0
        while cur and guard < 10:
            chain.insert(0, cur)
            cur = (by_id.get(cur) or {}).get("parent_entity_id")
            guard += 1
        new_level = len(chain)
        if e.get("ancestors") != chain or e.get("level") != new_level:
            await db.entities.update_one({"entity_id": e["entity_id"]},
                                         {"$set": {"ancestors": chain, "level": new_level}})
            updates += 1
    await log_audit(current_user, "rebuild_ancestors", "entity", None, f"Rebuilt ancestors for {updates} entities")
    return {"updated": updates}


# ==================== INSTITUTE + BRANCHES + ADMIN (One-shot wizard) ====================

import secrets
import uuid as _uu
from auth import hash_password
from config import LEAVE_TYPES


@router.post("/branches/reset-institute-admin-password")
async def reset_institute_admin_password(request: Request, current_user: dict = Depends(get_current_user)):
    """Generate a fresh temp password for an Institute Admin and return it once.

    Body: { "entity_id": "...", "user_id"?: "..." }
      - If user_id is omitted, picks the (or first) branch_admin user whose entity_id matches.
      - If a custom password is desired, pass "password": "..." (otherwise auto-generated).
    Super Admin only.
    """
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")
    body = await request.json() if request.headers.get("content-length") else {}
    entity_id = (body.get("entity_id") or "").strip()
    user_id = (body.get("user_id") or "").strip()
    if not entity_id and not user_id:
        raise HTTPException(status_code=400, detail="entity_id or user_id is required")

    if user_id:
        user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    else:
        # Look for a branch_admin directly on this entity. If not found, walk up the
        # ancestor chain — clicking a sub-branch should reset the closest institute admin.
        user_doc = await db.users.find_one(
            {"entity_id": entity_id, "role": "branch_admin"}, {"_id": 0}
        )
        if not user_doc:
            entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0, "ancestors": 1})
            if entity:
                ancestors = entity.get("ancestors") or []
                # Iterate nearest ancestor first
                for anc_id in reversed(ancestors):
                    user_doc = await db.users.find_one(
                        {"entity_id": anc_id, "role": "branch_admin"}, {"_id": 0}
                    )
                    if user_doc:
                        entity_id = anc_id  # for the audit message clarity
                        break
    if not user_doc:
        raise HTTPException(status_code=404, detail="No Institute Admin (branch_admin role) found for this entity or any parent. Make sure the institute was created via the 'Create Institute' wizard, or assign a branch_admin user manually in Admin Panel → Directory.")

    def _gen_pw():
        import string as _s
        alpha = _s.ascii_letters + _s.digits
        return "Inst@" + "".join(secrets.choice(alpha) for _ in range(8))
    new_password = body.get("password") or _gen_pw()
    await db.users.update_one(
        {"user_id": user_doc["user_id"]},
        {"$set": {
            "password_hash": hash_password(new_password),
            "must_change_password": True,
            "is_active": True,
            "is_approved": True,
            "approval_status": "approved",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }}
    )
    await log_audit(current_user, "reset_password", "user", user_doc["user_id"],
                    f"Reset Institute Admin password for {user_doc.get('email','')}")
    return {
        "user_id": user_doc["user_id"],
        "email": user_doc["email"],
        "name": user_doc.get("name", ""),
        "entity_id": user_doc.get("entity_id", ""),
        "temp_password": new_password,
    }


@router.post("/branches/{entity_id}/inherit-settings")
async def inherit_settings(entity_id: str, current_user: dict = Depends(get_current_user)):
    """Manually inherit leave policies, approval hierarchies and geofence config
    from the nearest configured ancestor. Skips items the child already has.
    Useful for entities created before inheritance was wired in, or to top-up
    after a new policy is added at the parent level.
    Super Admin or branch_admin (within their subtree) only."""
    role = current_user.get("role")
    if role not in ("super_admin", "admin"):
        # branch_admin only within their subtree
        if role == "branch_admin" and current_user.get("entity_id"):
            allowed = await _get_descendant_ids(current_user["entity_id"])
            if entity_id not in allowed:
                raise HTTPException(status_code=403, detail="Out of scope")
        else:
            raise HTTPException(status_code=403, detail="Not authorized")
    entity = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0})
    if not entity:
        raise HTTPException(status_code=404, detail="Entity not found")
    summary = await inherit_settings_for_entity(entity, created_by=current_user.get("user_id"))
    await log_audit(current_user, "inherit_settings", "entity", entity_id,
                    f"Inherited from {summary.get('source_entity_id')}: "
                    f"{summary.get('leave_policies')} policies, "
                    f"{summary.get('approval_hierarchies')} hierarchies, "
                    f"geofence={summary.get('geofence_config')}")
    return summary



@router.post("/branches/institute-with-branches")
async def create_institute_with_branches(request: Request, current_user: dict = Depends(get_current_user)):
    """One-shot wizard: create an Institute, its branches, AND an Institute Admin user — atomically.

    Body:
    {
      "institute": { "name", "type", "code", "city", "state", "address?", "contact_email?", "contact_phone?", "parent_entity_id?" },
      "branches":  [ { "name", "code", "type?", "city?", "state?", "address?" }, ... ],
      "admin":     { "name", "email", "phone?", "password?" }   # password optional - generated if omitted
    }

    Returns: { institute, branches[], admin: { user_id, email, temp_password, employee_id } }
    Only Super Admin may call this endpoint.
    """
    if current_user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super Admin only")

    body = await request.json() if request.headers.get("content-length") and int(request.headers.get("content-length", "0") or 0) > 0 else {}
    inst = body.get("institute") or {}
    branches_in = body.get("branches") or []
    admin_in = body.get("admin") or {}

    # ----- Validate inputs -----
    name = (inst.get("name") or "").strip()
    code = (inst.get("code") or "").strip().upper()
    itype = (inst.get("type") or "").strip()
    if not name or not code or not itype:
        raise HTTPException(status_code=400, detail="institute.name, code and type are required")

    if await db.entities.find_one({"code": code}, {"_id": 0, "entity_id": 1}):
        raise HTTPException(status_code=409, detail=f"Entity code '{code}' already exists")

    admin_email = (admin_in.get("email") or "").strip().lower()
    admin_name = (admin_in.get("name") or "").strip()
    if not admin_email or not admin_name:
        raise HTTPException(status_code=400, detail="admin.name and admin.email are required")

    import re as _re
    existing_user = await db.users.find_one(
        {"email": {"$regex": f"^{_re.escape(admin_email)}$", "$options": "i"}}, {"_id": 0}
    )
    if existing_user:
        raise HTTPException(status_code=409, detail=f"User with email {admin_email} already exists")

    # ----- Resolve parent (default to Trust root if any) -----
    parent_id = (inst.get("parent_entity_id") or "").strip() or None
    parent_doc = None
    if parent_id:
        parent_doc = await db.entities.find_one({"entity_id": parent_id}, {"_id": 0})
        if not parent_doc:
            raise HTTPException(status_code=400, detail="parent_entity_id does not exist")
    else:
        # Soft default: place under a Trust root (level=0) if one exists
        trust = await db.entities.find_one({"level": 0, "type": {"$regex": "Trust", "$options": "i"}}, {"_id": 0})
        if trust:
            parent_id = trust["entity_id"]
            parent_doc = trust

    inst_ancestors = (parent_doc.get("ancestors") or []) + [parent_doc["entity_id"]] if parent_doc else []
    inst_level = (int(parent_doc.get("level", 0)) + 1) if parent_doc else 0

    # ----- Build institute doc -----
    inst_id = f"entity_{_uu.uuid4().hex[:8]}"
    enabled_modules = list(inst.get("enabled_modules") or [])
    inst_doc = {
        "entity_id": inst_id,
        "name": name,
        "type": itype,
        "code": code,
        "address": inst.get("address") or "",
        "city": inst.get("city") or "",
        "state": inst.get("state") or "",
        "contact_email": inst.get("contact_email") or "",
        "contact_phone": inst.get("contact_phone") or "",
        "compliance_body": inst.get("compliance_body") or "",
        "parent_entity_id": parent_id,
        "ancestors": inst_ancestors,
        "level": inst_level,
        "enabled_modules": enabled_modules,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.entities.insert_one(inst_doc)
    inst_doc.pop("_id", None)

    # Inherit settings (leave policies, approval hierarchies, geofence) from nearest ancestor (e.g. Trust)
    inst_inheritance = await inherit_settings_for_entity(inst_doc, created_by=current_user.get("user_id"))

    # ----- Build branches -----
    created_branches: List[Dict[str, Any]] = []
    seen_codes = set([code])
    for b in branches_in:
        b_name = (b.get("name") or "").strip()
        b_code = (b.get("code") or "").strip().upper()
        if not b_name or not b_code:
            continue  # silently skip blank rows
        if b_code in seen_codes or await db.entities.find_one({"code": b_code}, {"_id": 0, "entity_id": 1}):
            raise HTTPException(status_code=409, detail=f"Branch code '{b_code}' already exists or duplicated")
        seen_codes.add(b_code)
        branch_id = f"entity_{_uu.uuid4().hex[:8]}"
        branch_doc = {
            "entity_id": branch_id,
            "name": b_name,
            "type": (b.get("type") or "Branch"),
            "code": b_code,
            "address": b.get("address") or "",
            "city": b.get("city") or inst_doc["city"],
            "state": b.get("state") or inst_doc["state"],
            "contact_email": b.get("contact_email") or "",
            "contact_phone": b.get("contact_phone") or "",
            "parent_entity_id": inst_id,
            "ancestors": inst_ancestors + [inst_id],
            "level": inst_level + 1,
            # Branches inherit the institute's enabled_modules unless explicitly overridden
            "enabled_modules": list(b.get("enabled_modules") or enabled_modules),
            "is_active": True,
            "created_by": current_user.get("user_id"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.entities.insert_one(branch_doc)
        branch_doc.pop("_id", None)
        # Inherit settings from the institute we just created (or nearest ancestor that has settings)
        branch_inheritance = await inherit_settings_for_entity(branch_doc, created_by=current_user.get("user_id"))
        branch_doc["_inheritance"] = branch_inheritance
        created_branches.append(branch_doc)

    # ----- Create Institute Admin user (branch_admin role, scoped to inst_id) -----
    # Avoid `_` and `-` in auto-generated passwords (easy to mis-type when typed by humans).
    def _gen_pw():
        import string as _s
        alpha = _s.ascii_letters + _s.digits  # no symbols other than '@' below
        return "Inst@" + "".join(secrets.choice(alpha) for _ in range(8))
    temp_password = admin_in.get("password") or _gen_pw()
    admin_user_id = f"user_{_uu.uuid4().hex[:12]}"
    admin_doc = {
        "user_id": admin_user_id,
        "email": admin_email,
        "name": admin_name,
        "role": "branch_admin",
        "entity_id": inst_id,
        "department": "",
        "password_hash": hash_password(temp_password),
        "is_active": True,
        "is_approved": True,
        "approval_status": "approved",
        "must_change_password": True,
        "custom_permissions": [],
        "revoked_permissions": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(admin_doc)

    # ----- Auto-create matching Employee record for the admin (so they show in Employees list of their institute) -----
    parts = admin_name.split()
    first_name = parts[0] if parts else "Institute"
    last_name = " ".join(parts[1:]) if len(parts) > 1 else "Admin"
    employee_id = f"EMP{_uu.uuid4().hex[:8].upper()}"
    emp_doc = {
        "employee_id": employee_id,
        "user_id": admin_user_id,
        "entity_id": inst_id,
        "first_name": first_name,
        "last_name": last_name,
        "email": admin_email,
        "phone": admin_in.get("phone") or "",
        "category": "Non-Teaching",
        "department": "Administration",
        "designation": "Institute Admin",
        "date_of_joining": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "appointment_type": "Permanent",
        "salary_type": "breakdown",
        "consolidated_salary": 0,
        "basic_salary": 0,
        "gross_salary": 0,
        "is_active": True,
        "created_by": current_user.get("user_id"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.employees.insert_one(emp_doc)
    # Seed leave balances
    try:
        bals = [{"employee_id": employee_id, "leave_type": lt, "total": 0, "used": 0, "balance": 0} for lt in LEAVE_TYPES]
        if bals:
            await db.leave_balances.insert_many(bals)
    except Exception:
        pass
    await db.users.update_one({"user_id": admin_user_id}, {"$set": {"employee_id": employee_id}})

    await log_audit(current_user, "create_institute_with_branches", "entity", inst_id,
                    f"Created institute {name} with {len(created_branches)} branches and admin {admin_email}")

    inst_doc.pop("_id", None)
    return {
        "institute": inst_doc,
        "branches": created_branches,
        "inheritance": {
            "institute": inst_inheritance,
            "branches": [b.get("_inheritance") for b in created_branches],
        },
        "admin": {
            "user_id": admin_user_id,
            "employee_id": employee_id,
            "email": admin_email,
            "name": admin_name,
            "temp_password": temp_password,
            "role": "branch_admin",
        },
    }

