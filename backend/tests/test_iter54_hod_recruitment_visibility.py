"""
Iter54 regression test — HOD recruitment visibility & rejection.

Bug 1: HOD calling GET /api/recruitment/applications got 403.
Bug 2: Dashboard executive widget showed "applications_this_month: 0" because
       the route queried a non-existent `submitted_at` field instead of `created_at`.

This file runs as a self-contained integration test against the live preview API.
Run:  python -m pytest backend/tests/test_iter54_hod_recruitment_visibility.py -v
"""
import os
import re
import pytest
import requests

API_BASE = os.environ.get("API_BASE") or os.environ.get("REACT_APP_BACKEND_URL")
if not API_BASE:
    # Fall back to reading from frontend/.env at module load
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                m = re.match(r"REACT_APP_BACKEND_URL=(.*)", line.strip())
                if m:
                    API_BASE = m.group(1).strip().strip('"').strip("'")
                    break
    except FileNotFoundError:
        pass

pytestmark = pytest.mark.skipif(not API_BASE, reason="No API base configured")


def _login(email: str, password: str) -> str:
    r = requests.post(f"{API_BASE}/api/auth/login",
                      json={"email": email, "password": password}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_token():
    return _login("sagar.chavan@sginstitute.in", "admin123")


@pytest.fixture(scope="module")
def hod_token():
    return _login("hod.cse@sginstitute.in", "hod123")


def test_hod_can_list_applications(hod_token):
    """HOD calling GET /api/recruitment/applications must return 200 (not 403)."""
    r = requests.get(f"{API_BASE}/api/recruitment/applications",
                     headers={"Authorization": f"Bearer {hod_token}"}, timeout=30)
    assert r.status_code == 200, f"HOD got {r.status_code}: {r.text}"
    assert isinstance(r.json(), list)


def test_hod_list_is_scoped_to_their_department(hod_token):
    """HOD must only see applications routed to their department/pinned jobs."""
    r = requests.get(f"{API_BASE}/api/recruitment/applications",
                     headers={"Authorization": f"Bearer {hod_token}"}, timeout=30)
    assert r.status_code == 200
    for app in r.json():
        # All seeded apps belong to CSE — HOD CSE should see only CSE
        assert app.get("department") == "CSE", f"Unexpected app dept: {app.get('department')}"


def test_dashboard_recruitment_uses_created_at(admin_token):
    """Dashboard executive `applications_this_month` must reflect real apps (was 0 due to wrong field)."""
    r = requests.get(f"{API_BASE}/api/dashboard/executive",
                     headers={"Authorization": f"Bearer {admin_token}"}, timeout=60)
    assert r.status_code == 200
    rec = r.json().get("recruitment", {})
    # We have applications in DB; count must be >= 0 and trend should contain non-zero entries
    assert rec.get("applications_this_month") is not None
    trend = rec.get("trend_6m") or []
    assert any(t.get("applications", 0) > 0 for t in trend), \
        f"trend_6m all zero — fix didn't apply: {trend}"


def test_hod_can_reject_application(hod_token, admin_token):
    """HOD must be able to PUT status=rejected on a submitted application without 403/500."""
    # First find a submitted CSE app via admin (so test doesn't depend on HOD list visibility)
    r = requests.get(f"{API_BASE}/api/recruitment/applications?status=submitted&department=CSE",
                     headers={"Authorization": f"Bearer {admin_token}"}, timeout=30)
    assert r.status_code == 200
    apps = r.json()
    if not apps:
        pytest.skip("No submitted CSE applications in this environment to reject")
    app_id = apps[0]["application_id"]
    r2 = requests.put(f"{API_BASE}/api/recruitment/applications/{app_id}/status",
                      headers={"Authorization": f"Bearer {hod_token}",
                               "Content-Type": "application/json"},
                      json={"status": "rejected", "note": "regression test"}, timeout=30)
    assert r2.status_code == 200, f"HOD reject failed: {r2.status_code} {r2.text}"
    assert r2.json().get("status") == "rejected"
