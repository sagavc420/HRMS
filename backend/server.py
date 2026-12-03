from fastapi import FastAPI, APIRouter
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
import os
import logging
import asyncio
from pathlib import Path

from database import client, db, ensure_indexes

# Route modules
from routes.auth import router as auth_router
from routes.admin import router as admin_router
from routes.employees import router as employees_router
from routes.attendance import router as attendance_router
from routes.leaves import router as leaves_router
from routes.payroll import router as payroll_router
from routes.salary_reports import router as salary_reports_router
from routes.salary_templates import router as salary_templates_router
from routes.salary_excel_templates import router as salary_excel_templates_router
from routes.performance import router as performance_router
from routes.recruitment import router as recruitment_router
from routes.dashboard import router as dashboard_router
from routes.dashboard_executive import router as dashboard_exec_router
from routes.reports import router as reports_router
from routes.documents import router as documents_router
from routes.notices import router as notices_router
from routes.service_book import router as service_book_router
from routes.misc import router as misc_router
from routes.lnd import router as lnd_router
from routes.audit import router as audit_router
from routes.salary_revision import router as salary_revision_router
from routes.essl import router as essl_router
from routes.user_manual import router as user_manual_router
from routes.face import router as face_router
from routes.employee_corrections import router as employee_corrections_router
from routes.data_integrity import router as data_integrity_router
from routes.branches import router as branches_router
from routes.master_directory import router as master_directory_router
from routes.master_data import router as master_data_router
from routes.system_settings import router as system_settings_router
from routes.notifications import router as notifications_router, daily_jobs_loop
from routes.backup import router as backup_router
from routes.monthly_approval import router as monthly_approval_router
from routes.leave_types import router as leave_types_router
from routes.faculty_appraisal import router as faculty_appraisal_router
from routes.platform import router as platform_router, bootstrap_control_plane
from tenant_runtime import TenantResolverMiddleware

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = FastAPI(title="HRMS API", version="3.0.0")

api_router = APIRouter(prefix="/api")

# Include all route modules
api_router.include_router(auth_router)
api_router.include_router(admin_router)
api_router.include_router(employees_router)
api_router.include_router(monthly_approval_router)
api_router.include_router(attendance_router)
api_router.include_router(leave_types_router)
api_router.include_router(leaves_router)
api_router.include_router(payroll_router)
api_router.include_router(salary_reports_router)
api_router.include_router(salary_templates_router)
api_router.include_router(salary_excel_templates_router)
api_router.include_router(performance_router)
api_router.include_router(faculty_appraisal_router)
api_router.include_router(recruitment_router)
api_router.include_router(dashboard_router)
api_router.include_router(dashboard_exec_router)
api_router.include_router(reports_router)
api_router.include_router(documents_router)
api_router.include_router(notices_router)
api_router.include_router(service_book_router)
api_router.include_router(misc_router)
api_router.include_router(lnd_router)
api_router.include_router(audit_router)
api_router.include_router(salary_revision_router)
api_router.include_router(essl_router)
api_router.include_router(user_manual_router)
api_router.include_router(face_router)
api_router.include_router(employee_corrections_router)
api_router.include_router(data_integrity_router)
api_router.include_router(branches_router)
api_router.include_router(master_directory_router)
api_router.include_router(master_data_router)
api_router.include_router(system_settings_router)
api_router.include_router(backup_router)
api_router.include_router(notifications_router)
api_router.include_router(platform_router)

app.include_router(api_router)

import re as _cors_re

# CORS configuration
# Per spec, `allow_credentials=True` is INCOMPATIBLE with `allow_origins=["*"]` — browsers
# reject such responses. Use an explicit origin list OR a regex so credentials work properly.
_cors_origins_env = os.environ.get('CORS_ORIGINS', '*')
_cors_kwargs = {
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if _cors_origins_env.strip() == '*' or _cors_origins_env.strip() == '':
    # Permissive regex: any HTTPS origin + localhost for development.
    # Specifically covers sginstitute.in (and any subdomain), emergent preview / hosting domains.
    _cors_kwargs["allow_origin_regex"] = r"^(https://([a-zA-Z0-9-]+\.)*(sginstitute\.in|emergentagent\.com|emergent\.host)|http://localhost(:[0-9]+)?)$"
else:
    _cors_kwargs["allow_origins"] = [o.strip() for o in _cors_origins_env.split(',') if o.strip()]

app.add_middleware(CORSMiddleware, **_cors_kwargs)

# Bind each /api request to its tenant database (added last ⇒ outermost, so the
# ContextVar it sets is visible to CORS and every route). Must stay a plain ASGI
# middleware for the ContextVar to propagate into the handler.
app.add_middleware(TenantResolverMiddleware)

@app.on_event("startup")
async def startup_db():
    await ensure_indexes()
    try:
        await bootstrap_control_plane()
    except Exception as e:
        logging.error(f"control-plane bootstrap failed: {e}")
    # Self-heal: the system must always have a super admin. If none exists
    # (e.g. the owner account was accidentally demoted), restore the owner.
    try:
        n = await db.users.count_documents({"role": "super_admin"})
        if n == 0:
            r = await db.users.update_one(
                {"email": "sagar.chavan@sginstitute.in"},
                {"$set": {"role": "super_admin", "is_active": True}})
            if r.modified_count:
                logging.warning("SELF-HEAL: restored super_admin role to sagar.chavan@sginstitute.in")
    except Exception as e:
        logging.error(f"super-admin self-heal check failed: {e}")
    try:
        from helpers.migrate_month_days import migrate_month_days_divisor
        await migrate_month_days_divisor()
    except Exception as e:
        logging.error(f"month-days divisor migration failed: {e}")
    asyncio.create_task(daily_jobs_loop())

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
