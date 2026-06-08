"""Iteration 53 — Teaching recruitment with wing-aware designations.

Rules:
- Teaching jobs MUST have a `wing` ∈ {"Diploma (Polytechnic)", "Degree"}.
- Wing "Diploma (Polytechnic)" → designation must be "Lecturer" (or designation_custom=true).
- Wing "Degree" → designation ∈ {"Professor", "Associate Professor", "Assistant Professor"} (or designation_custom=true).
- Non-teaching jobs: wing is never required, never stored.
"""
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


def _create_job(token, **kwargs):
    payload = {"title": f"AutoTest_{uuid.uuid4().hex[:5]}",
               "category": "Teaching", "wing": "Degree", "designation": "Assistant Professor",
               "department": "CSE"}
    payload.update(kwargs)
    return requests.post(f"{BASE}/api/recruitment/jobs", json=payload, headers=_h(token), timeout=15)


def test_teaching_meta_endpoint(super_token):
    r = requests.get(f"{BASE}/api/recruitment/teaching-meta", headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()
    wings = [w["value"] for w in data["wings"]]
    assert "Diploma (Polytechnic)" in wings
    assert "Degree" in wings
    deg_desigs = next(w["designations"] for w in data["wings"] if w["value"] == "Degree")
    assert set(deg_desigs) == {"Professor", "Associate Professor", "Assistant Professor"}


def test_create_degree_teaching_job_accepts_valid_designation(super_token):
    r = _create_job(super_token, wing="Degree", designation="Associate Professor")
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["wing"] == "Degree"
    assert job["designation"] == "Associate Professor"
    assert job["schema"] == "teaching"
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_create_diploma_teaching_job_requires_lecturer(super_token):
    # Lecturer → allowed
    r1 = _create_job(super_token, wing="Diploma (Polytechnic)", designation="Lecturer")
    assert r1.status_code == 200, r1.text
    job = r1.json()
    assert job["wing"] == "Diploma (Polytechnic)"
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)

    # Professor on Diploma → 400
    r2 = _create_job(super_token, wing="Diploma (Polytechnic)", designation="Professor")
    assert r2.status_code == 400


def test_create_teaching_job_rejects_unknown_wing(super_token):
    r = _create_job(super_token, wing="Junior College", designation="PGT")
    assert r.status_code == 400


def test_create_teaching_job_requires_wing(super_token):
    r = _create_job(super_token, wing=None, designation="Assistant Professor")
    assert r.status_code == 400


def test_custom_designation_override_works(super_token):
    """designation_custom=true bypasses the strict allow-list."""
    r = _create_job(super_token, wing="Degree", designation="Adjunct Faculty", designation_custom=True)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["designation"] == "Adjunct Faculty"
    assert job["designation_custom"] is True
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_non_teaching_job_does_not_require_wing(super_token):
    r = _create_job(super_token, category="Non-Teaching", wing=None, designation="Clerk")
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["wing"] is None
    assert job["category"] == "Non-Teaching"
    requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)
