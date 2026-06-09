"""Iteration 55 — HOD / Principal can reject recruitment applications."""
import os
import uuid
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


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture
def hod_token(super_token):
    sfx = uuid.uuid4().hex[:6].lower()
    email = f"hod_{sfx}@example.com"
    pw = f"Hod@{sfx}A1"
    r = requests.post(f"{BASE}/api/admin/create-user", json={
        "name": f"HOD {sfx}", "email": email, "password": pw, "role": "hod",
        "department": "CSE", "create_employee_record": True,
    }, headers=_h(super_token), timeout=15)
    assert r.status_code == 200
    rl = requests.post(f"{BASE}/api/auth/login", json={"email": email, "password": pw}, timeout=10)
    assert rl.status_code == 200
    yield {"token": rl.json()["access_token"], "email": email, "user_id": r.json().get("user_id")}
    if r.json().get("user_id"):
        try:
            requests.delete(f"{BASE}/api/admin/users/{r.json()['user_id']}", headers=_h(super_token), timeout=10)
        except Exception:
            pass


@pytest.fixture
def sample_job_and_app(super_token):
    sfx = uuid.uuid4().hex[:5].upper()
    # 1) Create teaching job
    jr = requests.post(f"{BASE}/api/recruitment/jobs", json={
        "title": f"AutoTestJob_{sfx}", "category": "Teaching", "wing": "Degree",
        "designation": "Assistant Professor", "department": "CSE",
    }, headers=_h(super_token), timeout=15)
    assert jr.status_code == 200, jr.text
    job = jr.json()
    job_code = job["job_code"]

    # 2) Submit an application publicly
    ar = requests.post(f"{BASE}/api/recruitment/public/jobs/{job_code}/apply", json={
        "biodata": {
            "name": f"Candidate_{sfx}",
            "email": f"cand_{sfx.lower()}@example.com",
            "phone": "9999999999",
        },
        "selected_department": "CSE",
    }, timeout=15)
    assert ar.status_code == 200, ar.text
    app_id = ar.json().get("application_id")

    yield {"job_id": job["job_id"], "job_code": job_code, "application_id": app_id}

    # Cleanup
    try:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)
    except Exception:
        pass


def test_hod_can_reject_application(hod_token, sample_job_and_app):
    """Was returning 403 before iter 55 because the endpoint only allowed hr/super_admin."""
    r = requests.put(
        f"{BASE}/api/recruitment/applications/{sample_job_and_app['application_id']}/status",
        json={"status": "rejected", "note": "Not a fit"},
        headers=_h(hod_token["token"]), timeout=10,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "rejected"


def test_hod_cannot_set_status_to_hired_or_approved(hod_token, sample_job_and_app):
    """HOD should NOT be able to make final decisions — only HR / Super Admin."""
    for forbidden in ("hired", "approved", "recommended"):
        r = requests.put(
            f"{BASE}/api/recruitment/applications/{sample_job_and_app['application_id']}/status",
            json={"status": forbidden},
            headers=_h(hod_token["token"]), timeout=10,
        )
        assert r.status_code == 403, f"HOD should not be able to set status={forbidden}"


def test_super_admin_can_still_set_any_status(super_token, sample_job_and_app):
    for s in ("shortlisted", "hod_review", "recommended", "approved", "hired"):
        r = requests.put(
            f"{BASE}/api/recruitment/applications/{sample_job_and_app['application_id']}/status",
            json={"status": s},
            headers=_h(super_token), timeout=10,
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == s
