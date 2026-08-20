# SGI HRMS — Test Credentials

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
- Password: `emp123`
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
