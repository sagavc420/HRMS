"""Iteration 35 — Phase-1 QR Recruitment module
Covers:
- POST /api/recruitment/jobs (HR creates; employee 403)
- GET /api/recruitment/jobs (list + applications_count)
- PUT /api/recruitment/jobs/{job_id} (toggle status)
- DELETE /api/recruitment/jobs/{job_id} (allowed when 0 apps, 400 when apps exist)
- GET /api/recruitment/public/jobs/{job_code} (no auth, 410 when closed)
- GET /api/recruitment/public/jobs/{job_code}/qr (no auth, image/png)
- POST /api/recruitment/public/jobs/{job_code}/apply (valid, duplicate 409, missing fields 400)
- GET /api/recruitment/applications (filters)
- GET /api/recruitment/applications-export (xlsx)
- PUT /api/recruitment/applications/{id}/status (stage_history grows)
"""
import os
import io
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASSWORD = "admin123"


@pytest.fixture(scope="module")
def hr_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=30)
    assert r.status_code == 200, f"Admin login failed: {r.status_code} {r.text}"
    tok = r.json().get("token") or r.json().get("access_token")
    assert tok, f"No token in login response: {r.json()}"
    return tok


@pytest.fixture(scope="module")
def hr_headers(hr_token):
    return {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def employee_token(hr_headers):
    """Create a fresh employee user and return its token."""
    suffix = uuid.uuid4().hex[:6]
    email = f"TEST_emp_{suffix}@sginstitute.in"
    password = "Employee@123"
    payload = {
        "email": email,
        "password": password,
        "name": f"Test Emp {suffix}",
        "role": "employee",
    }
    r = requests.post(f"{BASE_URL}/api/auth/register", json=payload, headers=hr_headers, timeout=30)
    if r.status_code not in (200, 201):
        # try direct user creation API if register isn't available
        r2 = requests.post(f"{BASE_URL}/api/users", json=payload, headers=hr_headers, timeout=30)
        if r2.status_code not in (200, 201):
            pytest.skip(f"Could not create employee user: register={r.status_code} users={r2.status_code} {r2.text}")
    # approve user if needed (super_admin can approve)
    login = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    if login.status_code != 200:
        pytest.skip(f"Employee login failed: {login.status_code} {login.text}")
    return login.json().get("token") or login.json().get("access_token")


# ---------------- TEST DATA HOLDER ----------------

state = {"job_id": None, "job_code": None, "app_id": None}


# ---------------- TESTS ----------------

class TestRecruitmentJobsCRUD:
    def test_create_job_teaching(self, hr_headers):
        body = {
            "title": f"TEST_AssistantProf_{uuid.uuid4().hex[:5]}",
            "category": "Teaching",
            "department": "Computer Engineering",
            "designation": "Assistant Professor",
            "vacancies": 2,
            "min_experience_years": 2,
            "pay_scale": "Level-10",
            "eligibility": "M.Tech with NET",
            "description": "Teaching faculty position",
            "deadline": "2026-12-31",
        }
        r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json=body, headers=hr_headers, timeout=30)
        assert r.status_code == 200, r.text
        j = r.json()
        assert "job_id" in j and "job_code" in j
        assert len(j["job_code"]) == 8
        assert j["schema"] == "teaching"
        assert j["apply_url"].endswith(f"/apply/{j['job_code']}")
        assert j["status"] == "active"
        state["job_id"] = j["job_id"]
        state["job_code"] = j["job_code"]

    def test_create_job_non_teaching_schema(self, hr_headers):
        body = {"title": "TEST_LabAsst", "category": "Technical", "department": "Lab"}
        r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json=body, headers=hr_headers, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json()["schema"] == "non_teaching"

    def test_create_job_bad_category(self, hr_headers):
        r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json={"title": "X", "category": "Foo"}, headers=hr_headers, timeout=30)
        assert r.status_code == 400

    def test_employee_cannot_create_job(self, employee_token):
        h = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json={"title": "X", "category": "Teaching"}, headers=h, timeout=30)
        assert r.status_code == 403, f"Expected 403 got {r.status_code}: {r.text}"

    def test_list_jobs_has_count(self, hr_headers):
        r = requests.get(f"{BASE_URL}/api/recruitment/jobs", headers=hr_headers, timeout=30)
        assert r.status_code == 200
        jobs = r.json()
        assert isinstance(jobs, list) and len(jobs) > 0
        assert all("applications_count" in j for j in jobs)
        assert any(j["job_code"] == state["job_code"] for j in jobs)

    def test_update_job_toggle_status(self, hr_headers):
        # close
        r = requests.put(f"{BASE_URL}/api/recruitment/jobs/{state['job_id']}", json={"status": "closed"}, headers=hr_headers, timeout=30)
        assert r.status_code == 200 and r.json()["status"] == "closed"
        # public detail should be 410 now
        r2 = requests.get(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}", timeout=30)
        assert r2.status_code == 410
        # re-open
        r3 = requests.put(f"{BASE_URL}/api/recruitment/jobs/{state['job_id']}", json={"status": "active"}, headers=hr_headers, timeout=30)
        assert r3.status_code == 200 and r3.json()["status"] == "active"


class TestPublicEndpoints:
    def test_public_job_no_auth(self):
        r = requests.get(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}", timeout=30)
        assert r.status_code == 200
        d = r.json()
        assert d["job_code"] == state["job_code"]
        assert d["schema"] == "teaching"
        assert d["status"] == "active"

    def test_public_qr_png(self):
        r = requests.get(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}/qr", timeout=30)
        assert r.status_code == 200
        assert r.headers.get("content-type", "").startswith("image/png")
        assert len(r.content) > 200
        assert r.content[:8] == b"\x89PNG\r\n\x1a\n"

    def test_public_apply_missing_fields(self):
        r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}/apply",
                          json={"biodata": {"name": "John"}}, timeout=30)
        assert r.status_code == 400

    def test_public_apply_success(self):
        email = f"test_apply_{uuid.uuid4().hex[:6]}@example.com"
        bio = {
            "name": "TEST Candidate One", "email": email, "phone1": "9999999999",
            "post_applied": "Assistant Professor", "address": "Pune", "religion": "Hindu",
            "caste_category": "Open", "area_of_specialization": "AI/ML",
            "phd_status": "Pursuing", "books_published": 1, "intl_journal_papers": 3,
            "qualifications": [{"degree_branch": "M.Tech CSE", "university_board": "SPPU",
                                "year_of_passing": "2018", "marks_percent": "78", "college_name": "COEP", "class": "First"}],
            "employment_history": [{"employer": "ABC College", "designation": "Lecturer",
                                    "from_date": "2018-06-01", "to_date": "2022-05-31",
                                    "gross_salary": "60000", "reason_for_leaving": "Growth", "place": "Pune"}],
            "current_salary": "60000", "expected_salary": "80000",
            "application_date": "2026-01-15", "application_place": "Pune",
        }
        r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}/apply",
                          json={"biodata": bio}, timeout=30)
        assert r.status_code == 200, r.text
        d = r.json()
        assert "application_id" in d
        state["app_id"] = d["application_id"]
        state["candidate_email"] = email

    def test_public_apply_duplicate(self):
        bio = {"name": "DUP", "email": state["candidate_email"], "phone1": "9999999999"}
        r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{state['job_code']}/apply",
                          json={"biodata": bio}, timeout=30)
        assert r.status_code == 409


class TestHRApplicationsView:
    def test_list_applications_filter_jobcode(self, hr_headers):
        r = requests.get(f"{BASE_URL}/api/recruitment/applications",
                         params={"job_code": state["job_code"]}, headers=hr_headers, timeout=30)
        assert r.status_code == 200
        apps = r.json()
        assert isinstance(apps, list) and len(apps) >= 1
        assert any(a["application_id"] == state["app_id"] for a in apps)

    def test_list_applications_filter_category(self, hr_headers):
        r = requests.get(f"{BASE_URL}/api/recruitment/applications",
                         params={"category": "Teaching"}, headers=hr_headers, timeout=30)
        assert r.status_code == 200
        for a in r.json():
            assert a["category"] == "Teaching"

    def test_update_application_status(self, hr_headers):
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{state['app_id']}/status",
                         json={"status": "shortlisted", "note": "Good profile"},
                         headers=hr_headers, timeout=30)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["status"] == "shortlisted"
        assert len(d["stage_history"]) >= 2

    def test_applications_export_xlsx(self, hr_headers):
        r = requests.get(f"{BASE_URL}/api/recruitment/applications-export", headers=hr_headers, timeout=60)
        assert r.status_code == 200
        ctype = r.headers.get("content-type", "")
        assert "spreadsheetml.sheet" in ctype, f"got {ctype}"
        assert len(r.content) > 1000
        # PK zip header
        assert r.content[:2] == b"PK"


class TestJobDelete:
    def test_delete_with_applications_blocked(self, hr_headers):
        r = requests.delete(f"{BASE_URL}/api/recruitment/jobs/{state['job_id']}", headers=hr_headers, timeout=30)
        assert r.status_code == 400

    def test_delete_empty_job(self, hr_headers):
        # create an empty job, delete it
        body = {"title": "TEST_ToDelete", "category": "Admin"}
        r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json=body, headers=hr_headers, timeout=30)
        assert r.status_code == 200
        jid = r.json()["job_id"]
        rd = requests.delete(f"{BASE_URL}/api/recruitment/jobs/{jid}", headers=hr_headers, timeout=30)
        assert rd.status_code == 200, rd.text


# ---------------- CLEANUP ----------------

@pytest.fixture(scope="module", autouse=True)
def _cleanup(hr_headers):
    yield
    # Best-effort cleanup of TEST_ jobs that have no applications
    try:
        r = requests.get(f"{BASE_URL}/api/recruitment/jobs", headers=hr_headers, timeout=30)
        for j in r.json():
            if j.get("title", "").startswith("TEST_") and j.get("applications_count", 0) == 0:
                requests.delete(f"{BASE_URL}/api/recruitment/jobs/{j['job_id']}", headers=hr_headers, timeout=15)
    except Exception:
        pass
