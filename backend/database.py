from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
from pathlib import Path
import os
import logging
import contextvars

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(
    mongo_url,
    maxPoolSize=200,
    minPoolSize=10,
    maxIdleTimeMS=30000,
    connectTimeoutMS=5000,
    serverSelectionTimeoutMS=5000,
)

# ── Multi-tenant database resolution ─────────────────────────────────────────
# Each tenant has its OWN database. The existing SGI database (DB_NAME) is
# Tenant #1 and stays exactly as-is — nothing in it is copied or rewritten.
# A dedicated control-plane database holds the tenant registry and the
# platform-admin (Pro Super Admin) accounts.
#
# `db` below is a context-aware proxy: inside a request it resolves to that
# request's tenant database (bound by the tenant-resolver middleware). When no
# tenant is bound (background jobs, startup, or a plain request with no tenant
# context) it falls back to the default SGI database, so every existing
# single-tenant code path keeps working with no change.

DEFAULT_DB_NAME = os.environ['DB_NAME']
CONTROL_DB_NAME = os.environ.get('CONTROL_DB_NAME', f"{DEFAULT_DB_NAME}_control")
SGI_TENANT_ID = "tenant_sgi"

default_db = client[DEFAULT_DB_NAME]
control_db = client[CONTROL_DB_NAME]

_ctx = contextvars.ContextVar("tenant_ctx", default=None)


def set_tenant(db_obj, tenant_id, status="active"):
    """Bind the current request/task to a tenant. Returns a reset token."""
    return _ctx.set({"db": db_obj, "tenant_id": tenant_id, "status": status})


def reset_tenant(token):
    try:
        _ctx.reset(token)
    except Exception:
        pass


def current_db():
    c = _ctx.get()
    return c["db"] if c else default_db


def current_tenant_id():
    c = _ctx.get()
    return c["tenant_id"] if c else SGI_TENANT_ID


def current_tenant_status():
    c = _ctx.get()
    return c["status"] if c else "active"


def db_for_name(name):
    return client[name]


class _DBProxy:
    """Delegates every attribute / item access to the current tenant database."""
    def __getattr__(self, name):
        return getattr(current_db(), name)

    def __getitem__(self, name):
        return current_db()[name]

    def __repr__(self):
        try:
            return f"<TenantDBProxy -> {current_db().name}>"
        except Exception:
            return "<TenantDBProxy>"


db = _DBProxy()


# ── Tenant registry cache (used by the resolver middleware, every request) ────
_tenant_cache = {}


async def resolve_tenant_record(tenant_id=None, slug=None):
    """Look up a tenant by id or slug from the control plane, with caching."""
    key = ("id", tenant_id) if tenant_id else ("slug", slug)
    if key in _tenant_cache:
        return _tenant_cache[key]
    q = {"tenant_id": tenant_id} if tenant_id else {"slug": slug}
    doc = await control_db.tenants.find_one(
        q, {"_id": 0, "tenant_id": 1, "slug": 1, "db_name": 1, "status": 1})
    _tenant_cache[key] = doc
    return doc


def clear_tenant_cache():
    _tenant_cache.clear()


async def ensure_indexes(target_db=None):
    """Create database indexes for performance. Runs against `target_db` when
    given (used when provisioning a brand-new tenant database) or the default
    SGI database otherwise."""
    d = target_db if target_db is not None else default_db
    await d.users.create_index("email", unique=True, background=True)
    await d.users.create_index("user_id", unique=True, background=True)
    await d.employees.create_index("email", background=True)
    await d.employees.create_index("employee_id", unique=True, background=True)
    await d.employees.create_index("entity_id", background=True)
    await d.attendance.create_index([("employee_id", 1), ("date", 1)], background=True)
    # One attendance row per employee per day. Without this, two truly-simultaneous
    # check-in taps could both pass the "already checked in?" read and insert twice.
    try:
        await d.attendance.create_index([("employee_id", 1), ("date", 1)],
                                        unique=True, name="uniq_employee_date", background=True)
    except Exception as e:
        logging.getLogger(__name__).warning(
            f"Could not create the unique attendance index (existing duplicate rows?): {e}. "
            f"Run Attendance -> Face ID -> 'Fix duplicate attendance' and it will be created automatically.")
    await d.attendance.create_index("date", background=True)
    await d.leave_requests.create_index("employee_id", background=True)
    await d.leave_requests.create_index("status", background=True)
    await d.geofence_configs.create_index("entity_id", unique=True, background=True)
    await d.audit_logs.create_index("created_at", background=True)
    await d.face_registrations.create_index("employee_id", background=True)
    await d.face_registrations.create_index([("employee_id", 1), ("status", 1)], background=True)
    await d.face_registrations.create_index([("employee_id", 1), ("status", 1), ("created_at", -1)], background=True)
    # serves the descriptor-cache rebuild (all approved registrations, oldest first)
    await d.face_registrations.create_index([("status", 1), ("created_at", 1)], background=True)
