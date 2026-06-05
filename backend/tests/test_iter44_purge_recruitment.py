"""Iteration 44 — Purge-all recruitment data (Super Admin only, typed confirmation)."""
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


@pytest.fixture(scope="module")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_purge_requires_confirmation(super_token):
    r = requests.delete(f"{BASE}/api/recruitment/purge-all", headers=_h(super_token), json={}, timeout=10)
    assert r.status_code == 400
    r2 = requests.delete(f"{BASE}/api/recruitment/purge-all", headers=_h(super_token), json={"confirm": "delete"}, timeout=10)
    assert r2.status_code == 400


def test_purge_rejects_non_super_admin():
    # Anonymous
    r = requests.delete(f"{BASE}/api/recruitment/purge-all", json={"confirm": "DELETE"}, timeout=10)
    assert r.status_code in (401, 403)


def test_purge_actually_deletes_everything(super_token):
    # Seed at least one job + one application so the counter is non-zero
    suffix = uuid.uuid4().hex[:5]
    job = requests.post(f"{BASE}/api/recruitment/jobs",
                        json={"title": f"PurgeTest {suffix}", "category": "Teaching",
                              "departments": ["X"], "designation": "AP"},
                        headers=_h(super_token), timeout=10).json()
    bio = {"name": "P", "email": f"p_{suffix}@e.com", "phone1": "9999999999"}
    requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                  json={"biodata": bio, "selected_department": "X"}, timeout=10)

    r = requests.delete(f"{BASE}/api/recruitment/purge-all",
                        headers=_h(super_token), json={"confirm": "DELETE"}, timeout=30)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted_jobs"] >= 1
    assert body["deleted_applications"] >= 1

    # After purge, both collections are empty
    jobs = requests.get(f"{BASE}/api/recruitment/jobs", headers=_h(super_token), timeout=10).json()
    apps = requests.get(f"{BASE}/api/recruitment/applications", headers=_h(super_token), timeout=10).json()
    assert jobs == []
    assert apps == []
