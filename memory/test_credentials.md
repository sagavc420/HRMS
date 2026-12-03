# SGI HRMS — Test Credentials

## Principal (final authority) — Iter 109, item-4 approve/reject test
- Email: `principal.test@sginstitute.in`
- Password: `principal123`
- Role: principal, entity_id: `entity_a1b1dc51`
- Added 2026-06 to verify Principal sees ONLY Approve/Reject (no paid/partial/LWP split) and that approve preserves HR's split.

## Super Admin
- Email: `sagar.chavan@sginstitute.in`
- Password: `admin123`
- Role: super_admin
- Note: Admin email was updated from `admin@sgi.edu` → `sagar.chavan@sginstitute.in` on 2026-02-05 to enable end-to-end testing of the forgot-password OTP email flow against a real inbox (Resend verified domain: `sginstitute.in`).

## HOD (CSE) — for recruitment visibility / rejection regression
- Email: `hod.cse@sginstitute.in`
- Password: `hod123`
- Role: hod
- Department: `CSE`
- Linked Employee: `emp_test_hodcse`
- Added 2026-02-06 (Iter 54) for verifying HOD ATS visibility & reject flow.

## Institute Admin (Sanjay Ghodawat Junior College) — Iter 58 scope test
- Email: `inst.admin@sginstitute.in`
- Password: `admin123`
- Role: `branch_admin`
- entity_id: `entity_a1b1dc51`
- Added 2026-02-06 (Iter 58) for verifying institute-admin employee CRUD + scope enforcement.

## Email / OTP
- Provider: Resend
- Sender: `hrms@sginstitute.in`
- Verified domain: `sginstitute.in`

## Auth Fix Notes (Iter 48 — 2026-02-07)
- Bulk-generate-credentials now case-insensitively checks `users` for existing
  accounts. When `only_missing=true`, dangling employees get linked to their
  existing user but their password is NEVER overwritten. Frontend now requires
  typing `RESET ALL` explicitly to force-reset all passwords.
- `/api/auth/forgot-password` + `/api/auth/reset-password` now use
  case-insensitive email lookup and update by `user_id` (guaranteed unique) so
  mixed-case stored emails don't cause silent no-op updates.

## Employee (role=employee) — comp-off visibility tests- Email: `test_emp_bd_8d06f5@example.com`
- Password: `empNew78!`
- Role: employee, Linked Employee: `EMPE294D70E`
- Password reset 2026-07-29 (Iter 75). Note: users collection stores hash in `password_hash` field.

## HOD (Computer Science) — Faculty Appraisal Part II tests (added 2026-08-17)
- Email: `hod.cs@sginstitute.in`
- Password: `hod123`
- Role: hod, Department: `Computer Science`, entity_id: `entity_a1b1dc51`
- Linked Employee: `emp_test_hodcs` (DOJ 2020-06-01)
- Seed script: `python3 /app/backend/scripts/seed_test_hod_cs.py`

## Multi-institute HR — X-Entity-Id switch tests (added 2026-08-17)
- Email: `hr.multi@sginstitute.in`
- Password: `hr123`
- Role: hr, primary entity_id: `entity_a1b1dc51` (Junior College)
- extra_entity_ids: `["entity_5b6eba04"]` (Sanjay Ghodawat Institute / SGI)
- Seed + verify: `python3 /app/backend/scripts/test_multi_institute_hr.py`

## Director role note
- Director actions (Part III + Final Remarks) are performed by `super_admin` / `principal` / `director` roles.
- Use the Super Admin account above to test Director approval.

## IMPORTANT — staff password rotated (2026-08-17, Iter 78)
- `test_emp_bd_8d06f5@example.com` password is now `empNew78!` (was `emp123`) — rotated by the testing agent while dismissing the forced password-change modal.

## Iter 81 (2026-08-20) notes
- `inst.admin@sginstitute.in / admin123` — role was found as `admin` in the DB and has been
  RESTORED to `branch_admin` (entity_a1b1dc51) so face-exemption / employee scope checks are testable.
- Employee `test_emp_bd_8d06f5@example.com / empNew78!` (employee_id `EMPE294D70E`) is used for the
  face-exemption tests. Left NOT exempt after testing.

## Iter 84 (2026-08-24) notes
- `test_emp_bd_8d06f5@example.com / empNew78!` (employee_id `EMPE294D70E`) has exactly ONE approved
  face registration again after testing, but its descriptor was RE-CREATED by the testing agent:
  `DESC_A = [random.Random(84).uniform(-0.12,0.12) x128]`, `DESC = DESC_A + 0.40/sqrt(128)` per element.
  (The original document had already been wiped by an earlier iteration's cleanup.)
  Use that vector for descriptor-level check-in tests; posting DESC_A gives a 0.40 self-distance.
- No attendance rows were left for EMPE294D70E on 2026-08-24; all TEST_ employees/registrations removed.

## Iter 85 (2026-08-25) — multi-angle face registration
- `EMPE294D70E` (`test_emp_bd_8d06f5@example.com` / `empNew78!`) now has ONE approved
  face registration with THREE angles. Vectors: `base = [random.Random(99).uniform(-0.1,0.1) x128]`,
  angles = `base`, `base + 0.15/sqrt(128)`, `base - 0.15/sqrt(128)`.
  Posting any of those three to `/api/attendance/face-geo-checkin` matches; a random vector is rejected (403).
- `face_exempt` for this employee was set back to **False** so the face path is exercised.
- Geofence for `entity_a1b1dc51`: lat 16.745, lng 74.3827, radius 300m (use for check-in tests).

## Iter 93 test data (Sep 2026 mismatch scenario)
- `EMP_TESTMIS` "Avinash Mismatch", dept ITI, entity_a1b1dc51 — 23 present days in Sep 2026,
  and Sep-15 ALSO has an approved HALF-DAY Casual Leave (leave_MISHALF).
  Expected: Monthly Report present = 23; Monthly Approval present = 22.5 + 0.5 paid leave
  = payable 23. (This seeded data was DELETED after Iteration 93 testing — recreate it if the
  split-day scenario needs retesting.)

## Finance Manager & Head — salary-template + payroll rights test (added 2026-12-01)
- Finance Manager: `finance.test@sginstitute.in` / `fin123` — role `finance`, entity_id `entity_a1b1dc51` (Junior College)
- Finance Head: `finhead.test@sginstitute.in` / `fh123` — role `finance_head`, entity_id `entity_a1b1dc51`
- Both now carry the full super-admin payroll permission set (view, generate, approve, view_all, edit, delete, bulk), scoped to their own institute.
- Used to verify: salary-template "Apply this template to" dropdowns populate within institute scope; Payroll Single + Bulk generate, Apply to Master, Delete All all available.

## VidyaHR Platform Console (Pro Super Admin) — added 2026-12-03
- URL: /platform
- Email: admin@vidyahr.com
- Temp password: VidyaHR@2026  (change after first login)
- This is the platform owner (control plane), separate from any tenant login. Manages all tenants (create/edit/suspend/pause/activate/delete).

## Demo tenant (created by user, password reset by agent 2026-12-03)
- Workspace URL: /demo   (login page at /demo, lands on /demo/dashboard)
- Email: admin@demo.com  |  Password: Demo@12345  (role super_admin, blank/isolated HRMS)
- NOTE: tenant login requires visiting /{slug}. The root "/" is now the public directory; SGI is at /sgi.
