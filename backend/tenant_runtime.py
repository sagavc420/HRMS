"""Pure-ASGI middleware that binds each request to the right tenant database.

It must be a plain ASGI middleware (not Starlette's BaseHTTPMiddleware) so the
ContextVar set here propagates into the route handler — BaseHTTPMiddleware runs
the endpoint in a separate task and would lose it.

Resolution order for a tenant (/api/*) request:
  1. the `tenant_id` claim inside the Bearer JWT (authoritative for logged-in
     users — a user of tenant A cannot reach tenant B by faking a header);
  2. the `X-Tenant-Slug` / `X-Tenant-Id` header (used by the unauthenticated
     tenant login / branding calls).
If nothing resolves, no tenant is bound and the app falls back to the default
SGI database — i.e. exactly today's behaviour.

/api/platform/* and /api/public/* are never tenant-bound: they talk to the
control plane directly.
"""
import jwt

from config import JWT_SECRET, JWT_ALGORITHM
from database import db_for_name, set_tenant, reset_tenant, resolve_tenant_record


def _header(scope, name):
    nb = name.lower().encode()
    for k, v in scope.get("headers", []):
        if k.lower() == nb:
            try:
                return v.decode()
            except Exception:
                return None
    return None


async def _resolve(scope):
    """Returns (requested, record). `requested` is True when the request explicitly
    names a tenant (JWT claim or header) even if it does not resolve — so we never
    fall back to SGI for an explicitly-named-but-unknown tenant."""
    auth = _header(scope, "authorization")
    if auth and auth[:7].lower() == "bearer ":
        try:
            payload = jwt.decode(auth[7:], JWT_SECRET, algorithms=[JWT_ALGORITHM],
                                 options={"verify_exp": False})
            tid = payload.get("tenant_id")
            if tid:
                return True, await resolve_tenant_record(tenant_id=tid)
        except Exception:
            pass
    slug = _header(scope, "x-tenant-slug") or _header(scope, "x-tenant-id")
    if slug:
        return True, await resolve_tenant_record(slug=slug)
    return False, None


class TenantResolverMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "") or ""
        token = None
        if path.startswith("/api/") and not path.startswith("/api/platform") \
                and not path.startswith("/api/public"):
            try:
                requested, rec = await _resolve(scope)
            except Exception:
                requested, rec = False, None
            if requested:
                if rec and rec.get("db_name"):
                    # Bind the tenant's own DB even when suspended/paused so a blocked
                    # tenant can never leak into SGI; login / get_current_user enforce
                    # the suspended-state rejection (with proper CORS headers).
                    token = set_tenant(db_for_name(rec["db_name"]), rec["tenant_id"],
                                       rec.get("status", "active"))
                else:
                    # Named an unknown tenant → bind a void DB so it can never read SGI.
                    token = set_tenant(db_for_name("__void_tenant__"), "__void__", "active")
        try:
            await self.app(scope, receive, send)
        finally:
            if token is not None:
                reset_tenant(token)
