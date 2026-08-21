# SaaS Conversion Blueprint — Multi-Tenant HRMS

> **READ THIS FIRST (for the agent working in the NEW app)**
> This document is the blueprint for turning this HRMS codebase into a multi-tenant SaaS product.
> It was written in the ORIGINAL single-tenant app (SGI production) purely as a handoff.
> **Nothing in this document should ever be implemented in the original app.** The original app
> runs live payroll for Sanjay Ghodawat Institute and holds sensitive data (Aadhaar, PAN, salary,
> face descriptors). All work described here happens in the NEW app only.
>
> Owner's decision: **separate database per customer (tenant)** — strongest isolation.

---

## 1. What already exists (and what stays)

The codebase is a complete HRMS: FastAPI (32 routers) + React (Shadcn/Tailwind, PWA) + MongoDB (Motor).
Modules: employees, recruitment/ATS, attendance (face + GPS geofence), leaves, payroll (SGI manual-sheet
format), compliance, performance & appraisal, L&D, reports, notices, documents, service book,
salary revisions, data integrity, audit, backup, notifications.

**Important:** there is ALREADY a multi-level entity hierarchy inside the app —
`Trust → Institute → Branch → Sub-entity` (`entities` collection, `ancestors[]`, `level`,
`helpers/entity_tree.py`, `include_descendants=true` on list endpoints).

> Do NOT confuse this with tenancy. The entity tree is **inside one customer**.
> A tenant = one paying customer (a trust / college group). Their internal institutes and
> branches keep using the existing entity tree untouched.

---

## 2. Target architecture

```
                      ┌───────────────────────────┐
   platform owner ───▶ │  CONTROL PLANE DB         │  hrms_control
                      │  tenants, plans,          │
                      │  subscriptions, invoices, │
                      │  platform_users,          │
                      │  provisioning_jobs,       │
                      │  platform_audit           │
                      └───────────┬───────────────┘
                                  │  resolves tenant → db name
        acme.yourhrms.com ────────┼────────▶ tenant_acme    (full HRMS schema)
        stjohns.yourhrms.com ─────┼────────▶ tenant_stjohns (full HRMS schema)
        sgi.yourhrms.com ─────────┴────────▶ tenant_sgi     (full HRMS schema)
```

- **One MongoDB cluster, one `AsyncIOMotorClient`, N databases.** `client["tenant_acme"]` is cheap —
  no extra connections per tenant. Connection pool stays shared.
- Every existing collection (`employees`, `attendance`, `leave_requests`, `payroll`, `users`, …)
  lives **unchanged** inside each tenant database. **No `tenant_id` field is added anywhere** —
  that is the whole point of db-per-tenant, and it means existing queries stay correct by construction.
- Control-plane data (who the customer is, what they pay) never mixes with tenant data.

---

## 3. The one hard problem: `from database import db`

`backend/database.py` exposes a module-level `db = client[os.environ['DB_NAME']]`, and
**38 files import it directly** (`grep -rn "from database import" backend/`). Rewriting 38 files
(and ~3,000 `db.xxx` call sites) to thread a db handle through every function is weeks of risky work.

### Recommended solution — request-scoped DB proxy (zero changes to route files)

```python
# backend/database.py  (NEW APP ONLY)
from contextvars import ContextVar
from motor.motor_asyncio import AsyncIOMotorClient

client = AsyncIOMotorClient(os.environ['MONGO_URL'], maxPoolSize=200, ...)
control_db = client[os.environ['CONTROL_DB_NAME']]        # hrms_control

_current_db_name: ContextVar[str] = ContextVar("current_db_name")

class TenantDB:
    """Proxy that resolves to the calling request's tenant database."""
    def __getattr__(self, name):
        return client[_current_db_name.get()][name]       # db.employees -> collection
    def __getitem__(self, name):
        return client[_current_db_name.get()][name]

db = TenantDB()          # every existing `from database import db` keeps working unchanged

def set_current_tenant_db(db_name: str): _current_db_name.set(db_name)
```

- A **middleware** resolves the tenant on every request and calls `set_current_tenant_db(...)`.
  ContextVars are per-task, so concurrent requests for different tenants never leak.
- Background jobs (`routes/notifications.py::daily_jobs_loop`) must **loop over active tenants** and
  set the contextvar per iteration. This is the single most common source of cross-tenant bugs — write
  a test for it.
- `ensure_indexes()` becomes `ensure_indexes(db_name)` and runs at tenant provisioning time
  (and lazily, once per process, per tenant, guarded by an in-memory set).

**Step 0 of the project is this refactor + an isolation test.** Do not build any feature before it passes.

---

## 4. Tenant resolution & auth

Resolution order in the middleware:
1. `Host` header subdomain (`acme.yourhrms.com` → slug `acme`) — primary, production.
2. Custom domain lookup in `tenants.custom_domain` (for customers with their own domain).
3. `X-Tenant-Slug` header — for local dev / the preview environment / API clients.
4. Control-plane routes (`/api/platform/*`) and truly public routes (health, tenant signup)
   bypass tenant resolution.

Unknown / suspended / trial-expired tenant → **402/403 with a clear message**, never a 500.

**JWT must be tenant-bound.** Add `tenant_id` (and `db` name) to the token payload and verify on every
request that the token's tenant matches the resolved tenant. A token minted for `acme` must be
rejected on `stjohns` even if the user id happens to exist there. Add this as an explicit test.
Keep the existing `role` / `custom_permissions` model as-is inside a tenant.

Auth work must go through the integration expert (JWT / Google OAuth) — do not hand-roll it.

---

## 5. Control plane

### Collections (`hrms_control`)
| Collection | Purpose |
|---|---|
| `tenants` | `tenant_id, slug, name, db_name, status(trial/active/suspended/cancelled), plan_id, custom_domain, branding{logo_url,primary_color,short_name}, locale{timezone,currency,date_format}, limits{max_employees,max_institutes}, trial_ends_at, created_at, owner_email` |
| `plans` | `plan_id, name, price_per_employee_month, flat_price, included_employees, features[], is_public` |
| `subscriptions` | `tenant_id, plan_id, status, current_period_end, provider(stripe/razorpay), provider_ref, seats` |
| `invoices` | billing history, `amount, currency, status, hosted_url, period` |
| `platform_users` | the SaaS operator's own staff (owner / support / billing roles) — **separate from tenant users** |
| `provisioning_jobs` | async tenant creation/teardown with `status, steps[], error` for retry & visibility |
| `platform_audit` | every platform action, especially impersonation |
| `usage_snapshots` | daily per-tenant employee count / storage / API calls → drives metered billing & limits |

### Platform console (new React area, `/platform/*`, platform_users only)
Tenant list + search, tenant detail (usage, plan, invoices, activity), create/suspend/resume/delete
tenant, plan management, MRR / churn / active-tenant dashboard, provisioning job monitor,
**impersonate tenant admin** (time-boxed, always written to `platform_audit`, banner visible in-app).

---

## 6. Tenant provisioning (the product's core flow)

`POST /api/platform/tenants` (platform) and `POST /api/public/signup` (self-serve trial) both run:

1. Validate slug (DNS-safe, reserved-word blocklist: `www, api, admin, app, platform, static`).
2. Insert `tenants` doc with `status=provisioning`, `db_name = f"tenant_{slug}"`.
3. Create the database + run `ensure_indexes(db_name)`.
4. **Seed defaults** into the new tenant db (write `backend/seeds/tenant_seed.py`):
   - `DEFAULT_ROLES` + permission catalog (from `config.py`)
   - built-in leave types + a default leave policy
   - one root entity (the customer's trust/institute, from the signup form)
   - a default academic year, a default geofence config (disabled), default payroll policy
   - the first admin user (`must_change_password=True`), leave balances seeded
5. Email credentials + login URL (Resend — sender domain must be the SaaS domain, not `sginstitute.in`).
6. Mark `status=trial`, record `trial_ends_at`.
7. Every step recorded in `provisioning_jobs` so a failure is resumable, and **idempotent** — re-running
   must not duplicate roles/entities. Write a test that provisions, kills mid-way, and resumes.

Teardown: soft-suspend (block login, keep data) → export (full backup zip, reuse `routes/backup.py`)
→ hard delete `drop_database` after a retention window. Never allow hard delete without an export.

---

## 7. De-SGI-ification (must-do list — grep these)

The codebase hardcodes SGI in ~20 backend and ~20 frontend files. Concrete items:

- **Startup super-admin auto-repair** — the original app restores `sagar.chavan@sginstitute.in` as
  super admin on boot if none exists. **Delete this entirely** in the SaaS version (replace with:
  the platform console can always re-grant a tenant admin).
- Hardcoded emails / domains: `sginstitute.in`, `hrms@sginstitute.in` sender, Resend verified domain.
- Branding: `SGI HRMS`, `Campus Management`, logo, red `#DC2626` theme, favicon, PWA manifest,
  `InstallAppPrompt`, service worker cache names → all driven from `tenants.branding` via a
  `GET /api/tenant/config` call the frontend makes before render.
- **Payroll**: the SGI manual salary-sheet layout, designation-CLA defaults, PF/PT/Local-Mart slabs and
  the appraisal proforma are SGI-specific. Convert to per-tenant **templates**:
  `payroll_templates` / `compliance_profiles` inside each tenant db, with an "SGI (India, education)"
  template shipped as the default preset. Do not delete the logic — parameterise it.
- Indian statutory defaults (PF/ESI/PT/TDS, IST timezone, `en-IN` formatting, DD-MM-YYYY parsing) →
  move to `tenants.locale` + a compliance profile, defaulting to India.
- Wing/designation catalogs ("Diploma (Polytechnic)", "Degree"), appraisal constants
  (`components/appraisal/faConstants.js`), user manual text → per-tenant configurable.
- Seeded test users/emails in `backend/scripts/*` and `tests/*` — regenerate for the new app.

---

## 8. Plan limits, billing, onboarding

- **Limits enforced server-side**: employee creation (single + bulk upload + ATS hire) checks
  `usage.employees < tenant.limits.max_employees` → 402 with an upgrade CTA. Same for institutes.
  Never rely on the UI to enforce a limit.
- **Billing**: use the integration expert for Stripe (global) and/or Razorpay (India). Model:
  per-employee/month with tiers is the natural fit for HRMS; keep `plans` data-driven so pricing can
  change without a deploy. Webhooks update `subscriptions` + flip `tenants.status`.
- **Trial → paid**: 14–30 day trial, in-app banner with days left, read-only lock (not deletion) on expiry.
- **Onboarding wizard** for a new tenant admin (this is what makes or breaks SaaS conversion):
  1) branding + timezone → 2) create institutes/branches → 3) departments & HODs →
  4) bulk-upload employees (existing template) → 5) leave policy → 6) payroll template/compliance →
  7) attendance mode (GPS only / Face+GPS) + geofence → 8) invite admins.
  Reuse the existing bulk-upload, department-mapping and institute-wizard screens as steps.

---

## 9. Cross-tenant safety net (non-negotiable tests)

1. Token from tenant A rejected on tenant B (401/403), for every role.
2. Every list endpoint returns only the current tenant's rows — automated: provision two tenants with
   distinctly named data, hit ~40 GET endpoints as each, assert zero overlap.
3. `routes/backup.py`, `routes/master_directory.py`, `routes/data_integrity.py` and
   `dashboard_executive.py` enumerate collections / query without an entity filter — verify they are
   tenant-scoped after the proxy refactor (they should be, but prove it).
4. Face attendance reverse-match (`routes/face.py`) scans **all** approved face registrations — confirm
   it is scoped to the tenant db (it becomes correct automatically; test it, it is a security check).
5. Background jobs (`daily_jobs_loop`, auto-checkout) run per tenant, and one tenant's failure must not
   abort the loop for the others.
6. Suspended / trial-expired tenant cannot log in or write.

---

## 10. Suggested phasing (each phase independently testable)

| Phase | Deliverable | Test |
|---|---|---|
| 0 | Fresh app from GitHub, services boot, single tenant works as today | login + dashboard render |
| 1 | `TenantDB` proxy + control DB + middleware + tenant-bound JWT | isolation test #1 & #2 pass |
| 2 | `tenants` CRUD + provisioning + seed script + teardown/export | provision 3 tenants, data never crosses |
| 3 | Platform console (list/detail/suspend/impersonate + audit) | operator flows via UI |
| 4 | Self-serve signup + onboarding wizard + branding from `tenants.branding` | new customer to first employee, no code change |
| 5 | Plans, limits, trial, billing + webhooks | limit blocks at cap; webhook flips status |
| 6 | De-SGI-ification: payroll/compliance templates, locale, manual text | second tenant with different payroll format |
| 7 | Ops: per-tenant backup schedule, usage snapshots, error isolation, subdomain/DNS + wildcard TLS | restore a single tenant without touching others |

## 11. Migrating SGI itself onto the SaaS product (later, optional)

`mongodump` the production database → `mongorestore` into `tenant_sgi` on the new cluster →
create the `tenants` doc pointing at it → verify counts (employees, attendance, payroll) →
cut DNS over. The original app stays untouched until the user is satisfied. Never point the new
app's `MONGO_URL` at the production database while developing.

---

## 12. Guardrails for whoever builds this

- The original app is **read-only reference**. No commits, no schema changes, no data access.
- Do the `TenantDB` refactor **before** any feature work; retrofitting tenancy later is where SaaS
  rewrites die.
- Never add a `tenant_id` field "just in case" — with db-per-tenant it is dead weight that will drift.
- Every new endpoint gets a cross-tenant test. Treat tenant leakage as a P0 security bug.
- All third-party work (auth, Stripe/Razorpay, email, object storage for logos/documents) goes through
  the integration expert, not from memory.
