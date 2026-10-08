"""
Iter 89 — Editable Employee Master grid.

Covers: the master-grid payload (every field + live salary calc + options + lock state),
single and bulk cell saves in one request, automatic `gross_salary` recomputation,
field/permission validation, and the two lock levels (per-row padlock + whole table).
"""
import os

import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "http://localhost:8001").rstrip("/")
API = f"{BASE_URL}/api"
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
HOD = {"email": "hod.cse@sginstitute.in", "password": "hod123"}

ENTITY = "entity_mg89"
E1, E2, E3 = "EMP_MG89A", "EMP_MG89B", "EMP_MG89C"


def _db():
    from dotenv import load_dotenv
    load_dotenv("/app/backend/.env")
    return MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


def _wipe(db):
    db.entities.delete_many({"entity_id": ENTITY})
    db.employees.delete_many({"employee_id": {"$in": [E1, E2, E3]}})
    db.employee_master_locks.delete_many({"entity_id": ENTITY})


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{API}/auth/login", json=SUPER)
    assert r.status_code == 200, r.text
    s.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
    return s


@pytest.fixture(scope="module", autouse=True)
def seed():
    db = _db()
    _wipe(db)
    db.entities.insert_one({"entity_id": ENTITY, "name": "Master Grid Institute", "code": "MG89",
                            "type": "Institute", "level": 1, "ancestors": []})
    db.employees.insert_many([
        {"employee_id": E1, "entity_id": ENTITY, "first_name": "Anita", "middle_name": "R",
         "last_name": "Deshmukh", "email": "mg89a@example.com", "gender": "female",
         "category": "Assistant Professor", "department": "CSE", "designation": "Asst Professor",
         "date_of_joining": "2020-06-01", "appointment_type": "Permanent", "is_active": True,
         "salary_type": "breakdown", "basic_salary": 40000, "agp": 8000, "da_percentage": 46,
         "special_allowance": 2000, "pf_applicable": True, "pt_applicable": True,
         "display_order": 1},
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
    yield
    _wipe(_db())


def _grid(admin):
    r = admin.get(f"{API}/employees/master-grid?entity_id={ENTITY}")
    assert r.status_code == 200, r.text
    d = r.json()
    return d, {x["employee_id"]: x for x in d["rows"]}


def _save(admin, changes, lock_after=False):
    return admin.post(f"{API}/employees/master-grid/save",
                      json={"changes": changes, "lock_after": lock_after})


class TestGridPayload:
    def test_rows_fields_and_options(self, admin):
        d, by = _grid(admin)
        assert d["count"] == 3
        assert d["can_edit"] is True and d["can_edit_salary"] is True
        assert d["lock"]["locked"] is False
        assert [r["employee_id"] for r in d["rows"]] == [E1, E2, E3]      # display_order
        assert "CSE" in d["options"]["departments"] and "Admin" in d["options"]["departments"]
        assert "Permanent" in d["options"]["appointment_types"]
        row = by[E1]
        for f in ("first_name", "middle_name", "email", "gender", "category", "department",
                  "designation", "appointment_type", "basic_salary", "da_percentage",
                  "pf_applicable", "display_order", "is_active"):
            assert f in row, f
        assert "profile_picture" not in row                                # kept out of the grid

    def test_live_calc_matches_payroll_formulas(self, admin):
        _, by = _grid(admin)
        # Teaching, DA% regime: GB 48000, DA 46% = 22080, HRA 10% = 4800, CLA 800
        a = by[E1]["calc"]
        assert a["gross_basic"] == 48000
        assert a["da_amount"] == 22080
        assert a["hra_amount"] == 4800
        assert a["cla_amount"] == 800
        assert a["gross_salary"] == 48000 + 22080 + 4800 + 800 + 2000
        assert a["pf_amount"] == 1800                      # 12% capped at the 15000 ceiling
        assert a["pf_employer"] == 1950                    # 13% of 15000
        assert a["profession_tax_amount"] == 200           # female, gross > 25000
        assert a["net_salary"] == a["gross_salary"] - a["total_deductions"]
        # Non-teaching, fixed DA/HRA: CLA 400, PT slab 175 (gross 7501-10000)
        b = by[E2]["calc"]
        assert b["cla_amount"] == 400
        assert b["gross_salary"] == 9000 + 500 + 400 + 400     # 10300
        assert b["profession_tax_amount"] == 200               # male, gross > 10000
        assert b["pf_amount"] == 1140                      # 12% of 9500
        # Consolidated: no breakdown, ESIC auto 0.75% (gross <= 21000)
        c = by[E3]["calc"]
        assert c["gross_basic"] == 0 and c["da_amount"] == 0
        assert c["gross_salary"] == 18000
        assert c["pf_amount"] == 0
        assert c["esic_amount"] == 135                      # ceil(18000 * 0.0075)
        assert c["profession_tax_amount"] == 200            # male, gross > 10000
        assert c["net_salary"] == 18000 - 135 - 200


class TestIndividualAndBulkSave:
    def test_single_cell_edit_recomputes_gross(self, admin):
        r = _save(admin, [{"employee_id": E1, "fields": {"basic_salary": 42000}}])
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 1 and r.json()["failed"] == []
        _, by = _grid(admin)
        assert by[E1]["basic_salary"] == 42000
        assert by[E1]["calc"]["gross_basic"] == 50000
        assert by[E1]["calc"]["da_amount"] == 23000         # 46% of 50000
        assert by[E1]["gross_salary"] == by[E1]["calc"]["gross_salary"]   # stored == computed

    def test_bulk_edit_many_employees_one_request(self, admin):
        r = _save(admin, [
            {"employee_id": E1, "fields": {"da_percentage": 50, "bank_name": "SBI"}},
            {"employee_id": E2, "fields": {"da_percentage": 50, "bank_name": "SBI",
                                           "appointment_type": "Permanent"}},
            {"employee_id": E3, "fields": {"bank_name": "SBI", "blood_group": "O+"}},
        ])
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 3, r.text
        _, by = _grid(admin)
        assert all(by[e]["bank_name"] == "SBI" for e in (E1, E2, E3))
        assert by[E1]["calc"]["da_amount"] == 25000         # 50% of 50000
        assert by[E2]["appointment_type"] == "Permanent"
        assert by[E3]["blood_group"] == "O+"

    def test_flags_and_text_fields_are_editable(self, admin):
        r = _save(admin, [{"employee_id": E2, "fields": {
            "pf_applicable": False, "is_handicapped": True, "middle_name": "Suresh",
            "phone": "9890011223", "experience_years": 4.5, "late_check_in_after": "10:15",
        }}])
        assert r.status_code == 200, r.text
        _, by = _grid(admin)
        assert by[E2]["pf_applicable"] is False
        assert by[E2]["calc"]["pf_amount"] == 0
        assert by[E2]["calc"]["profession_tax_amount"] == 0     # handicapped → NIL
        assert by[E2]["middle_name"] == "Suresh"
        assert by[E2]["experience_years"] == 4.5
        assert by[E2]["late_check_in_after"] == "10:15"

    def test_rejects_unknown_and_invalid_values(self, admin):
        r = _save(admin, [{"employee_id": E1, "fields": {"employee_id": "HACK", "entity_id": "x"}}])
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 0
        assert "Not allowed to edit" in r.json()["failed"][0]["reason"]
        r = _save(admin, [{"employee_id": E1, "fields": {"basic_salary": "abcd"}}])
        assert r.json()["updated"] == 0 and r.json()["failed"]
        _, by = _grid(admin)
        assert by[E1]["employee_id"] == E1 and by[E1]["basic_salary"] == 42000

    def test_duplicate_email_is_refused(self, admin):
        r = _save(admin, [{"employee_id": E2, "fields": {"email": "mg89a@example.com"}}])
        assert r.status_code == 200, r.text
        assert r.json()["updated"] == 0
        assert "already belongs" in r.json()["failed"][0]["reason"]

    def test_empty_payload_is_rejected(self, admin):
        assert _save(admin, []).status_code == 400


class TestLocks:
    def test_row_lock_blocks_that_employee_only(self, admin):
        r = admin.post(f"{API}/employees/{E3}/row-lock", json={"locked": True})
        assert r.status_code == 200, r.text
        res = _save(admin, [{"employee_id": E3, "fields": {"consolidated_salary": 19000}},
                            {"employee_id": E1, "fields": {"hod_allowance": 1000}}])
        d = res.json()
        assert d["updated"] == 1
        assert d["failed"] and "locked" in d["failed"][0]["reason"].lower()
        _, by = _grid(admin)
        assert by[E3]["consolidated_salary"] == 18000       # untouched
        assert by[E1]["hod_allowance"] == 1000
        assert by[E3]["master_locked"] is True
        # the single-employee PUT must respect it too
        assert admin.put(f"{API}/employees/{E3}", json={"designation": "Senior Lecturer"}).status_code == 409
        assert admin.post(f"{API}/employees/{E3}/row-lock", json={"locked": False}).status_code == 200

    def test_table_lock_blocks_everything_until_unlocked(self, admin):
        assert admin.post(f"{API}/employees/master-lock",
                          json={"entity_id": ENTITY, "action": "lock"}).status_code == 200
        assert admin.get(f"{API}/employees/master-lock?entity_id={ENTITY}").json()["locked"] is True
        d = _save(admin, [{"employee_id": E1, "fields": {"basic_salary": 1}}]).json()
        assert d["updated"] == 0 and "LOCKED" in d["failed"][0]["reason"]
        assert admin.put(f"{API}/employees/{E1}", json={"phone": "123"}).status_code == 409
        assert admin.post(f"{API}/employees/master-lock",
                          json={"entity_id": ENTITY, "action": "unlock"}).status_code == 200
        assert _save(admin, [{"employee_id": E1, "fields": {"phone": "9000000001"}}]).json()["updated"] == 1

    def test_save_and_lock_in_one_action(self, admin):
        d = _save(admin, [{"employee_id": E2, "fields": {"bus": 250}}], lock_after=True).json()
        assert d["updated"] == 1 and d["locked"] is True
        assert "LOCKED" in d["message"]
        assert admin.get(f"{API}/employees/master-lock?entity_id={ENTITY}").json()["locked"] is True
        assert admin.post(f"{API}/employees/master-lock",
                          json={"entity_id": ENTITY, "action": "unlock"}).status_code == 200

    def test_lock_validation_and_permissions(self, admin):
        assert admin.post(f"{API}/employees/master-lock",
                          json={"entity_id": ENTITY, "action": "freeze"}).status_code == 400
        assert admin.post(f"{API}/employees/master-lock", json={"action": "lock"}).status_code == 400
        hod = requests.Session()
        hod.headers.update({"Content-Type": "application/json"})
        tok = hod.post(f"{API}/auth/login", json=HOD).json()["access_token"]
        hod.headers.update({"Authorization": f"Bearer {tok}"})
        assert hod.post(f"{API}/employees/master-lock",
                        json={"entity_id": ENTITY, "action": "lock"}).status_code == 403
        assert hod.post(f"{API}/employees/{E1}/row-lock", json={"locked": True}).status_code == 403
        assert hod.post(f"{API}/employees/master-grid/save",
                        json={"changes": [{"employee_id": E1, "fields": {"basic_salary": 1}}]}
                        ).status_code == 403
