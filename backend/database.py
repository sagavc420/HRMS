from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
from pathlib import Path
import os

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(
    mongo_url,
    maxPoolSize=200,
    minPoolSize=10,
    maxIdleTimeMS=30000,
    connectTimeoutMS=5000,
    serverSelectionTimeoutMS=5000,
)
db = client[os.environ['DB_NAME']]


async def ensure_indexes():
    """Create database indexes for performance."""
    await db.users.create_index("email", unique=True, background=True)
    await db.users.create_index("user_id", unique=True, background=True)
    await db.employees.create_index("email", background=True)
    await db.employees.create_index("employee_id", unique=True, background=True)
    await db.employees.create_index("entity_id", background=True)
    await db.attendance.create_index([("employee_id", 1), ("date", 1)], background=True)
    await db.attendance.create_index("date", background=True)
    await db.leave_requests.create_index("employee_id", background=True)
    await db.leave_requests.create_index("status", background=True)
    await db.geofence_configs.create_index("entity_id", unique=True, background=True)
    await db.audit_logs.create_index("created_at", background=True)
    await db.face_registrations.create_index("employee_id", background=True)
    await db.face_registrations.create_index([("employee_id", 1), ("status", 1)], background=True)
