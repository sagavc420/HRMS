"""Platform control plane — the Pro Super Admin (VidyaHR platform owner).

Everything here talks to the CONTROL database (tenant registry + platform
admins), never to a tenant database. Tenant data lives in one database per
tenant; SGI is Tenant #1 and keeps its existing database untouched.
"""
from fastapi import APIRouter, HTTPException, Depends
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime, timezone, timedelta
import uuid
import re
import secrets as _secrets
import jwt

from database import (control_db, db_for_name, ensure_indexes, clear_tenant_cache,
                      DEFAULT_DB_NAME, SGI_TENANT_ID)
from auth import hash_password, verify_password
from config import JWT_SECRET, JWT_ALGORITHM, JWT_EXPIRATION_HOURS

router = APIRouter()
security = HTTPBearer(auto_error=False)

PLATFORM_OWNER_EMAIL = "admin@vidyahr.com"
_TENANT_STATUSES = ("active", "suspended", "paused")


# ==================== models ====================
class Branding(BaseModel):
    logo_url: str = ""
    primary_color: str = "#1e3a8a"
    accent_color: str = "#f59e0b"


class TenantContact(BaseModel):
    email: str = ""
    phone: str = ""
    website: str = ""


class TenantLanding(BaseModel):
    tagline: str = ""
    about: str = ""


class TenantCreate(BaseModel):
    name: str
    slug: str
    admin_email: str
    admin_password: Optional[str] = None
    show_public: bool = True
    branding: Branding = Field(default_factory=Branding)
    contact: TenantContact = Field(default_factory=TenantContact)
    landing: TenantLanding = Field(default_factory=TenantLanding)


class TenantUpdate(BaseModel):
    name: Optional[str] = None
    show_public: Optional[bool] = None
    branding: Optional[Branding] = None
    contact: Optional[TenantContact] = None
    landing: Optional[TenantLanding] = None


class StatusUpdate(BaseModel):
    status: str


class PlatformLogin(BaseModel):
    email: str
    password: str


# ==================== auth ====================
def _create_platform_token(admin_id: str, email: str) -> str:
    return jwt.encode({
        "admin_id": admin_id, "email": email, "is_platform": True,
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS),
    }, JWT_SECRET, algorithm=JWT_ALGORITHM)


async def get_platform_admin(credentials=Depends(security)) -> dict:
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")
    if not payload.get("is_platform"):
        raise HTTPException(status_code=403, detail="Platform access only")
    admin = await control_db.platform_admins.find_one({"admin_id": payload.get("admin_id")}, {"_id": 0})
    if not admin:
        raise HTTPException(status_code=401, detail="Platform account not found")
    return admin


@router.post("/platform/login")
async def platform_login(body: PlatformLogin):
    email = (body.email or "").strip().lower()
    admin = await control_db.platform_admins.find_one({"email": email}, {"_id": 0})
    if not admin or not verify_password(body.password, admin.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    token = _create_platform_token(admin["admin_id"], admin["email"])
    return {"access_token": token, "admin": {"email": admin["email"], "name": admin.get("name")}}


@router.get("/platform/me")
async def platform_me(admin: dict = Depends(get_platform_admin)):
    return {"email": admin["email"], "name": admin.get("name")}


# ==================== tenant management ====================
def _public_view(t: dict) -> dict:
    return {
        "tenant_id": t.get("tenant_id"),
        "slug": t.get("slug"),
        "name": t.get("name"),
        "status": t.get("status"),
        "show_public": t.get("show_public", False),
        "is_primary": t.get("is_primary", False),
        "db_name": t.get("db_name"),
        "admin_email": t.get("admin_email"),
        "branding": t.get("branding", {}),
        "contact": t.get("contact", {}),
        "landing": t.get("landing", {}),
        "created_at": t.get("created_at"),
        "updated_at": t.get("updated_at"),
    }


@router.get("/platform/tenants")
async def list_tenants(admin: dict = Depends(get_platform_admin)):
    docs = await control_db.tenants.find(
        {"status": {"$ne": "deleted"}}, {"_id": 0}).sort("created_at", 1).to_list(1000)
    return [_public_view(t) for t in docs]


@router.get("/platform/tenants/{tenant_id}")
async def get_tenant(tenant_id: str, admin: dict = Depends(get_platform_admin)):
    t = await control_db.tenants.find_one({"tenant_id": tenant_id}, {"_id": 0})
    if not t:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return _public_view(t)


@router.post("/platform/tenants")
async def create_tenant(body: TenantCreate, admin: dict = Depends(get_platform_admin)):
    slug = (body.slug or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,38}[a-z0-9]", slug):
        raise HTTPException(status_code=400, detail="Slug must be 3–40 chars: lowercase letters, numbers, hyphens.")
    if slug in ("platform", "public", "api", "login", "sgi") and slug != "sgi":
        raise HTTPException(status_code=400, detail="That slug is reserved.")
    if await control_db.tenants.find_one({"slug": slug}):
        raise HTTPException(status_code=400, detail="That slug is already taken.")
    admin_email = (body.admin_email or "").strip().lower()
    if not admin_email:
        raise HTTPException(status_code=400, detail="Tenant admin email is required.")

    admin_password = body.admin_password or _secrets.token_urlsafe(9)
    tenant_id = f"tenant_{uuid.uuid4().hex[:10]}"
    db_name = f"hrms_t_{slug}_{uuid.uuid4().hex[:6]}"

    # Provision the tenant's own blank HRMS database.
    tdb = db_for_name(db_name)
    await ensure_indexes(tdb)
    now = datetime.now(timezone.utc).isoformat()
    await tdb.users.insert_one({
        "user_id": f"user_{uuid.uuid4().hex[:12]}",
        "email": admin_email,
        "name": f"{body.name} Administrator",
        "role": "super_admin",
        "password_hash": hash_password(admin_password),
        "is_active": True, "is_approved": True, "approval_status": "approved",
        "entity_id": None, "custom_permissions": [], "revoked_permissions": [],
        "created_at": now,
    })

    doc = {
        "tenant_id": tenant_id, "slug": slug, "name": body.name.strip(),
        "db_name": db_name, "status": "active", "show_public": bool(body.show_public),
        "is_primary": False,
        "admin_email": admin_email,
        "branding": body.branding.model_dump(),
        "contact": body.contact.model_dump(),
        "landing": body.landing.model_dump(),
        "created_at": now, "updated_at": now,
    }
    await control_db.tenants.insert_one(doc)
    clear_tenant_cache()
    out = _public_view(doc)
    # The generated password is shown exactly once so the owner can hand it over.
    out["admin_password"] = admin_password
    return out


@router.put("/platform/tenants/{tenant_id}")
async def update_tenant(tenant_id: str, body: TenantUpdate, admin: dict = Depends(get_platform_admin)):
    t = await control_db.tenants.find_one({"tenant_id": tenant_id}, {"_id": 0})
    if not t:
        raise HTTPException(status_code=404, detail="Tenant not found")
    upd = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if body.name is not None:
        upd["name"] = body.name.strip()
    if body.show_public is not None:
        upd["show_public"] = bool(body.show_public)
    if body.branding is not None:
        upd["branding"] = body.branding.model_dump()
    if body.contact is not None:
        upd["contact"] = body.contact.model_dump()
    if body.landing is not None:
        upd["landing"] = body.landing.model_dump()
    await control_db.tenants.update_one({"tenant_id": tenant_id}, {"$set": upd})
    clear_tenant_cache()
    t.update(upd)
    return _public_view(t)


@router.put("/platform/tenants/{tenant_id}/status")
async def set_tenant_status(tenant_id: str, body: StatusUpdate, admin: dict = Depends(get_platform_admin)):
    status = (body.status or "").strip().lower()
    if status not in _TENANT_STATUSES:
        raise HTTPException(status_code=400, detail=f"Status must be one of {_TENANT_STATUSES}")
    t = await control_db.tenants.find_one({"tenant_id": tenant_id}, {"_id": 0})
    if not t:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if t.get("is_primary") and status != "active":
        raise HTTPException(status_code=400, detail="The primary tenant (SGI) cannot be suspended or paused.")
    await control_db.tenants.update_one(
        {"tenant_id": tenant_id},
        {"$set": {"status": status, "updated_at": datetime.now(timezone.utc).isoformat()}})
    clear_tenant_cache()
    return {"tenant_id": tenant_id, "status": status}


@router.delete("/platform/tenants/{tenant_id}")
async def delete_tenant(tenant_id: str, admin: dict = Depends(get_platform_admin)):
    t = await control_db.tenants.find_one({"tenant_id": tenant_id}, {"_id": 0})
    if not t:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if t.get("is_primary"):
        raise HTTPException(status_code=400, detail="The primary tenant (SGI) cannot be deleted.")
    # Soft delete: hide it everywhere but keep the database so it is recoverable.
    await control_db.tenants.update_one(
        {"tenant_id": tenant_id},
        {"$set": {"status": "deleted", "show_public": False,
                  "updated_at": datetime.now(timezone.utc).isoformat()}})
    clear_tenant_cache()
    return {"tenant_id": tenant_id, "deleted": True, "recoverable": True}


# ==================== public directory ====================
@router.get("/public/tenants")
async def public_tenant_directory():
    docs = await control_db.tenants.find(
        {"status": "active", "show_public": True}, {"_id": 0}).sort("name", 1).to_list(1000)
    return [{
        "slug": t.get("slug"), "name": t.get("name"),
        "branding": t.get("branding", {}),
        "landing": t.get("landing", {}),
    } for t in docs]


@router.get("/public/tenants/{slug}")
async def public_tenant(slug: str):
    t = await control_db.tenants.find_one({"slug": slug.strip().lower()}, {"_id": 0})
    if not t or t.get("status") == "deleted":
        raise HTTPException(status_code=404, detail="Workspace not found")
    return {
        "slug": t.get("slug"), "name": t.get("name"),
        "status": t.get("status"),
        "branding": t.get("branding", {}),
        "contact": t.get("contact", {}),
        "landing": t.get("landing", {}),
    }


# ==================== bootstrap (startup) ====================
async def bootstrap_control_plane():
    now = datetime.now(timezone.utc).isoformat()
    try:
        await control_db.tenants.create_index("tenant_id", unique=True, background=True)
        await control_db.tenants.create_index("slug", unique=True, background=True)
        await control_db.platform_admins.create_index("email", unique=True, background=True)
    except Exception:
        pass
    # Register SGI as Tenant #1 pointing at the EXISTING database (never touched).
    if not await control_db.tenants.find_one({"tenant_id": SGI_TENANT_ID}):
        await control_db.tenants.insert_one({
            "tenant_id": SGI_TENANT_ID, "slug": "sgi",
            "name": "Sanjay Ghodawat Institute",
            "db_name": DEFAULT_DB_NAME, "status": "active",
            "show_public": True, "is_primary": True,
            "admin_email": "sagar.chavan@sginstitute.in",
            "branding": {"logo_url": "", "primary_color": "#1e3a8a", "accent_color": "#f59e0b"},
            "contact": {}, "landing": {"tagline": "Human Resource Management System", "about": ""},
            "created_at": now, "updated_at": now,
        })
    # Seed the platform owner (Pro Super Admin). Password is a documented temp
    # value the owner changes after first login.
    if not await control_db.platform_admins.find_one({"email": PLATFORM_OWNER_EMAIL}):
        await control_db.platform_admins.insert_one({
            "admin_id": f"padmin_{uuid.uuid4().hex[:10]}",
            "email": PLATFORM_OWNER_EMAIL,
            "name": "VidyaHR Platform Owner",
            "password_hash": hash_password("VidyaHR@2026"),
            "created_at": now,
        })
    clear_tenant_cache()
