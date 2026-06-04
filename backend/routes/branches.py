"""Multi-branch hierarchy: tree endpoint, descendant resolution, consolidated dashboard."""

from fastapi import APIRouter, HTTPException, Depends, Request, Query
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone

from auth import get_current_user
from helpers.audit import log_audit
from database import db

router = APIRouter()


async def _get_descendant_ids(root_entity_id: str) -> List[str]:
    """Return [root + all descendant entity_ids] using the pre-computed `ancestors` field."""
    descendants = await db.entities.find(
        {"$or": [{"entity_id": root_entity_id}, {"ancestors": root_entity_id}]},
        {"_id": 0, "entity_id": 1}
    ).to_list(2000)
    return [d["entity_id"] for d in descendants]


@router.get("/branches/tree")
async def get_entity_tree(current_user: dict = Depends(get_current_user)):
    """Return the entity hierarchy as a nested tree."""
    if current_user.get("role") not in ("super_admin", "admin", "hr", "branch_admin"):
        raise HTTPException(status_code=403, detail="Not authorized")
    all_entities = await db.entities.find({"is_active": {"$ne": False}}, {"_id": 0}).to_list(2000)
    by_id = {e["entity_id"]: {**e, "children": []} for e in all_entities}
    roots: List[Dict] = []
    for e in by_id.values():
        parent = e.get("parent_entity_id")
        if parent and parent in by_id:
            by_id[parent]["children"].append(e)
        else:
            roots.append(e)
    # Sort children alphabetically at every level
    def _sort(node):
        node["children"].sort(key=lambda x: (x.get("level", 0), x.get("name", "")))
        for c in node["children"]:
            _sort(c)
    for r in roots:
        _sort(r)
    return {"roots": sorted(roots, key=lambda x: x.get("name", ""))}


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
    plus per-branch breakdown for drill-down. Used by the Trust-level dashboard."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="HR / Admin / Super Admin only")

    if entity_id:
        in_scope = await _get_descendant_ids(entity_id)
    else:
        # All entities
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
    breakdown.sort(key=lambda x: (-x["employees"], x["name"] or ""))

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
