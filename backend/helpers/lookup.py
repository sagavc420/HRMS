"""
Employee lookup helpers — case-insensitive email matching so that
'Arjuna.Patil@SGIPolytechnic.in' and 'arjuna.patil@sgipolytechnic.in'
both resolve to the same employee record.

This prevents the common bug where HR adds an employee with one casing
but the user logs in with another casing, leading to
"Your account is not linked to an employee profile" errors.
"""
import re
from database import db


async def find_employee_by_email(email):
    """Find an employee by email, case-insensitively and whitespace-trimmed."""
    if not email:
        return None
    e = email.strip().lower()
    if not e:
        return None
    return await db.employees.find_one(
        {"email": {"$regex": f"^{re.escape(e)}$", "$options": "i"}},
        {"_id": 0}
    )


async def find_employee_for_user(current_user):
    """Convenience wrapper: resolve an employee record for an authenticated user."""
    if not current_user:
        return None
    return await find_employee_by_email(current_user.get("email"))
