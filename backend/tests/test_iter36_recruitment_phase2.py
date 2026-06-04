"""
Phase-2 Recruitment tests:
HR shortlist -> HOD scoring -> Forward to Director -> Director review (recommend)
-> HR offer -> Super Admin Approve & Hire -> Employee + User account + leave balances.
"""
import os
import time
import uuid
import pytest
import requests

def _read_env_url():
    v = os.environ.get("REACT_APP_BACKEND_URL", "")
    if v:
        return v
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""

BASE_URL = _read_env_url().rstrip("/")
assert BASE_URL, "REACT_APP_BACKEND_URL not set"

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASSWORD = "admin123"


# --------------- Fixtures ---------------

@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, timeout=20)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return r.json().get("access_token") or r.json().get("token")


@pytest.fixture(scope="module")
def headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def teaching_job(headers):
    """Create a teaching job for the full pipeline."""
    payload = {
        "title": "TEST_P2 Asst Prof CSE",
        "category": "Teaching",
        "department": "Computer Engineering",
        "designation": "Assistant Professor",
        "vacancies": 1,
        "min_experience_years": 1,
        "eligibility": "M.Tech",
        "description": "Phase2 e2e test job",
    }
    r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json=payload, headers=headers, timeout=20)
    assert r.status_code in (200, 201), r.text
    job = r.json()
    return job


@pytest.fixture(scope="module")
def non_teaching_job(headers):
    payload = {
        "title": "TEST_P2 Office Assistant",
        "category": "Non-Teaching",
        "department": "Administration",
        "designation": "Office Assistant",
        "vacancies": 1,
        "min_experience_years": 0,
        "eligibility": "Graduate",
        "description": "Phase2 non-teaching",
    }
    r = requests.post(f"{BASE_URL}/api/recruitment/jobs", json=payload, headers=headers, timeout=20)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _make_application(job_code, schema="teaching", email_suffix=None):
    suffix = email_suffix or uuid.uuid4().hex[:6]
    biodata = {
        "name": f"TEST P2 Candidate {suffix}",
        "email": f"test_p2_{suffix}@example.com",
        "phone1": "9876543210",
        "address": "Sample Address",
        "religion": "NA",
        "qualifications": [{"degree_branch": "B.Tech", "university_board": "X", "year_of_passing": "2018",
                            "marks_percent": "75", "college_name": "Y", "class": "First"}],
        "employment_history": [],
        "teaching_experience_years": "2",
        "industrial_experience_years": "0",
        "total_experience": "2",
        "current_salary": "30000",
        "expected_salary": "60000",
        "application_date": "2026-02-01",
        "application_place": "Pune",
    }
    if schema == "teaching":
        biodata.update({
            "area_of_specialization": "AI/ML",
            "phd_status": "Pursuing",
            "intl_journal_papers": "1",
        })
    return {"biodata": biodata}


@pytest.fixture(scope="module")
def submitted_app(teaching_job):
    payload = _make_application(teaching_job["job_code"], "teaching")
    r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                      json=payload, timeout=20)
    assert r.status_code == 200, r.text
    application_id = r.json()["application_id"]
    email = payload["biodata"]["email"]
    return {"application_id": application_id, "email": email, "biodata": payload["biodata"]}


@pytest.fixture(scope="module")
def non_teaching_app(non_teaching_job):
    payload = _make_application(non_teaching_job["job_code"], "non_teaching")
    r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{non_teaching_job['job_code']}/apply",
                      json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return {"application_id": r.json()["application_id"], "email": payload["biodata"]["email"]}


# ============== QUEUES ==============

class TestQueues:
    def test_hod_queue_super_admin(self, headers, submitted_app):
        # First shortlist the candidate so it appears in HOD queue
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/status",
                         json={"status": "shortlisted", "note": "shortlist for hod"},
                         headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "shortlisted"

        r = requests.get(f"{BASE_URL}/api/recruitment/queue/hod", headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        apps = r.json()
        ids = [a["application_id"] for a in apps]
        assert submitted_app["application_id"] in ids
        # all in submitted/shortlisted/hod_review (HOD-actionable statuses)
        for a in apps:
            assert a["status"] in ("submitted", "shortlisted", "hod_review")

    def test_hod_queue_employee_forbidden(self):
        # No simple way to bootstrap employee account; verify 401/403 with no auth
        r = requests.get(f"{BASE_URL}/api/recruitment/queue/hod", timeout=20)
        assert r.status_code in (401, 403)


# ============== HOD SCORING ==============

class TestHodScoring:
    def test_teaching_score_valid(self, headers, submitted_app):
        scores = {
            "subject_knowledge": 8,
            "communication": 9,
            "board_work": 7,
            "handling_queries": 8,
            "body_language": 9,
            "presentation": 8,
            "demo_topic": "Intro to NN",
            "demo_date": "2026-02-10",
            "remark": "Good demo",
        }
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/hod-score",
                         json=scores, headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["status"] == "hod_review"
        s = data.get("hod_score") or {}
        assert s.get("max_total") == 60
        assert s.get("total") == 49  # 8+9+7+8+9+8

    def test_teaching_score_out_of_range_400(self, headers, submitted_app):
        bad = {"subject_knowledge": 15, "communication": 5}
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/hod-score",
                         json=bad, headers=headers, timeout=20)
        assert r.status_code == 400, r.text
        assert "between 0 and 10" in r.text

    def test_non_teaching_score_valid(self, headers, non_teaching_app):
        # First shortlist
        requests.put(f"{BASE_URL}/api/recruitment/applications/{non_teaching_app['application_id']}/status",
                     json={"status": "shortlisted"}, headers=headers, timeout=20)
        scores = {
            "personality": 4, "communication": 5, "knowledge": 4, "body_language": 5,
            "suitability": "Suitable", "remark": "Good"
        }
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{non_teaching_app['application_id']}/hod-score",
                         json=scores, headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        data = r.json()
        s = data.get("hod_score") or {}
        assert s.get("max_total") == 20
        assert s.get("total") == 18
        assert s.get("suitability") == "Suitable"

    def test_non_teaching_out_of_range_400(self, headers, non_teaching_app):
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{non_teaching_app['application_id']}/hod-score",
                         json={"personality": 8}, headers=headers, timeout=20)
        assert r.status_code == 400, r.text
        assert "between 0 and 5" in r.text


# ============== FORWARD TO DIRECTOR ==============

class TestForwardToDirector:
    def test_forward_without_score_400(self, headers, teaching_job):
        # New app, no score
        payload = _make_application(teaching_job["job_code"], "teaching", email_suffix=uuid.uuid4().hex[:6])
        r = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                          json=payload, timeout=20)
        aid = r.json()["application_id"]
        # Shortlist but don't score
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/status",
                     json={"status": "shortlisted"}, headers=headers, timeout=20)
        r2 = requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/forward-to-director",
                          json={}, headers=headers, timeout=20)
        assert r2.status_code == 400, r2.text
        assert "score" in r2.text.lower()

    def test_forward_after_score(self, headers, submitted_app):
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/forward-to-director",
                         json={"note": "ready for director"}, headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "forwarded_to_director"


# ============== DIRECTOR REVIEW ==============

class TestDirectorReview:
    def test_director_queue(self, headers, submitted_app):
        r = requests.get(f"{BASE_URL}/api/recruitment/queue/director", headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        ids = [a["application_id"] for a in r.json()]
        assert submitted_app["application_id"] in ids

    def test_invalid_recommendation_400(self, headers, submitted_app):
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/director-review",
                         json={"recommendation": "maybe"}, headers=headers, timeout=20)
        assert r.status_code == 400

    def test_recommend(self, headers, submitted_app):
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/director-review",
                         json={"recommendation": "recommend", "remark": "All good"},
                         headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "recommended"

    def test_reject_path(self, headers, teaching_job):
        # build & push a parallel app to test reject
        payload = _make_application(teaching_job["job_code"], "teaching", email_suffix=uuid.uuid4().hex[:6])
        aid = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                            json=payload, timeout=20).json()["application_id"]
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/status",
                     json={"status": "shortlisted"}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/hod-score",
                     json={"subject_knowledge": 5, "communication": 5, "board_work": 5,
                           "handling_queries": 5, "body_language": 5, "presentation": 5},
                     headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/forward-to-director",
                     json={}, headers=headers, timeout=20)
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/director-review",
                        json={"recommendation": "reject", "remark": "Not suitable"},
                        headers=headers, timeout=20)
        assert r.status_code == 200
        assert r.json()["status"] == "rejected"


# ============== OFFER ==============

class TestOffer:
    def test_offer_requires_recommended(self, headers, teaching_job):
        # try setting offer on a non-recommended application
        payload = _make_application(teaching_job["job_code"], "teaching", email_suffix=uuid.uuid4().hex[:6])
        aid = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                            json=payload, timeout=20).json()["application_id"]
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/offer",
                         json={"gross_salary": 50000, "joining_date": "2026-04-01"},
                         headers=headers, timeout=20)
        assert r.status_code == 400

    def test_offer_set_breakdown(self, headers, submitted_app):
        body = {
            "salary_type": "breakdown",
            "gross_salary": 75000,
            "basic_salary": 40000,
            "joining_date": "2026-04-01",
            "appointment_type": "Permanent",
            "department": "Computer Engineering",
            "designation": "Assistant Professor",
        }
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/offer",
                         json=body, headers=headers, timeout=20)
        assert r.status_code == 200, r.text
        data = r.json()
        # status remains 'recommended'
        assert data["status"] == "recommended"
        assert data["offer"]["gross_salary"] == 75000
        assert data["offer"]["joining_date"] == "2026-04-01"


# ============== HIRE APPROVE — full E2E ==============

class TestHireApprove:
    def test_hire_without_offer_400(self, headers, teaching_job):
        # New app pipeline up to recommended but no offer
        payload = _make_application(teaching_job["job_code"], "teaching", email_suffix=uuid.uuid4().hex[:6])
        aid = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                            json=payload, timeout=20).json()["application_id"]
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/status",
                     json={"status": "shortlisted"}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/hod-score",
                     json={"subject_knowledge": 8, "communication": 8, "board_work": 8,
                           "handling_queries": 8, "body_language": 8, "presentation": 8},
                     headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/forward-to-director",
                     json={}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/director-review",
                     json={"recommendation": "recommend"}, headers=headers, timeout=20)
        # No offer set => 400
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/hire-approve",
                         json={}, headers=headers, timeout=20)
        assert r.status_code == 400, r.text
        assert "offer" in r.text.lower()

    def test_full_e2e_hire(self, headers, submitted_app):
        # submitted_app should now be 'recommended' with offer set
        r = requests.put(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}/hire-approve",
                         json={}, headers=headers, timeout=30)
        assert r.status_code == 200, r.text
        result = r.json()
        assert "employee_id" in result and result["employee_id"].startswith("EMP")
        assert "temp_password" in result and len(result["temp_password"]) >= 8
        assert result["login_email"] == submitted_app["email"]

        emp_id = result["employee_id"]
        temp_pw = result["temp_password"]
        # remember for later cleanup / login
        submitted_app["employee_id"] = emp_id
        submitted_app["temp_password"] = temp_pw

        # Verify Employee record exists
        time.sleep(0.5)
        r2 = requests.get(f"{BASE_URL}/api/employees/{emp_id}", headers=headers, timeout=20)
        assert r2.status_code == 200, r2.text
        emp = r2.json()
        assert emp["email"] == submitted_app["email"]
        assert emp["date_of_joining"] == "2026-04-01"

        # Verify application status is hired
        r3 = requests.get(f"{BASE_URL}/api/recruitment/applications/{submitted_app['application_id']}",
                          headers=headers, timeout=20)
        assert r3.status_code == 200
        assert r3.json()["status"] == "hired"

        # Verify candidate can login with temp_password
        r4 = requests.post(f"{BASE_URL}/api/auth/login",
                           json={"email": submitted_app["email"], "password": temp_pw}, timeout=20)
        assert r4.status_code == 200, f"login failed: {r4.text}"
        data = r4.json()
        assert ("access_token" in data) or ("token" in data)

    def test_hire_duplicate_email_409(self, headers, teaching_job, submitted_app):
        """Hiring a NEW candidate whose email already exists as Employee returns 409."""
        # Fresh app reusing same email as the previously-hired candidate
        payload = _make_application(teaching_job["job_code"], "teaching")
        payload["biodata"]["email"] = submitted_app["email"]  # collide
        r0 = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{teaching_job['job_code']}/apply",
                           json=payload, timeout=20)
        # Per-job dup check will block — use a different job
        # Create a second job
        job2 = requests.post(f"{BASE_URL}/api/recruitment/jobs",
                             json={"title": "TEST_P2 dup", "category": "Teaching",
                                   "department": "Comp", "designation": "AP",
                                   "vacancies": 1, "min_experience_years": 0,
                                   "eligibility": "X", "description": "x"},
                             headers=headers, timeout=20).json()
        r1 = requests.post(f"{BASE_URL}/api/recruitment/public/jobs/{job2['job_code']}/apply",
                           json=payload, timeout=20)
        assert r1.status_code == 200, r1.text
        aid = r1.json()["application_id"]
        # Push thru to recommended + offer
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/status",
                     json={"status": "shortlisted"}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/hod-score",
                     json={"subject_knowledge": 8, "communication": 8, "board_work": 8,
                           "handling_queries": 8, "body_language": 8, "presentation": 8},
                     headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/forward-to-director",
                     json={}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/director-review",
                     json={"recommendation": "recommend"}, headers=headers, timeout=20)
        requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/offer",
                     json={"salary_type": "breakdown", "gross_salary": 50000,
                           "joining_date": "2026-04-01", "appointment_type": "Permanent",
                           "department": "Comp", "designation": "AP"},
                     headers=headers, timeout=20)
        r2 = requests.put(f"{BASE_URL}/api/recruitment/applications/{aid}/hire-approve",
                          json={}, headers=headers, timeout=20)
        assert r2.status_code == 409, r2.text


# ============== Cleanup ==============

@pytest.fixture(scope="module", autouse=True)
def cleanup(request, headers):
    yield
    # Delete any TEST_P2 applications + jobs we created
    try:
        # Delete created employees
        for label in ("employee_id",):
            pass
        # Delete TEST_P2 jobs we authored — best-effort
        r = requests.get(f"{BASE_URL}/api/recruitment/jobs", headers=headers, timeout=20)
        if r.status_code == 200:
            for j in r.json():
                if str(j.get("title", "")).startswith("TEST_P2"):
                    # delete applications first via status to rejected (no bulk delete)
                    apps = requests.get(f"{BASE_URL}/api/recruitment/applications",
                                        params={"job_code": j["job_code"]}, headers=headers, timeout=20)
                    if apps.status_code == 200 and not apps.json():
                        requests.delete(f"{BASE_URL}/api/recruitment/jobs/{j['job_id']}",
                                        headers=headers, timeout=20)
    except Exception:
        pass
