"""Seed a test HOD (Computer Science, Sanjay Ghodawat Junior College) for faculty appraisal tests."""
import asyncio, os, uuid, bcrypt
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
ENTITY = 'entity_a1b1dc51'
DEPT = 'Computer Science'
EMAIL = 'hod.cs@sginstitute.in'


async def main():
    c = AsyncIOMotorClient(os.environ['MONGO_URL'])
    db = c[os.environ['DB_NAME']]
    emp_id = 'emp_test_hodcs'
    await db.employees.update_one({"employee_id": emp_id}, {"$set": {
        "employee_id": emp_id, "employee_code": "EMPHODCS", "first_name": "Test", "last_name": "HOD CS",
        "email": EMAIL, "department": DEPT, "designation": "HOD", "entity_id": ENTITY,
        "date_of_joining": "2020-06-01", "date_of_birth": "1985-05-05", "is_active": True,
    }}, upsert=True)
    pwd = bcrypt.hashpw(b"hod123", bcrypt.gensalt()).decode()
    await db.users.update_one({"email": EMAIL}, {"$set": {
        "user_id": (await db.users.find_one({"email": EMAIL}, {"_id": 0, "user_id": 1}) or {}).get("user_id") or f"user_{uuid.uuid4().hex[:12]}",
        "email": EMAIL, "name": "Test HOD CS", "role": "hod", "department": DEPT,
        "entity_id": ENTITY, "password_hash": pwd, "is_active": True, "must_change_password": False,
        "status": "approved", "is_approved": True, "approval_status": "approved",
    }}, upsert=True)
    print("seeded", EMAIL, "/ hod123 ->", DEPT, ENTITY)

asyncio.run(main())
