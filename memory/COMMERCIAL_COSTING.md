# SGI HRMS — Commercial Costing & Sale Pricing Model
_Prepared Sep 2026. All figures indicative, exclusive of 18% GST._

## 1. Measured system scale (from the codebase)
| Metric | Value |
|---|---|
| Backend | FastAPI (Python 3.11), ~49,400 lines, 20 route modules, **408 API endpoints** |
| Frontend | React 19 + Tailwind + shadcn/ui, ~40,650 lines, 32 pages, 29 shared components |
| Database | MongoDB, ~35 collections, compound unique indexes, full audit trail |
| Special tech | Browser-side face recognition (TensorFlow.js / face-api, 128-d descriptors), GPS geo-fencing, PWA, OpenPyXL/ReportLab document engines |
| Functional modules | 9 (employee master+ATS, attendance, leave, payroll, compliance, performance, reporting, RBAC governance, engagement) |
| Total code | ~90,000 lines |

## 2. Replacement cost — build from scratch (traditional team)
Effort model: 62.5 person-months over ~11 months.

| Role | Person-months | Loaded rate/month | Cost |
|---|---|---|---|
| Project Manager / Business Analyst (50%) | 5.5 | ₹2.20 L | ₹12.1 L |
| Solution Architect / Tech Lead (50%) | 5.5 | ₹2.80 L | ₹15.4 L |
| Senior Backend Engineer (FastAPI/Mongo) | 10 | ₹2.00 L | ₹20.0 L |
| Backend Engineer | 8 | ₹1.30 L | ₹10.4 L |
| Senior Frontend Engineer (React) | 10 | ₹1.80 L | ₹18.0 L |
| Frontend Engineer | 8 | ₹1.20 L | ₹9.6 L |
| CV/ML Engineer (face recognition) | 3 | ₹2.40 L | ₹7.2 L |
| QA / Test Automation | 7 | ₹1.00 L | ₹7.0 L |
| UI/UX Designer | 3 | ₹1.20 L | ₹3.6 L |
| DevOps / SRE | 2.5 | ₹2.00 L | ₹5.0 L |
| **Subtotal** | **62.5** | | **₹108.3 L** |
| Firm overhead + margin (20-25%) | | | ₹22-27 L |
| **Replacement cost (Standard team)** | | | **≈ ₹1.30 Cr (US$155 k)** |

Scenario range:
- **Lean** (3-4 engineers, 9 months, no dedicated CV/UX): ₹45-60 L
- **Standard** (as above, 11 months): ₹1.05-1.30 Cr
- **Enterprise vendor** (Tier-1 Indian SI / US agency): ₹2-4 Cr (US$120-250 k+)

## 3. Infrastructure & services — cost to run per year (one campus)
### Option A — Emergent managed (current)
| Item | Per year |
|---|---|
| Hosting (base tier, annual billing) | ₹9,000-10,500 (US$100-120) |
| MongoDB, object storage, SSL, custom domain | Included |
| Change/enhancement work (agent credits) | Variable, only when changes are made |
| **Total** | **≈ ₹10,000-12,000/yr** |

### Option B — Self-managed VPS (Hetzner / DigitalOcean, 4 vCPU / 8 GB)
| Item | Per year |
|---|---|
| VPS (₹750-2,000/mo) | ₹9,000-24,000 |
| MongoDB self-hosted on same VPS | ₹0 |
| Off-site backups (object storage 100 GB) | ₹3,000-6,000 |
| Domain + Let's Encrypt SSL | ₹1,200 |
| Transactional email (Resend free/Pro) | ₹0-20,000 |
| Monitoring (UptimeRobot/Grafana free tier) | ₹0-6,000 |
| Sysadmin time (0.1 FTE) | ₹1.5-2.0 L |
| **Total (excl. sysadmin)** | **₹13,000-57,000/yr** |

### Option C — AWS Mumbai, production grade (HA, audited)
| Item | Monthly | Per year |
|---|---|---|
| EC2 t3.medium (app + API) | ₹2,500 | ₹30,000 |
| MongoDB Atlas M10 dedicated (2 vCPU/2 GB) | ₹4,800 | ₹57,600 |
| Application Load Balancer | ₹1,800 | ₹21,600 |
| S3 object storage + data transfer (photos/docs) | ₹500 | ₹6,000 |
| Snapshots / PITR backups | ₹600 | ₹7,200 |
| CloudWatch monitoring + logs | ₹400 | ₹4,800 |
| Email (Resend/SES) + SMS (optional, pay-per-use) | ₹1,700 | ₹20,000 |
| Domain + ACM SSL | — | ₹1,500 |
| **Total** | **≈ ₹12,300** | **≈ ₹1.48 L/yr** |
| Trimmed (no LB, Mongo on EC2) | ₹5,300 | **≈ ₹64,000/yr** |

Buyer-side one-time hardware (optional): no biometric device needed — staff phones are used for Face+GPS. If a wall-mounted kiosk is wanted: ₹18,000-35,000 per tablet + stand.

## 4. Annual maintenance (AMC) — what to charge
Industry norm: **15-20% of the development/licence value per year.**

| AMC tier | Scope | Per year |
|---|---|---|
| **Basic** | Bug fixes, statutory slab updates (PF/PT/LWF/TDS each budget), monthly backups check, email support (48 h) | ₹3.6-6.0 L |
| **Standard** | Above + 40 engineer-hours/month enhancements, 24 h response SLA, quarterly release, phone support, 2 training refreshers | ₹9-12 L |
| **Premium** | Dedicated engineer, 4 h critical SLA, unlimited minor changes, onsite payroll-cycle support, uptime guarantee | ₹18-24 L |

Cost basis for Standard tier: 0.5 dev-FTE (₹7.8 L) + 0.2 QA (₹2.4 L) + 0.1 PM (₹2.6 L) ≈ ₹12.8 L loaded — so ₹9-12 L is priced at thin margin for a single client and becomes profitable across 3+ clients.

## 5. Recommended sale models
### Model 1 — Perpetual licence + AMC (best for a single institute/campus)
| Component | Price |
|---|---|
| Software licence (one campus, unlimited staff) | ₹18-35 L |
| Implementation: data migration, geo-fence & shift setup, payroll format matching, 3 training batches | ₹1.5-6.0 L |
| AMC from year 2 (18% of licence) | ₹3.2-6.3 L/yr |
| Hosting (Option A/B/C, at actuals or bundled) | ₹0.1-1.5 L/yr |

### Model 2 — SaaS subscription (recurring revenue, best margin)
Market benchmarks: greytHR ₹45-85 PEPM, Zoho People ₹120-220 PEPM, Keka ₹3,600-6,000 per employee/yr, Darwinbox ₹200-400 PEPM.
Position this product (education-specific, Face+GPS, multi-institute, exact Excel payroll) at **₹90-150 PEPM**:
| Campus size | At ₹120 PEPM | Annual revenue |
|---|---|---|
| 200 staff | ₹24,000/mo | ₹2.9 L |
| 500 staff | ₹60,000/mo | ₹7.2 L |
| 1,000 staff | ₹1.2 L/mo | ₹14.4 L |
Plus a one-time onboarding fee of ₹1-3 L. Infrastructure cost per tenant ≈ ₹12 k-60 k/yr → gross margin 85-95%.

### Model 3 — Source code / IP sale (white-label)
Full source + IP transfer + 3 months knowledge transfer: **₹60 L-1.2 Cr**, benchmarked against the ₹1.3 Cr replacement cost. Add ₹8-15 L for a multi-tenant SaaS conversion (see `SAAS_PLAN.md`) if the buyer wants to resell.

## 6. Five-year total cost of ownership for a buyer (500-staff campus)
| | Licence model | SaaS model |
|---|---|---|
| Year 1 | ₹25 L licence + ₹3 L implementation + ₹0.6 L hosting = **₹28.6 L** | ₹7.2 L + ₹2 L onboarding = **₹9.2 L** |
| Years 2-5 (each) | ₹4.5 L AMC + ₹0.6 L hosting = **₹5.1 L** | **₹7.2 L** (escalate 5%/yr) |
| **5-year total** | **≈ ₹49 L** | **≈ ₹40 L** |
Compare: Darwinbox-class SaaS for 500 staff ≈ ₹30-45 L over 5 years **without** face attendance, comp-off ledger or the exact SGI salary format.

## 7. Caveats to state in any quotation
- All figures exclude 18% GST.
- Third-party charges (SMS gateway, email volume above free tier, biometric kiosks, domain) billed at actuals.
- Statutory changes (PF/PT/LWF/TDS) are covered under AMC; a new statutory module (e.g. income-tax e-filing integration) is quoted separately.
- Data migration assumes clean Excel input; dirty-data cleansing billed at ₹1,200/hour.
- Prices assume Indian delivery; onsite deployment outside Maharashtra adds travel at actuals.
