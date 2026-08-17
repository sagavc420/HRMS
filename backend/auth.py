from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer
from typing import List
from datetime import datetime, timezone, timedelta
import bcrypt
import jwt
import logging

from database import db
from config import JWT_SECRET, JWT_ALGORITHM, JWT_EXPIRATION_HOURS, ALL_PERMISSIONS, DEFAULT_ROLES

logger = logging.getLogger(__name__)
security = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())

def create_token(user_id: str, email: str, role: str) -> str:
    payload = {
        "user_id": user_id,
        "email": email,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

async def get_user_permissions(user: dict) -> List[str]:
    permissions = set()
    role = (user.get("role") or "").strip().lower()
    if role == "super_admin":
        return ALL_PERMISSIONS
    if user.get("role_id"):
        role_doc = await db.roles.find_one({"role_id": user["role_id"]}, {"_id": 0})
        if role_doc and role_doc.get("is_active"):
            permissions.update(role_doc.get("permissions", []))
    if role in DEFAULT_ROLES:
        permissions.update(DEFAULT_ROLES[role].get("permissions", []))
    permissions.update(user.get("custom_permissions", []))
    if not permissions:
        # Misconfigured/unknown role (typo, inactive custom role, wrong casing) —
        # fall back to baseline employee access so basic self-service still works
        permissions.update(DEFAULT_ROLES.get("employee", {}).get("permissions", []))
    permissions -= set(user.get("revoked_permissions", []))
    return list(permissions)

async def check_permission(user: dict, permission: str) -> bool:
    if (user.get("role") or "").strip().lower() == "super_admin":
        return True
    permissions = await get_user_permissions(user)
    return permission in permissions

async def _apply_acting_entity(request: Request, user: dict) -> dict:
    """Multi-institute support: if the client sends an `X-Entity-Id` header for an
    institute inside the user's assigned scope (primary + extra_entity_ids + descendants),
    act as if that institute is the user's entity. Super admins already see everything."""
    acting = request.headers.get("x-entity-id")
    if not acting or user.get("role") == "super_admin" or acting == user.get("entity_id"):
        return user
    try:
        from helpers.entity_tree import get_user_entity_scope
        scope = await get_user_entity_scope(user)
    except Exception as e:
        logger.error(f"acting-entity scope lookup failed: {e}")
        return user
    if acting in scope:
        user["primary_entity_id"] = user.get("entity_id")
        user["entity_id"] = acting
    return user


async def get_current_user(request: Request, credentials=Depends(security)) -> dict:
    session_token = request.cookies.get("session_token")
    if session_token:
        session = await db.user_sessions.find_one({"session_token": session_token}, {"_id": 0})
        if session:
            expires_at = session.get("expires_at")
            if isinstance(expires_at, str):
                expires_at = datetime.fromisoformat(expires_at)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at > datetime.now(timezone.utc):
                user = await db.users.find_one({"user_id": session["user_id"]}, {"_id": 0})
                if user:
                    user["permissions"] = await get_user_permissions(user)
                    return await _apply_acting_entity(request, user)
    if credentials:
        token = credentials.credentials
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
            user = await db.users.find_one({"user_id": payload["user_id"]}, {"_id": 0})
            if user:
                user["permissions"] = await get_user_permissions(user)
                return await _apply_acting_entity(request, user)
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=401, detail="Token expired")
        except jwt.InvalidTokenError:
            raise HTTPException(status_code=401, detail="Invalid token")
    raise HTTPException(status_code=401, detail="Not authenticated")

def require_permission(permission: str):
    async def permission_checker(current_user: dict = Depends(get_current_user)):
        if not await check_permission(current_user, permission):
            raise HTTPException(
                status_code=403,
                detail=f"Permission denied: {permission} (account role: '{current_user.get('role')}'). Ask your Admin to correct this account's role in the Admin Panel.")
        return current_user
    return permission_checker
