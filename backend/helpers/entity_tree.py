"""Shared helpers for entity hierarchy traversal."""
from typing import List, Optional
from database import db


async def get_descendant_entity_ids(root_entity_id: str, exclude_independent: bool = True) -> List[str]:
    """Return [root + all descendant entity_ids] using the pre-computed `ancestors` field.

    When `exclude_independent` is True (the default for roll-ups), any descendant marked
    `independent_unit=True` — a separate institute such as SG ITI that merely sits under the
    trust/parent — is NOT rolled up into the ancestor's lists. Such a unit appears only when it
    is selected directly (then it IS the root and is always included with its own sub-tree).
    This keeps ITI staff out of the SGI attendance/payroll views while still letting a real
    sub-wing (e.g. CSE Diploma) roll up into its parent institute."""
    if not root_entity_id:
        return []
    rows = await db.entities.find(
        {"$or": [{"entity_id": root_entity_id}, {"ancestors": root_entity_id}]},
        {"_id": 0, "entity_id": 1, "ancestors": 1, "independent_unit": 1}
    ).to_list(2000)
    if not exclude_independent:
        return [r["entity_id"] for r in rows]
    independent_roots = {r["entity_id"] for r in rows
                         if r["entity_id"] != root_entity_id and r.get("independent_unit")}
    out = []
    for r in rows:
        eid = r["entity_id"]
        if eid == root_entity_id:
            out.append(eid)
            continue
        if eid in independent_roots:
            continue
        if independent_roots & set(r.get("ancestors") or []):
            continue
        out.append(eid)
    return out


async def get_user_entity_scope(user: dict) -> List[str]:
    """Every entity a user may act on: their primary institute + each additionally
    assigned institute (`extra_entity_ids`), each expanded to include descendants.
    Used so one HR login can cover multiple institutes (e.g. SGI + SG Industrial Institute)."""
    roots = []
    primary = user.get("entity_id")
    if primary:
        roots.append(primary)
    for e in (user.get("extra_entity_ids") or []):
        if e and e not in roots:
            roots.append(e)
    scope: List[str] = []
    for r in roots:
        for eid in await get_descendant_entity_ids(r):
            if eid not in scope:
                scope.append(eid)
    return scope


async def get_ancestor_chain(entity_id: str) -> List[str]:
    """Return [entity_id, parent, grandparent, ..., root] for the given entity.
    Used e.g. by geofence lookup to fall back up the tree when a sub-entity has no config.
    """
    if not entity_id:
        return []
    ent = await db.entities.find_one({"entity_id": entity_id}, {"_id": 0, "entity_id": 1, "ancestors": 1})
    if not ent:
        return [entity_id]
    # `ancestors` is oldest→newest ([root, ..., parent]); we want [self, parent, ..., root]
    chain = [entity_id]
    ancestors = ent.get("ancestors") or []
    chain.extend(reversed(ancestors))
    return chain


async def expand_entity_scope(entity_id: str, include_descendants: bool) -> List[str]:
    """Convenience: return [entity_id] or full descendant list based on the flag."""
    if not entity_id:
        return []
    if not include_descendants:
        return [entity_id]
    return await get_descendant_entity_ids(entity_id)


async def find_effective_geofence(entity_id: Optional[str]) -> Optional[dict]:
    """Look up geofence for the entity — falling back up the ancestor chain if
    the immediate entity has no config. Returns the first (self→root) match, or None.

    This fixes the "distance not matched" issue when specific staff are mapped
    to sub-entities (e.g. CSE Diploma) whose parent institute has the geofence
    but the sub-entity does not."""
    if not entity_id:
        return None
    chain = await get_ancestor_chain(entity_id)
    for eid in chain:
        gf = await db.geofence_configs.find_one({"entity_id": eid}, {"_id": 0})
        if gf:
            # Annotate which entity actually supplied the config (debug/audit help)
            gf["_resolved_from_entity_id"] = eid
            return gf
    return None

