import asyncio
import motor.motor_asyncio
import sys
sys.path.insert(0, '/app/backend')
from auth import hash_password
from datetime import datetime, timezone

client = motor.motor_asyncio.AsyncIOMotorClient('mongodb://localhost:27017')
db = client['test_database']

async def clean_and_setup():
    # 1. Delete ALL data except the super admin user and entities/geofence
    collections = ['employees', 'attendance', 'leave_requests', 'leave_policies', 
                   'leave_balances', 'salary_slips', 'payroll', 'payroll_structures',
                   'notices', 'events', 'audit_logs', 'face_registrations',
                   'generated_credentials', 'appraisals', 'goals', 'ld_activities',
                   'service_book', 'documents', 'essl_devices', 'essl_mappings']
    for col in collections:
        count = await db[col].count_documents({})
        await db[col].delete_many({})
        print(f'  Cleared {col}: {count} records')
    
    # Delete all users except super admin
    ne_filter = {"role": {"$ne": "super_admin"}}
    deleted = await db.users.delete_many(ne_filter)
    print(f'  Cleared non-admin users: {deleted.deleted_count}')
    
    # Keep entities and geofence configs
    entities = await db.entities.find({}, {'_id': 0}).to_list(10)
    print(f'  Entities preserved: {len(entities)}')
    for e in entities:
        print(f'    {e["entity_id"]} - {e["name"]}')
    
    geo = await db.geofence_configs.count_documents({})
    print(f'  Geofence configs preserved: {geo}')
    
    admin = await db.users.find_one({'role': 'super_admin'}, {'_id': 0, 'email': 1, 'name': 1})
    print(f'  Super Admin: {admin["email"]}')
    
    print()
    print('=== ALL DATA CLEARED. System is fresh. ===')
    print('Only super admin account and institute configs preserved.')
    print('You can now upload fresh employee data via CSV or add manually.')

asyncio.run(clean_and_setup())
