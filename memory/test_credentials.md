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

## Employee (role=employee) — comp-off visibility tests
- Email: `test_emp_bd_8d06f5@example.com`
- Password: `emp123`
- Role: employee, Linked Employee: `EMPE294D70E`
- Password reset 2026-07-29 (Iter 75). Note: users collection stores hash in `password_hash` field.
