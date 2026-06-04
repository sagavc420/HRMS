"""Iteration 42 — fix: submitted applications must show in respective HOD's queue.

Bug report: "submitted application not showing in respective hod login"

Root cause: GET /api/recruitment/queue/hod filtered status to ["shortlisted","hod_review"]
only, but fresh applications come in with status="submitted" and nothing auto-promotes
them. Result: the HOD never sees newly submitted applications until HR shortlists.

Fix: Include "submitted" in the HOD queue and tighten dept matching for multi-dept jobs.
"""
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


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def hod_user_civil(super_token):
    """Create a fresh HOD user + matching employee in 'CivilTest' department."""
    suffix = uuid.uuid4().hex[:5]
    email = f"hod_civil_{suffix}@example.com"
    password = "TempPass@123"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email, "password": password, "name": "HOD Civil",
                            "role": "hod", "department": "CivilTest"},
                      headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    # Now log in as that HOD to get a token
    r2 = requests.post(f"{BASE}/api/auth/login",
                       json={"email": email, "password": password}, timeout=10)
    assert r2.status_code == 200
    yield {"email": email, "password": password, "token": r2.json()["access_token"], "dept": "CivilTest"}


def test_submitted_application_appears_in_hod_queue(super_token, hod_user_civil):
    # Create a job in CivilTest dept
    suffix = uuid.uuid4().hex[:5]
    job_payload = {
        "title": f"Civil Faculty {suffix}", "category": "Teaching",
        "departments": ["CivilTest"], "designation": "Assistant Professor", "vacancies": 1,
    }
    rj = requests.post(f"{BASE}/api/recruitment/jobs", json=job_payload,
                       headers=_h(super_token), timeout=10)
    assert rj.status_code == 200
    job = rj.json()
    try:
        # Public apply with no further intervention
        bio = {"name": f"Candidate {suffix}", "email": f"cand_{suffix}@example.com", "phone1": "9999999999"}
        ra = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": bio, "selected_department": "CivilTest"}, timeout=10)
        assert ra.status_code == 200, ra.text
        app_id = ra.json()["application_id"]

        # Application should NOT have been auto-promoted; status is 'submitted'
        rg = requests.get(f"{BASE}/api/recruitment/applications/{app_id}",
                          headers=_h(super_token), timeout=10)
        assert rg.json()["status"] == "submitted"

        # The Civil HOD should now see this candidate in their queue
        rq = requests.get(f"{BASE}/api/recruitment/queue/hod",
                          headers=_h(hod_user_civil["token"]), timeout=10)
        assert rq.status_code == 200
        ids = [a["application_id"] for a in rq.json()]
        assert app_id in ids, f"Submitted application {app_id} did not show in HOD queue. Got {ids}"
    finally:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_hod_only_sees_own_department(super_token, hod_user_civil):
    """A multi-dept job (Civil + Mechanical) should only surface Civil applicants in Civil HOD's queue."""
    suffix = uuid.uuid4().hex[:5]
    job_payload = {
        "title": f"Multi {suffix}", "category": "Teaching",
        "departments": ["CivilTest", "MechTest"], "designation": "AP", "vacancies": 2,
    }
    rj = requests.post(f"{BASE}/api/recruitment/jobs", json=job_payload,
                       headers=_h(super_token), timeout=10)
    assert rj.status_code == 200
    job = rj.json()
    try:
        # Candidate A picks CivilTest, candidate B picks MechTest
        ra = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": {"name": "A", "email": f"a_{suffix}@e.com", "phone1": "9999999999"},
                                 "selected_department": "CivilTest"}, timeout=10)
        rb = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": {"name": "B", "email": f"b_{suffix}@e.com", "phone1": "9999999999"},
                                 "selected_department": "MechTest"}, timeout=10)
        assert ra.status_code == rb.status_code == 200
        a_id = ra.json()["application_id"]
        b_id = rb.json()["application_id"]

        # CivilTest HOD must see candidate A but not candidate B
        rq = requests.get(f"{BASE}/api/recruitment/queue/hod",
                          headers=_h(hod_user_civil["token"]), timeout=10)
        ids = [a["application_id"] for a in rq.json()]
        assert a_id in ids, "Civil candidate missing from Civil HOD queue"
        assert b_id not in ids, "Mech candidate leaked into Civil HOD queue"
    finally:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_super_admin_still_sees_all_pending(super_token):
    """Sanity: Super Admin acting as HOD-queue caller sees apps regardless of department."""
    rq = requests.get(f"{BASE}/api/recruitment/queue/hod", headers=_h(super_token), timeout=10)
    assert rq.status_code == 200
    # Super Admin's queue includes any submitted/shortlisted/hod_review across the org
    statuses = {a.get("status") for a in rq.json()}
    if rq.json():
        assert statuses.issubset({"submitted", "shortlisted", "hod_review"})
