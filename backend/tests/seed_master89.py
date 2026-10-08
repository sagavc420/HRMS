"""Seed / wipe the Iter-89 Employee Master grid demo institute.
Usage: python /app/backend/tests/seed_master89.py [seed|wipe]
"""
import sys

sys.path.insert(0, "/app/backend/tests")
from test_iter89_master_grid import _db, _wipe, ENTITY, E1, E2, E3  # noqa: E402

db = _db()
if (sys.argv[1] if len(sys.argv) > 1 else "seed") == "wipe":
    _wipe(db)
    print("wiped", ENTITY)
    raise SystemExit

_wipe(db)
db.entities.insert_one({"entity_id": ENTITY, "name": "Master Grid Institute", "code": "MG89",
                        "type": "Institute", "level": 1, "ancestors": []})
db.employees.insert_many([
    {"employee_id": E1, "entity_id": ENTITY, "first_name": "Anita", "middle_name": "R",
     "last_name": "Deshmukh", "email": "mg89a@example.com", "gender": "female",
     "category": "Assistant Professor", "department": "CSE", "designation": "Asst Professor",
     "date_of_joining": "2020-06-01", "appointment_type": "Permanent", "is_active": True,
     "salary_type": "breakdown", "basic_salary": 40000, "agp": 8000, "da_percentage": 46,
     "special_allowance": 2000, "pf_applicable": True, "pt_applicable": True, "display_order": 1},
    {"employee_id": E2, "entity_id": ENTITY, "first_name": "Bhushan", "last_name": "Kale",
     "email": "mg89b@example.com", "gender": "male", "category": "Non-Teaching",
     "department": "Admin", "designation": "Clerk", "date_of_joining": "2021-01-04",
     "appointment_type": "Contract", "is_active": True, "salary_type": "breakdown",
     "basic_salary": 9000, "agp": 0, "da": 500, "hra": 400, "pf_applicable": True,
     "pt_applicable": True, "display_order": 2},
    {"employee_id": E3, "entity_id": ENTITY, "first_name": "Chetan", "last_name": "Rao",
     "email": "mg89c@example.com", "gender": "male", "category": "Lecturer",
     "department": "Mech", "designation": "Lecturer", "date_of_joining": "2022-07-11",
     "appointment_type": "Adhoc", "is_active": True, "salary_type": "consolidated",
     "consolidated_salary": 18000, "esic_applicable": True, "pt_applicable": True,
     "display_order": 3},
])
print("seeded", ENTITY, E1, E2, E3)
