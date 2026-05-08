from database import db
from datetime import datetime, timezone
import uuid
import logging

logger = logging.getLogger(__name__)


async def log_audit(
    user: dict,
    action: str,
    resource_type: str,
    resource_id: str = None,
    details: str = None,
    metadata: dict = None
):
    """Log a user action to the audit trail. Fire-and-forget — never raises."""
    try:
        entry = {
            "audit_id": f"audit_{uuid.uuid4().hex[:12]}",
            "user_id": user.get("user_id", "system"),
            "user_email": user.get("email", ""),
            "user_role": user.get("role", ""),
            "entity_id": user.get("entity_id"),
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "details": details,
            "metadata": metadata or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        await db.audit_logs.insert_one(entry)
    except Exception as e:
        logger.warning(f"Audit log failed: {e}")
