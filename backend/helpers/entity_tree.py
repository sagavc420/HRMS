"""Shared helpers for entity hierarchy traversal."""
from typing import List
from database import db


async def get_descendant_entity_ids(root_entity_id: str) -> List[str]:
    """Return [root + all descendant entity_ids] using the pre-computed `ancestors` field."""
    if not root_entity_id:
        return []
    rows = await db.entities.find(
        {"$or": [{"entity_id": root_entity_id}, {"ancestors": root_entity_id}]},
        {"_id": 0, "entity_id": 1}
    ).to_list(2000)
    return [r["entity_id"] for r in rows]


async def expand_entity_scope(entity_id: str, include_descendants: bool) -> List[str]:
    """Convenience: return [entity_id] or full descendant list based on the flag."""
    if not entity_id:
        return []
    if not include_descendants:
        return [entity_id]
    return await get_descendant_entity_ids(entity_id)
