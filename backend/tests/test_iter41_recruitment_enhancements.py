"""Iteration 41 — Recruitment enhancements (multi-dept jobs, resume upload, recommendation PDF)."""
import os
import uuid
import base64
import pytest
import requests


def _env():
    env_path = "/app/frontend/.env"
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
                    break


_env()
BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
SUPER_EMAIL = "sagar.chavan@sginstitute.in"
SUPER_PASS = "admin123"


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": SUPER_EMAIL, "password": SUPER_PASS}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def multi_dept_job(super_token):
    suffix = uuid.uuid4().hex[:6]
    payload = {
        "title": f"Multi {suffix}",
        "category": "Teaching",
        "departments": ["Mechanical", "Civil", "ECE"],
        "designation": "Asst Professor",
        "vacancies": 3,
    }
    r = requests.post(f"{BASE}/api/recruitment/jobs", json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    job = r.json()
    yield job
    # cleanup
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_multi_dept_job_persists_departments(multi_dept_job):
    assert multi_dept_job["departments"] == ["Mechanical", "Civil", "ECE"]
    assert multi_dept_job["department"] == "Mechanical"  # legacy single mirror = first


def test_public_job_returns_departments(multi_dept_job):
    r = requests.get(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}", timeout=10)
    assert r.status_code == 200
    j = r.json()
    assert j["departments"] == ["Mechanical", "Civil", "ECE"]


def test_apply_must_choose_dept_for_multi(multi_dept_job):
    # Missing selected_department -> 400
    bio = {"name": "T A", "email": f"ta_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={"biodata": bio}, timeout=10)
    assert r.status_code == 400
    assert "department" in r.text.lower()


def test_apply_rejects_unknown_dept(multi_dept_job):
    bio = {"name": "T B", "email": f"tb_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={"biodata": bio, "selected_department": "Nonexistent"}, timeout=10)
    assert r.status_code == 400


def test_apply_with_valid_dept_and_resume(super_token, multi_dept_job):
    fake_pdf = b"%PDF-1.4 fake content" * 50
    b64 = base64.b64encode(fake_pdf).decode()
    bio = {"name": "T C", "email": f"tc_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={
                          "biodata": bio,
                          "selected_department": "Civil",
                          "resume_base64": b64,
                          "resume_filename": "cv.pdf",
                          "resume_mime": "application/pdf",
                      }, timeout=10)
    assert r.status_code == 200, r.text
    app_id = r.json()["application_id"]
    # Fetch the resume back
    r2 = requests.get(f"{BASE}/api/recruitment/applications/{app_id}/resume",
                      headers=_h(super_token), timeout=10)
    assert r2.status_code == 200
    assert r2.headers["content-type"].startswith("application/pdf")
    assert r2.content == fake_pdf


def test_resume_404_when_not_uploaded(super_token, multi_dept_job):
    bio = {"name": "T D", "email": f"td_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={"biodata": bio, "selected_department": "ECE"}, timeout=10)
    assert r.status_code == 200
    app_id = r.json()["application_id"]
    r2 = requests.get(f"{BASE}/api/recruitment/applications/{app_id}/resume",
                      headers=_h(super_token), timeout=10)
    assert r2.status_code == 404


def test_resume_size_cap(multi_dept_job):
    big = base64.b64encode(b"x" * (6 * 1024 * 1024)).decode()  # ~6 MB decoded
    bio = {"name": "T E", "email": f"te_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={"biodata": bio, "selected_department": "Mechanical", "resume_base64": big},
                      timeout=30)
    assert r.status_code == 413


def test_recommendation_pdf_requires_director_review(super_token, multi_dept_job):
    fake_pdf = b"%PDF-1.4 mini"
    b64 = base64.b64encode(fake_pdf).decode()
    bio = {"name": "T F", "email": f"tf_{uuid.uuid4().hex[:6]}@example.com", "phone1": "9999999999"}
    r = requests.post(f"{BASE}/api/recruitment/public/jobs/{multi_dept_job['job_code']}/apply",
                      json={"biodata": bio, "selected_department": "ECE", "resume_base64": b64,
                            "resume_filename": "cv.pdf"}, timeout=10)
    app_id = r.json()["application_id"]
    # Before director review -> 400
    r1 = requests.get(f"{BASE}/api/recruitment/applications/{app_id}/recommendation",
                      headers=_h(super_token), timeout=10)
    assert r1.status_code == 400

    # Run HOD score
    score = {"subject_knowledge": 9, "communication": 8, "board_work": 7, "handling_queries": 8,
             "body_language": 9, "presentation": 8, "remark": "Strong"}
    rs = requests.put(f"{BASE}/api/recruitment/applications/{app_id}/hod-score",
                      json=score, headers=_h(super_token), timeout=10)
    assert rs.status_code == 200, rs.text

    # Forward
    rf = requests.put(f"{BASE}/api/recruitment/applications/{app_id}/forward-to-director",
                      json={}, headers=_h(super_token), timeout=10)
    assert rf.status_code == 200

    # Director review
    rd = requests.put(f"{BASE}/api/recruitment/applications/{app_id}/director-review",
                      json={"recommendation": "recommend", "remark": "Hire"},
                      headers=_h(super_token), timeout=10)
    assert rd.status_code == 200

    # Now PDF should generate
    r2 = requests.get(f"{BASE}/api/recruitment/applications/{app_id}/recommendation",
                      headers=_h(super_token), timeout=15)
    assert r2.status_code == 200
    assert r2.headers["content-type"].startswith("application/pdf")
    assert len(r2.content) > 1000  # real PDF, not empty
    assert r2.content.startswith(b"%PDF")


def test_legacy_single_dept_still_works(super_token):
    """Backward-compat: posting with `department: "..."` (no `departments[]`) still creates correctly."""
    suffix = uuid.uuid4().hex[:5]
    payload = {"title": f"Legacy {suffix}", "category": "Non-Teaching",
               "department": "Administration", "designation": "Clerk"}
    r = requests.post(f"{BASE}/api/recruitment/jobs", json=payload, headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    job = r.json()
    # New `departments` field auto-populated from the legacy single department
    assert job.get("departments") == ["Administration"]
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)
