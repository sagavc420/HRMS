from fastapi import APIRouter, Depends, HTTPException
from typing import Optional
from datetime import datetime, timezone
import logging

from database import db
from auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/audit-logs")
async def get_audit_logs(
    page: int = 1,
    limit: int = 50,
    user_id: Optional[str] = None,
    user_email: Optional[str] = None,
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Paginated, filterable audit log. Super Admin / Admin / HR only."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Access denied")

    query = {}

    # Scope: non-super-admin HR sees only their entity
    if current_user.get("role") not in ("super_admin", "admin"):
        query["entity_id"] = current_user.get("entity_id")
    elif entity_id:
        query["entity_id"] = entity_id

    if user_id:
        query["user_id"] = user_id
    if user_email:
        query["user_email"] = {"$regex": user_email, "$options": "i"}
    if action:
        query["action"] = action
    if resource_type:
        query["resource_type"] = resource_type
    if date_from:
        query.setdefault("timestamp", {})["$gte"] = date_from
    if date_to:
        query.setdefault("timestamp", {})["$lte"] = date_to + "T23:59:59"
    if search:
        query["$or"] = [
            {"details": {"$regex": search, "$options": "i"}},
            {"user_email": {"$regex": search, "$options": "i"}},
            {"resource_id": {"$regex": search, "$options": "i"}},
        ]

    total = await db.audit_logs.count_documents(query)
    skip = (page - 1) * limit
    logs = (
        await db.audit_logs.find(query, {"_id": 0})
        .sort("timestamp", -1)
        .skip(skip)
        .limit(limit)
        .to_list(limit)
    )

    return {
        "logs": logs,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit,
    }


@router.get("/audit-logs/stats")
async def get_audit_stats(
    entity_id: Optional[str] = None,
    days: int = 7,
    current_user: dict = Depends(get_current_user),
):
    """Summary stats for the audit dashboard."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Access denied")

    from datetime import timedelta

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    query = {"timestamp": {"$gte": cutoff}}

    if current_user.get("role") not in ("super_admin", "admin"):
        query["entity_id"] = current_user.get("entity_id")
    elif entity_id:
        query["entity_id"] = entity_id

    total = await db.audit_logs.count_documents(query)

    # Action breakdown
    pipeline = [
        {"$match": query},
        {"$group": {"_id": "$action", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
        {"$limit": 15},
    ]
    action_counts = await db.audit_logs.aggregate(pipeline).to_list(15)

    # Resource type breakdown
    pipeline2 = [
        {"$match": query},
        {"$group": {"_id": "$resource_type", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
    ]
    resource_counts = await db.audit_logs.aggregate(pipeline2).to_list(20)

    # Top active users
    pipeline3 = [
        {"$match": query},
        {"$group": {"_id": {"user_id": "$user_id", "email": "$user_email", "role": "$user_role"}, "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
        {"$limit": 10},
    ]
    top_users = await db.audit_logs.aggregate(pipeline3).to_list(10)

    # Daily activity (last N days)
    pipeline4 = [
        {"$match": query},
        {"$addFields": {"day": {"$substr": ["$timestamp", 0, 10]}}},
        {"$group": {"_id": "$day", "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]
    daily = await db.audit_logs.aggregate(pipeline4).to_list(days + 1)

    return {
        "total_actions": total,
        "period_days": days,
        "action_breakdown": [{"action": a["_id"], "count": a["count"]} for a in action_counts],
        "resource_breakdown": [{"resource": r["_id"], "count": r["count"]} for r in resource_counts],
        "top_users": [
            {"user_id": u["_id"]["user_id"], "email": u["_id"]["email"], "role": u["_id"]["role"], "count": u["count"]}
            for u in top_users
        ],
        "daily_activity": [{"date": d["_id"], "count": d["count"]} for d in daily],
    }


@router.get("/audit-logs/actions")
async def get_distinct_actions(current_user: dict = Depends(get_current_user)):
    """Return distinct action types for filter dropdowns."""
    if current_user.get("role") not in ("super_admin", "admin", "hr"):
        raise HTTPException(status_code=403, detail="Access denied")
    actions = await db.audit_logs.distinct("action")
    resource_types = await db.audit_logs.distinct("resource_type")
    return {"actions": sorted(actions), "resource_types": sorted(resource_types)}
