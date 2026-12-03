# SaaS / Multi-tenant conversion — progress

Owner decisions (locked 2026-12-03):
- Tenant access: path-based — yoursite.com/{slug}
- Public landing (tenant directory) becomes the MAIN page on the current link; SGI becomes a listed tenant
- Public page lists only tenants marked "show publicly"
- Data isolation: separate database per tenant; SGI's existing DB stays as Tenant #1 (untouched)
- Platform owner (Pro Super Admin): admin@vidyahr.com

## Architecture
- Control-plane DB: `{DB_NAME}_control` (env `CONTROL_DB_NAME` overrides). Collections: `tenants`, `platform_admins`.
- One DB per tenant. SGI (tenant_id `tenant_sgi`, slug `sgi`) points at existing `DB_NAME` — never copied/rewritten.
- `database.py`: `db` is now a context-var proxy (`_DBProxy`) → resolves to the request's tenant DB, DEFAULTS to SGI DB when no tenant bound (so all existing code is unchanged). Helpers: set_tenant/reset_tenant/current_db/current_tenant_id/current_tenant_status/db_for_name/resolve_tenant_record/clear_tenant_cache/ensure_indexes(target_db).
- `tenant_runtime.py`: pure-ASGI `TenantResolverMiddleware` (must be plain ASGI so the ContextVar propagates). Resolves tenant for /api/* (not /api/platform, /api/public) from JWT `tenant_id` claim (authoritative) else `X-Tenant-Slug`/`X-Tenant-Id` header. Added outermost in server.py.
- JWT now carries `tenant_id` (auth.create_token + login). get_current_user + login reject suspended/paused workspaces.
- `routes/platform.py`: platform login + get_platform_admin (separate `is_platform` JWT), tenant CRUD, provisioning (new DB + indexes + tenant super admin), status (active/suspend/pause), soft delete, public directory endpoints. `bootstrap_control_plane()` runs at startup (registers SGI, seeds platform owner).
- Frontend `/platform` → `PlatformConsole.js` (self-contained, token key `vidyahr-platform-token`). Not inside tenant app.

## DONE (Phase 1 + Phase 2 backend + Platform Console UI) — tested on preview
- SGI fully unaffected: login unchanged, 161 employees intact, cannot be suspended/deleted.
- Tenant isolation verified: new tenant sees 0 of SGI's data; forged X-Tenant-Slug can't cross (JWT wins).
- Suspend blocks login with message; provisioning creates blank HRMS + its own super admin; one-time creds shown.
- Platform console: login, list, create (with branding/slug/show_public), edit, pause/suspend/activate, soft delete.

## TODO (next phases)
- Phase 3/4 FRONTEND restructure (the visible switch, do carefully, SGI access changes):
  - `/` → public tenant directory (cards: name + logo + tagline → click → /{slug}).
  - `/{slug}/*` → that tenant's HRMS workspace (login + app). Current app routes move under the slug.
  - Inject `X-Tenant-Slug` header on ALL /api calls based on the URL slug (global fetch wrapper) — needed for tenant login (pre-JWT).
  - Apply tenant branding (logo/name/colour) in the tenant login + workspace header; generate each tenant's own landing page.
  - Internal navigation currently uses absolute paths (/dashboard …) — must become slug-aware (basename or prefix).
- Phase 5: more isolation tests (background jobs are SGI-only today), per-tenant daily jobs if needed.
- Phase 6: backup + deploy. NOTE: new tenant DBs are created on the same Mongo cluster via the same MONGO_URL.

## Risks / notes
- Background `daily_jobs_loop` uses the proxy with no tenant context → runs against SGI only. Fine for now; multi-tenant scheduling is future work.
- Mongo user must be able to create new databases on the cluster (worked in preview).
