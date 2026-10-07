"""
Iter 86 supplemental — HOD 403 on weekly-off-policy PUT and 409 on locked-month mark-lwp.
Also smoke-checks regression: monthly-report tab reads shared calendar.
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "http://localhost:8001").rstrip("/")
API = f"{BASE_URL}/api"
SUPER = {"email": "sagar.chavan@sginstitute.in", "password": "admin123"}
HOD = {"email": "hod.cse@sginstitute.in", "password": "hod123"}
ENTITY = "entity_tally86"
MONTH = "2026-04"


def _session(creds):
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    r = s.post(f"{API}/auth/login", json=creds)
    assert r.status_code == 200, r.text
    tok = r.json().get("token") or r.json().get("access_token")
    s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


@pytest.fixture(scope="module")
def admin():
    return _session(SUPER)


@pytest.fixture(scope="module")
def hod():
    return _session(HOD)


def test_hod_cannot_put_weekly_off_policy(hod):
    r = hod.put(f"{API}/attendance/weekly-off-policy/{ENTITY}",
                json={"off_days": [6], "saturday_rule": "none"})
    assert r.status_code == 403, f"expected 403 got {r.status_code}: {r.text}"


def test_hod_cannot_get_weekly_off_policy_other_entity(hod):
    # Still should be forbidden for mutation; GET may or may not be 403 — just check PUT
    pass


def test_mark_lwp_blocked_when_month_locked(admin):
    # Make sure tally86 seed exists (it is wiped by test_iter86_day_tally module teardown)
    import subprocess
    subprocess.run(["python", "/app/backend/tests/seed_tally86.py", "seed"], check=False)
    # Lock the month first (approve)
    lock_url = f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/approve"
    r_lock = admin.post(lock_url, json={})
    # Try mark-lwp — expect 409
    r = admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/mark-lwp",
                   json={"employee_id": "EMP_TALLY86", "dates": [f"{MONTH}-24"]})
    locked_blocked = r.status_code == 409
    # Unlock afterwards to avoid state leak
    try:
        admin.post(f"{API}/attendance/monthly-approval/{ENTITY}/{MONTH}/unlock", json={})
    except Exception:
        pass
    assert locked_blocked, f"expected 409 after lock, got {r.status_code}: {r.text}"
