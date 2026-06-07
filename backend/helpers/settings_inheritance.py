"""Settings inheritance helper.

When a child entity (institute or branch) is created, copy a curated set of
configuration documents from the nearest configured ancestor so the new branch
starts with sensible defaults. Each copy is a snapshot — editing the child's
settings later does not affect the parent.

Inherited collections:
- leave_policies          (collection)  : keyed by policy_id, scoped by entity_id
- approval_hierarchies    (collection)  : keyed by hierarchy_id, scoped by entity_id
- geofence_configs        (collection)  : keyed by entity_id (one doc per entity)
                                           — includes work_start_time, grace_period, radius etc.

Returns a summary dict so callers can surface what was inherited.
"""

import uuid as _uu
from datetime import datetime, timezone
from typing import Dict, List, Optional

from database import db


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _find_source_entity_id(child_doc: dict) -> Optional[str]:
    """Walk ancestors chain (closest first) and return the first ancestor that
    has at least one inheritable settings doc."""
    ancestors: List[str] = list(reversed(child_doc.get("ancestors") or []))
    if child_doc.get("parent_entity_id") and (not ancestors or ancestors[0] != child_doc["parent_entity_id"]):
        ancestors = [child_doc["parent_entity_id"]] + ancestors
    for anc_id in ancestors:
        has_policy = await db.leave_policies.find_one({"entity_id": anc_id, "is_active": {"$ne": False}}, {"_id": 0, "policy_id": 1})
        has_hier = await db.approval_hierarchies.find_one({"entity_id": anc_id}, {"_id": 0, "hierarchy_id": 1})
        has_geo = await db.geofence_configs.find_one({"entity_id": anc_id}, {"_id": 0, "entity_id": 1})
        if has_policy or has_hier or has_geo:
            return anc_id
    return None


async def inherit_settings_for_entity(child_entity: dict, created_by: Optional[str] = None) -> Dict:
    """Copy leave_policies, approval_hierarchies and geofence_configs from the
    nearest ancestor that has them. Idempotent: skips a collection if the child
    already has entries (so re-running won't duplicate)."""
    summary: Dict = {"source_entity_id": None, "leave_policies": 0, "approval_hierarchies": 0, "geofence_config": False}
    if not child_entity or not child_entity.get("entity_id"):
        return summary
    child_id = child_entity["entity_id"]

    source_id = await _find_source_entity_id(child_entity)
    if not source_id:
        return summary
    summary["source_entity_id"] = source_id

    # 1) Leave Policies — copy every active policy
    existing_policy = await db.leave_policies.find_one({"entity_id": child_id, "is_active": {"$ne": False}}, {"_id": 0})
    if not existing_policy:
        src_policies = await db.leave_policies.find({"entity_id": source_id, "is_active": {"$ne": False}}, {"_id": 0}).to_list(100)
        new_policies = []
        for p in src_policies:
            np = {k: v for k, v in p.items() if k != "_id"}
            np["policy_id"] = f"policy_{_uu.uuid4().hex[:10]}"
            np["entity_id"] = child_id
            np["inherited_from"] = source_id
            np["created_at"] = _now_iso()
            if created_by:
                np["created_by"] = created_by
            new_policies.append(np)
        if new_policies:
            await db.leave_policies.insert_many(new_policies)
            summary["leave_policies"] = len(new_policies)

    # 2) Approval Hierarchies
    existing_hier = await db.approval_hierarchies.find_one({"entity_id": child_id}, {"_id": 0})
    if not existing_hier:
        src_hiers = await db.approval_hierarchies.find({"entity_id": source_id}, {"_id": 0}).to_list(50)
        new_hiers = []
        for h in src_hiers:
            nh = {k: v for k, v in h.items() if k != "_id"}
            nh["hierarchy_id"] = f"hier_{_uu.uuid4().hex[:10]}"
            nh["entity_id"] = child_id
            nh["inherited_from"] = source_id
            nh["created_at"] = _now_iso()
            new_hiers.append(nh)
        if new_hiers:
            await db.approval_hierarchies.insert_many(new_hiers)
            summary["approval_hierarchies"] = len(new_hiers)

    # 3) Geofence Config (one doc per entity)
    existing_geo = await db.geofence_configs.find_one({"entity_id": child_id}, {"_id": 0})
    if not existing_geo:
        src_geo = await db.geofence_configs.find_one({"entity_id": source_id}, {"_id": 0})
        if src_geo:
            ng = {k: v for k, v in src_geo.items() if k != "_id"}
            ng["entity_id"] = child_id
            ng["inherited_from"] = source_id
            ng["created_at"] = _now_iso()
            await db.geofence_configs.insert_one(ng)
            summary["geofence_config"] = True

    return summary
