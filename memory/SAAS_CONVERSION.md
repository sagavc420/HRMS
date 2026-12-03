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

## Phase 3 DONE (2026-12-03) — tenant routing + login works
- Frontend restructured: `/` = public directory (TenantDirectory), `/platform` = console, `/{slug}/*` = tenant workspace via `<BrowserRouter basename={'/'+slug}>` (no internal links changed).
- `TenantGate` validates the slug against /api/public/tenants/{slug}; unknown slug → "Workspace not found" page.
- `lib/entityContext.js` interceptor now also injects `X-Tenant-Slug` on /api/* (except /api/platform,/api/public). Slug set at bootstrap in index.js + App.js.
- Hard `window.location.href='/x'` redirects in Dashboard.js (9) + FaceAttendance.js (1) wrapped with `tenantHref()` (lib/nav.js) so they stay inside the slug.
- Backend hardened (tenant_runtime.py): an explicitly-named but unknown tenant binds a `__void_tenant__` DB — never falls back to SGI.
- VERIFIED on preview: directory lists Demo+SGI; `/demo` login (admin@demo.com/Demo@12345) → blank dashboard 0 employees; `/sgi` login → real 161 employees. Isolation intact.

## STILL TODO
- Phase 4 branding polish: the tenant workspace sidebar/header still shows hardcoded "SGI HRMS" + SGI logo for ALL tenants. Apply each tenant's name/logo/colour (available via TenantContext / useTenant) in Layout + Login. Generate per-tenant landing page.
- Recruitment public apply link `/apply/:jobCode` and onboarding `/onboarding/:token` are now under `/{slug}` — the backend-generated links must include the slug. OAuth callback path also slug-scoped.
- Old SGI deep links (/dashboard etc.) now resolve as unknown tenants → "workspace not found". SGI is at /sgi.
- Not deployed. Backup + deploy later.

## Fix 2026-12-03 — reload loop + old login (stale PWA cache)
- Symptom: returning browsers auto-reloaded every ~1s (couldn't type) and showed the OLD login instead of the new directory.
- Cause: stale service worker (sgi-hrms-v3) served the old cached app shell; serviceWorkerRegistration reloaded on EVERY controllerchange with no first-install guard → loop. Clean browsers (no cache) were unaffected (verified).
- Fix: bumped public/sw.js VERSION v3→v4 (activate purges all non-v4 caches → old shell/bundle cleared, fresh app loads). Guarded the controllerchange reload in serviceWorkerRegistration.js: only reload on a genuine update (controller existed at load) AND at most once per session (sessionStorage 'sw-reloaded'). Cannot loop.
- Verified fresh: / = directory (2 cards), no reload over 4s, typing persists on /demo login.
- User recovery if still looping: close tab & reopen once (self-heals via v4), or one hard refresh.
