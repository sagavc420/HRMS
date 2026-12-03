from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging
import httpx

from database import db, current_tenant_id, current_tenant_status
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions, get_user_hidden_modules
from config import JWT_EXPIRATION_HOURS, ALWAYS_AVAILABLE_LEAVE_TYPES
from models import TokenResponse, UserBase, UserCreate, UserLogin, UserResponse
from pydantic import BaseModel
from helpers.audit import log_audit
from helpers.lookup import find_employee_by_email

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== AUTH ENDPOINTS ====================

@router.post("/auth/register", response_model=TokenResponse)
async def register(user_data: UserCreate):
    existing = await db.users.find_one({"email": user_data.email}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    # New users need HR approval (except first super_admin)
    user_count = await db.users.count_documents({})
    is_first_user = user_count == 0
    
    user = UserBase(
        email=user_data.email,
        name=user_data.name,
        role=user_data.role if is_first_user else "employee",  # First user can be super_admin
        role_id=user_data.role_id,
        entity_id=user_data.entity_id,
        department=user_data.department,
        reports_to=user_data.reports_to,
        is_approved=is_first_user,  # First user is auto-approved
        approval_status="approved" if is_first_user else "pending"
    )
    
    user_dict = user.model_dump()
    user_dict["password_hash"] = hash_password(user_data.password)
    user_dict["created_at"] = user_dict["created_at"].isoformat()
    
    await db.users.insert_one(user_dict)
    
    if not is_first_user:
        return TokenResponse(
            access_token="",
            user=UserResponse(**user.model_dump(), permissions=[])
        )
    
    token = create_token(user.user_id, user.email, user.role)
    permissions = await get_user_permissions(user.model_dump())
    return TokenResponse(
        access_token=token,
        user=UserResponse(**user.model_dump(), permissions=permissions)
    )

@router.post("/auth/login", response_model=TokenResponse)
async def login(credentials: UserLogin):
    import asyncio
    import re
    # Case-insensitive email match — users often type their email with different casing
    # than how HR added it (e.g. 'Arjuna.Patil@...' vs 'arjuna.patil@...').
    raw_email = (credentials.email or "").strip()
    normalized = raw_email.lower()
    user = await db.users.find_one(
        {"email": {"$regex": f"^{re.escape(normalized)}$", "$options": "i"}},
        {"_id": 0}
    )
    if not user:
        raise HTTPException(status_code=401, detail="Email or password is incorrect. Please check and try again.")
    
    # Run bcrypt verification in thread pool to avoid blocking event loop under load
    is_valid = await asyncio.get_event_loop().run_in_executor(
        None, verify_password, credentials.password, user.get("password_hash", "")
    )
    if not is_valid:
        raise HTTPException(status_code=401, detail="Email or password is incorrect. Please check and try again.")
    
    # Check if user is approved
    if not user.get("is_approved") and user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Your account is pending approval. Please contact HR for access.")
    
    if not user.get("is_active"):
        raise HTTPException(status_code=403, detail="Your account has been deactivated. Please contact HR.")

    tstatus = current_tenant_status()
    if tstatus and tstatus != "active":
        msg = "This workspace is currently paused." if tstatus == "paused" else "This workspace has been suspended."
        raise HTTPException(status_code=403, detail=f"{msg} Please contact the platform administrator.")

    token = create_token(user["user_id"], user["email"], user["role"], tenant_id=current_tenant_id())
    permissions = await get_user_permissions(user)
    hidden_modules = await get_user_hidden_modules(user)
    await log_audit(user, "login", "auth", user["user_id"], f"User logged in: {user['email']}")
    return TokenResponse(
        access_token=token,
        user=UserResponse(**user, permissions=permissions, hidden_modules=hidden_modules)
    )

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

@router.post("/auth/change-password")
async def change_password(data: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    """Change password for the logged-in user."""
    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")
    user = await db.users.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not verify_password(data.current_password, user.get("password_hash", "")):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    await db.users.update_one(
        {"user_id": current_user["user_id"]},
        {"$set": {"password_hash": hash_password(data.new_password), "must_change_password": False, "password_changed_at": datetime.now(timezone.utc).isoformat()}}
    )
    await log_audit(current_user, "change_password", "auth", current_user["user_id"], "Password changed")
    return {"message": "Password changed successfully"}

@router.post("/auth/session")
async def create_session(request: Request, response: Response):
    """Process session_id from Google OAuth"""
    body = await request.json()
    session_id = body.get("session_id")
    
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id required")
    
    async with httpx.AsyncClient() as client:
        auth_response = await client.get(
            "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data",
            headers={"X-Session-ID": session_id}
        )
    
    if auth_response.status_code != 200:
        raise HTTPException(status_code=401, detail="Invalid session")
    
    auth_data = auth_response.json()
    
    existing_user = await db.users.find_one({"email": auth_data["email"]}, {"_id": 0})
    
    if existing_user:
        user_id = existing_user["user_id"]
        await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"name": auth_data["name"], "picture": auth_data.get("picture")}}
        )
        
        # Check if approved
        if not existing_user.get("is_approved") and existing_user.get("role") != "super_admin":
            raise HTTPException(status_code=403, detail="Account pending approval")
    else:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        new_user = {
            "user_id": user_id,
            "email": auth_data["email"],
            "name": auth_data["name"],
            "picture": auth_data.get("picture"),
            "role": "employee",
            "is_active": True,
            "is_approved": False,
            "approval_status": "pending",
            "custom_permissions": [],
            "revoked_permissions": [],
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        await db.users.insert_one(new_user)
        raise HTTPException(status_code=403, detail="Account created. Pending HR approval.")
    
    session_token = auth_data.get("session_token", f"sess_{uuid.uuid4().hex}")
    expires_at = datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    
    await db.user_sessions.insert_one({
        "user_id": user_id,
        "session_token": session_token,
        "expires_at": expires_at.isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    response.set_cookie(
        key="session_token",
        value=session_token,
        httponly=True,
        secure=True,
        samesite="none",
        path="/",
        max_age=7*24*60*60
    )
    
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    user["permissions"] = await get_user_permissions(user)
    return user

@router.get("/auth/me")
async def get_me(current_user: dict = Depends(get_current_user)):
    # Remove permissions from current_user dict to avoid duplicate keyword argument
    user_data = {k: v for k, v in current_user.items() if k != "permissions"}
    return UserResponse(**user_data, permissions=current_user.get("permissions", []))

@router.post("/auth/logout")
async def logout(request: Request, response: Response):
    session_token = request.cookies.get("session_token")
    if session_token:
        await db.user_sessions.delete_one({"session_token": session_token})
    response.delete_cookie("session_token", path="/")
    return {"message": "Logged out successfully"}

@router.get("/me/leave-balance")
async def get_my_leave_balance(current_user: dict = Depends(get_current_user)):
    """Get current user's own leave balance — shows exactly the leave types that HR has
    actually assigned a quota for (total > 0) or that the employee has used."""
    email = current_user.get("email")
    emp = await db.employees.find_one({"email": email}, {"_id": 0})
    if not emp:
        return []
    balances = await db.leave_balances.find(
        {"employee_id": emp["employee_id"]}, {"_id": 0}
    ).to_list(50)
    # Comp-off is derived from the credit ledger — resync so the employee sees the same
    # number HR sees on the approval screen.
    try:
        from helpers import comp_off
        if any(comp_off.is_comp_off(b.get("leave_type")) for b in balances) or \
                await db.comp_off_credits.count_documents({"employee_id": emp["employee_id"]}) > 0:
            await comp_off.sync_balance(emp["employee_id"])
            balances = await db.leave_balances.find(
                {"employee_id": emp["employee_id"]}, {"_id": 0}).to_list(50)
    except Exception as e:
        logger.error(f"comp-off sync failed for {emp['employee_id']}: {e}")
    # Only types with a real assigned quota or actual usage — hides un-assigned/zero rows.
    # Also honour per-type employee visibility set in Leave Policy (HR can hide a type from the
    # employee's own Apply-Leave screen without removing its balance).
    # Normalize used/balance so clients never compute NaN (older docs lacked 'used').
    out = []
    for b in balances:
        if b.get("employee_visible") is False and b.get("leave_type") not in ALWAYS_AVAILABLE_LEAVE_TYPES:
            continue
        if (b.get("total") or 0) > 0 or (b.get("used") or 0) > 0 or b.get("leave_type") in ALWAYS_AVAILABLE_LEAVE_TYPES:
            b["total"] = float(b.get("total") or 0)
            b["used"] = float(b.get("used") or 0)
            b["balance"] = float(b["balance"]) if b.get("balance") is not None else max(b["total"] - b["used"], 0)
            out.append(b)
    # Guarantee the always-applyable types appear even if the employee has no balance row yet.
    present = {b.get("leave_type") for b in out}
    for lt in ALWAYS_AVAILABLE_LEAVE_TYPES:
        if lt not in present:
            out.append({"employee_id": emp["employee_id"], "leave_type": lt,
                        "total": 0.0, "used": 0.0, "balance": 0.0, "always_available": True})
    return out


@router.get("/me/employee-profile")
async def get_my_employee_profile(current_user: dict = Depends(get_current_user)):
    """Get current user's linked employee profile (no employees.view permission needed).
    Uses case-insensitive email match so 'Arjuna.Patil@...' and 'arjuna.patil@...' both resolve."""
    return await find_employee_by_email(current_user.get("email"))


@router.get("/me/attendance-status")
async def get_my_attendance_status(current_user: dict = Depends(get_current_user)):
    """Get current user's attendance status for today"""
    from datetime import timedelta as td
    IST = timezone(td(hours=5, minutes=30))
    emp = await find_employee_by_email(current_user.get("email"))
    if not emp:
        return {"has_profile": False}
    today = datetime.now(IST).strftime("%Y-%m-%d")
    att = await db.attendance.find_one({"employee_id": emp["employee_id"], "date": today}, {"_id": 0})
    return {
        "has_profile": True,
        "employee_id": emp["employee_id"],
        "employee_name": f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip(),
        "department": emp.get("department", ""),
        "designation": emp.get("designation", ""),
        "today": att
    }

@router.get("/me/payslip-summary")
async def get_my_payslip_summary(current_user: dict = Depends(get_current_user)):
    """Get current user's latest payslip summary"""
    email = current_user.get("email")
    emp = await db.employees.find_one({"email": email}, {"_id": 0})
    if not emp or not emp.get("payroll_visible"):
        return None
    latest = await db.salary_slips.find(
        {"employee_id": emp["employee_id"]}, {"_id": 0}
    ).sort("pay_period", -1).to_list(1)
    return latest[0] if latest else None


@router.get("/me/attendance")
async def get_my_attendance(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Get current user's own attendance history (no extra permission needed)."""
    emp = await find_employee_by_email(current_user.get("email"))
    if not emp:
        return []
    query = {"employee_id": emp["employee_id"]}
    if start_date and end_date:
        query["date"] = {"$gte": start_date, "$lte": end_date}
    records = await db.attendance.find(query, {"_id": 0}).sort("date", -1).to_list(1000)
    return records


class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None


@router.put("/users/me")
async def update_my_profile(data: ProfileUpdate, current_user: dict = Depends(get_current_user)):
    """Self-service profile update for the logged-in user.
    Updates user record AND linked employee record (where applicable)."""
    user_id = current_user["user_id"]
    email = current_user.get("email")

    update_user = {}
    if data.name is not None:
        update_user["name"] = data.name.strip()
    if data.department is not None:
        update_user["department"] = data.department.strip()
    if update_user:
        update_user["updated_at"] = datetime.now(timezone.utc).isoformat()
        await db.users.update_one({"user_id": user_id}, {"$set": update_user})

    # Mirror name/phone/department on the linked employee record if it exists
    update_emp = {}
    if data.name is not None:
        parts = data.name.strip().split(" ", 1)
        update_emp["first_name"] = parts[0]
        update_emp["last_name"] = parts[1] if len(parts) > 1 else ""
    if data.phone is not None:
        update_emp["phone"] = data.phone.strip()
    if data.department is not None:
        update_emp["department"] = data.department.strip()
    if update_emp and email:
        update_emp["updated_at"] = datetime.now(timezone.utc).isoformat()
        # Match employee email case-insensitively so we update the right record
        # even if HR stored it with a different case than the user's login email.
        import re
        await db.employees.update_one(
            {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}},
            {"$set": update_emp}
        )

    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    user["permissions"] = await get_user_permissions(user)
    return UserResponse(**user)




# ==================== FORGOT PASSWORD (OTP) ====================

@router.post("/auth/forgot-password")
async def forgot_password(request: Request):
    """Send OTP for password reset via email. OTP is NEVER returned in the response."""
    body = await request.json()
    email = body.get("email", "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Please enter your email address.")

    # Always return the same generic response — never reveal whether an email exists
    generic_response = {
        "message": "If this email is registered, a 6-digit verification code has been sent. Please check your inbox (and spam folder).",
        "otp_sent": True
    }

    # Case-insensitive lookup — legacy users may have mixed-case emails stored
    import re as _re
    user = await db.users.find_one(
        {"email": {"$regex": f"^{_re.escape(email)}$", "$options": "i"}},
        {"_id": 0}
    )
    if not user:
        return generic_response

    import random
    otp = str(random.randint(100000, 999999))
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)

    await db.password_resets.delete_many({"email": email})
    await db.password_resets.insert_one({
        "email": email,
        "otp": otp,
        "expires_at": expires.isoformat(),
        "used": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })

    # Send OTP via email — never expose it in the response
    try:
        from helpers.email import send_email_notification
        recipient_name = user.get("name") or email.split("@")[0]
        subject = "SGI HRMS — Password Reset Verification Code"
        html_content = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
            <div style="background-color: #DC2626; padding: 20px; text-align: center;">
                <h1 style="color: white; margin: 0;">SGI HRMS</h1>
                <p style="color: #FCA5A5; margin: 5px 0 0 0;">Password Reset</p>
            </div>
            <div style="background-color: #f9fafb; padding: 30px;">
                <h2 style="color: #1f2937; margin-top: 0;">Your Verification Code</h2>
                <p style="color: #4b5563;">Hi {recipient_name},</p>
                <p style="color: #4b5563;">Use the following 6-digit code to reset your SGI HRMS password. This code is valid for <strong>10 minutes</strong>.</p>
                <div style="background-color: white; border: 2px dashed #DC2626; border-radius: 8px; padding: 24px; margin: 24px 0; text-align: center;">
                    <p style="font-size: 36px; font-weight: bold; letter-spacing: 8px; color: #DC2626; margin: 0; font-family: 'Courier New', monospace;">{otp}</p>
                </div>
                <p style="color: #4b5563;">If you did not request a password reset, please ignore this email or contact your HR administrator immediately.</p>
                <p style="color: #6b7280; font-size: 12px; margin-top: 24px;">For security, never share this code with anyone — including SGI HRMS support staff.</p>
            </div>
            <div style="background-color: #1f2937; padding: 15px; text-align: center;">
                <p style="color: #9ca3af; margin: 0; font-size: 12px;">© 2026 Sanjay Ghodawat Institute. Automated message — do not reply.</p>
            </div>
        </div>
        """
        await send_email_notification(
            recipient_email=email,
            recipient_name=recipient_name,
            subject=subject,
            html_content=html_content,
            notification_type="password_reset_otp"
        )
    except Exception as e:
        logger.error(f"Failed to dispatch password reset email to {email}: {e}")
        # Still return generic response — do not leak any internal state to the client

    return generic_response


@router.post("/auth/reset-password")
async def reset_password(request: Request):
    """Verify OTP and reset password."""
    body = await request.json()
    email = body.get("email", "").strip().lower()
    otp = body.get("otp", "").strip()
    new_password = body.get("new_password", "")

    if not email or not otp or not new_password:
        raise HTTPException(status_code=400, detail="Email, OTP, and new password are required.")

    if len(new_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    record = await db.password_resets.find_one({"email": email, "otp": otp, "used": False}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=400, detail="Invalid or expired verification code. Please request a new one.")

    # Check expiry
    expires = datetime.fromisoformat(record["expires_at"])
    if datetime.now(timezone.utc) > expires:
        raise HTTPException(status_code=400, detail="Verification code has expired. Please request a new one.")

    # Locate the user case-insensitively so mixed-case stored emails still match.
    # Update by user_id (guaranteed unique) so the write cannot silently no-op.
    import re as _re
    user = await db.users.find_one(
        {"email": {"$regex": f"^{_re.escape(email)}$", "$options": "i"}},
        {"_id": 0}
    )
    if not user:
        raise HTTPException(status_code=400, detail="No account found for this email. Please contact HR.")

    update_result = await db.users.update_one(
        {"user_id": user["user_id"]},
        {"$set": {
            "password_hash": hash_password(new_password),
            "must_change_password": False,
            "is_active": True,
            "password_changed_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    if update_result.matched_count == 0:
        raise HTTPException(status_code=500, detail="Failed to update password. Please contact HR.")
    await db.password_resets.update_one({"email": email, "otp": otp}, {"$set": {"used": True}})

    return {"message": "Password reset successfully. You can now login with your new password."}


@router.put("/me/employee-profile")
async def update_my_employee_profile(body: dict, current_user: dict = Depends(get_current_user)):
    """Self-service update of PERSONAL fields only. Department/designation/category
    and all salary fields must go through the Request Correction flow."""
    SELF_EDITABLE = {"phone", "address", "emergency_contact", "blood_group", "highest_qualification"}
    updates = {k: v for k, v in body.items() if k in SELF_EDITABLE}
    if not updates:
        raise HTTPException(status_code=400, detail="No editable fields provided. Use Request Correction for other fields.")
    emp = await find_employee_by_email(current_user.get("email"))
    if not emp:
        raise HTTPException(status_code=404, detail="No employee profile linked to your account")
    await db.employees.update_one({"employee_id": emp["employee_id"]}, {"$set": updates})
    return {"message": "Profile updated", "updated_fields": list(updates.keys())}
