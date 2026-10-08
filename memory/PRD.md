# SGI HRMS - Product Requirements Document

## Original Problem Statement
Build a comprehensive HRMS for Sanjay Ghodawat Institute's educational campus. Multi-entity management with entity-specific compliance.

## Tech Stack
- Frontend: React + Shadcn UI + Tailwind CSS + face-api.js (@vladmandic/face-api)
- Backend: FastAPI (Python)
- Database: MongoDB
- PDF: ReportLab | Biometric: pyzk

## What's Been Implemented (Complete)
- Multi-entity RBAC, Employee CRUD, ATS, Payroll, Leaves, Performance, L&D
- ESSL Biometric Integration, Geo-Fence per Institute
- Admin Panel with entity filter, credential management
- User Manuals, Birthday Notifications, Audit Trail
- Force Password Change on First Login
- GPS Fine-Tuning Tool, Mobile Responsive Design, Bottom Nav Bar
- Swipe gesture check-in on mobile
- Performance: DB indexes, connection pooling, thread-pool bcrypt
- Human-friendly error messages
- IST timezone for all attendance operations
- Login page cleaned (no register, no Google, no demo data)

### Face Detection + Geo-Fence Attendance (NEW)
- **Face Registration**: HR captures via webcam (auto-approved) or employee self-registers (pending HR approval)
- **Face Verification**: Client-side face-api.js (TensorFlow.js) — zero API cost, runs in browser
- **Liveness Detection**: Blink detection (EAR algorithm) prevents photo spoofing
- **Combined Check-in Flow**: GPS Only OR Face + GPS mode toggle
  - Step 1: Geo-fence verification (must be on campus)
  - Step 2: Camera opens, face detected with landmarks
  - Step 3: Liveness check (2 blinks required)
  - Step 4: Face embedding compared to stored embedding (cosine similarity + euclidean distance)
  - Step 5: Attendance marked with type `face_geo`
- **Backend**: `/api/face/register`, `/api/face/approve`, `/api/face/status/{id}`, `/api/attendance/face-geo-checkin`
- **Frontend**: FaceCapture component (webcam + overlay + liveness), mode toggle in Attendance, FaceRegistrationPanel in Settings
- **Models**: Hosted at `/models/` (~6.8MB total): tiny_face_detector, face_landmark_68, face_recognition

## Key DB Collections
- `face_registrations`: `{registration_id, employee_id, descriptor[128], status, registered_by}`
- `attendance`: now includes `attendance_type: 'face_geo'`, `face_verified`, `face_distance`, `face_similarity`

## Recent Work (Feb 2026)
- **Forgot Password OTP flow** (Resend email integration) - DONE
- **server.py refactor health-check** - DONE: server.py is now a clean 80-line orchestrator wiring 21 modular routers
- **Dead code cleanup** - Removed unused `ESSLDeviceManagement` React component (~528 lines) from `Attendance.js`

## Where things live (memory docs)- `PRD.md` (this file) — problem statement, tech stack, core requirements, key collections.
- `CHANGELOG.md` — every iteration's implementation log, newest entries appended at the end.
- `ROADMAP.md` — prioritised backlog (P0/P1/P2) of what is still open.
- `COMMERCIAL_COSTING.md` — development / AMC quotation for selling the system.
- `SAAS_PLAN.md` — multi-tenant SaaS plan.
- `test_credentials.md` — logins for testing.

## Core attendance / payroll day model (authoritative, Iter 87-88)
Every calendar date of a month lands in EXACTLY ONE bucket per employee:

    month_days = present + approved paid leave + LWP + declared holidays + weekly offs + absent
    net payable days = month_days − LWP − absent − late-mark deduction

- Weekly offs are configurable per entity (`entity_payroll_policy.weekly_off_days` 0=Mon..6=Sun +
  `saturday_rule` none|all|2_4|1_3) and are PAID. HR can also mark extra weekly offs by hand, or
  cancel a policy off for one month (`month_holidays.holiday_type='working_day'`).
- Declared holidays come from `month_holidays` (HR's Holiday calendar) and are PAID.
- EVERY approved leave is PAID leave (Medical, On-Duty, Academic, Study, Vacation, Comp-Off …)
  unless HR ticked Leave Without Pay, the type name says without-pay, or `paid_days` was set.
  See `helpers/leave_pay.py` — never reintroduce a paid-leave whitelist.
- HR decides unjudgeable days from the day-by-day grid (`day-action` endpoint): full-day present,
  half day (0.5 off the chosen leave balance), LWP, absent, or reset.
- Payroll prorates every earning by `payable_days / month_days`.
- Single source of truth helper: `backend/helpers/calendar_policy.py :: month_calendar()`.

## Employee Master (authoritative, Iter 89)
- Every master field is editable from the **Employees → Master Data (Editable)** grid; salary
  columns are calculated live by `frontend/src/lib/salaryCalc.js`, mirroring
  `backend/helpers/salary_master.py :: compute_master_salary()` — which `routes/payroll.py` also
  imports its slab helpers from. Never duplicate a salary rule anywhere else.
- `gross_salary` on the employee record is always recomputed on save; it is derived, never typed.
- Two locks: `employee_master_locks` (whole table per entity) and `employees.master_locked`
  (per row). Both are enforced by the grid save AND the single-employee PUT.

