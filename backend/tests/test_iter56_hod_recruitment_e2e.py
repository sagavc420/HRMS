"""
Iter56 — Comprehensive backend regression for the two P0 bugs fixed in iter54/55:
 (a) HOD recruitment list visibility (was 403, now scoped to HOD's dept/pinned jobs)
 (b) HOD reject application (was failing because subsequent list refresh 403'd)
 (c) Dashboard executive `recruitment.applications_this_month` (was 0 — wrong field name)
 (d) Permission boundary — HOD cannot set status=hired/approved
 (e) Super Admin regressions — list/reject/dashboard

Reuses live DB. Uses /tmp/reset_app.py logic inline to make a fresh 'submitted' app.
"""
import os
import re
import subprocess
import pytest
import requests

API_BASE = os.environ.get("REACT_APP_BACKEND_URL")
if not API_BASE:
    with open("/app/frontend/.env") as f:
        for line in f:
            m = re.match(r"REACT_APP_BACKEND_URL=(.*)", line.strip())
            if m:
                API_BASE = m.group(1).strip().strip('"').strip("'")
                break
API_BASE = API_BASE.rstrip("/")


def _login(email, password):
    r = requests.post(f"{API_BASE}/api/auth/login",
                      json={"email": email, "password": password}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def admin_token():
    return _login("sagar.chavan@sginstitute.in", "admin123")


@pytest.fixture(scope="module")
def hod_token():
    return _login("hod.cse@sginstitute.in", "hod123")


def _reset_app_to_submitted():
    """Use the canonical reset script to ensure we always have a 'submitted' CSE app."""
    result = subprocess.run(["python", "/tmp/reset_app.py"], capture_output=True, text=True, timeout=20)
    return result.returncode == 0


# ---------- Bug Fix 1 — HOD list visibility ----------
class TestHODListVisibility:
    def test_hod_list_returns_200(self, hod_token):
        r = requests.get(f"{API_BASE}/api/recruitment/applications",
                         headers=_h(hod_token), timeout=30)
        assert r.status_code == 200, f"HOD got {r.status_code}: {r.text}"
        assert isinstance(r.json(), list)

    def test_hod_list_scoped_to_cse(self, hod_token):
        r = requests.get(f"{API_BASE}/api/recruitment/applications",
                         headers=_h(hod_token), timeout=30)
        assert r.status_code == 200
        apps = r.json()
        # Must not see any non-CSE departments
        bad = [a for a in apps if a.get("department") and a.get("department") != "CSE"]
        assert not bad, f"HOD CSE saw non-CSE apps: {[a.get('department') for a in bad]}"

    def test_admin_sees_all(self, admin_token, hod_token):
        ra = requests.get(f"{API_BASE}/api/recruitment/applications",
                          headers=_h(admin_token), timeout=30)
        rh = requests.get(f"{API_BASE}/api/recruitment/applications",
                          headers=_h(hod_token), timeout=30)
        assert ra.status_code == 200 and rh.status_code == 200
        admin_count = len(ra.json())
        hod_count = len(rh.json())
        # Admin sees >= HOD count (admin is global, HOD is scoped)
        assert admin_count >= hod_count


# ---------- Bug Fix 2 — HOD reject persists ----------
class TestHODRejectApplication:
    def test_hod_can_reject_submitted_cse_app(self, hod_token, admin_token):
        # Ensure there's a fresh submitted app to reject
        _reset_app_to_submitted()
        # Find the submitted CSE app via admin
        r = requests.get(f"{API_BASE}/api/recruitment/applications?status=submitted&department=CSE",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200
        apps = r.json()
        if not apps:
            pytest.skip("No submitted CSE app available after reset")
        app_id = apps[0]["application_id"]

        # HOD rejects
        r2 = requests.put(f"{API_BASE}/api/recruitment/applications/{app_id}/status",
                          headers=_h(hod_token),
                          json={"status": "rejected", "note": "iter56 e2e reject test"},
                          timeout=30)
        assert r2.status_code == 200, f"HOD reject failed: {r2.status_code} {r2.text}"
        body = r2.json()
        assert body.get("status") == "rejected"

        # Verify persistence via fresh GET as admin
        r3 = requests.get(f"{API_BASE}/api/recruitment/applications/{app_id}",
                          headers=_h(admin_token), timeout=30)
        assert r3.status_code == 200
        persisted = r3.json()
        assert persisted.get("status") == "rejected"
        # stage_history should record the change
        sh = persisted.get("stage_history") or []
        # stage_history records the transition under key 'stage' (not 'status')
        assert any(s.get("stage") == "rejected" for s in sh), f"stage_history missing rejected: {sh}"
        assert persisted.get("updated_at"), "updated_at not persisted"


# ---------- Bug Fix 3 — Dashboard recruitment trend uses created_at ----------
class TestDashboardRecruitmentField:
    def test_dashboard_executive_recruitment_widget(self, admin_token):
        r = requests.get(f"{API_BASE}/api/dashboard/executive",
                         headers=_h(admin_token), timeout=60)
        assert r.status_code == 200, r.text
        rec = r.json().get("recruitment", {})
        assert "applications_this_month" in rec, f"Missing applications_this_month key: {rec}"
        assert rec["applications_this_month"] is not None
        trend = rec.get("trend_6m") or []
        assert len(trend) >= 1
        # At least one bucket must be > 0 since 3 apps exist in DB
        assert any(t.get("applications", 0) > 0 for t in trend), f"trend_6m all-zero: {trend}"


# ---------- Permission boundary — HOD cannot escalate to hired/approved ----------
class TestHODPermissionBoundary:
    @pytest.mark.parametrize("forbidden_status", ["approved", "hired", "recommended"])
    def test_hod_cannot_set_final_decisions(self, hod_token, admin_token, forbidden_status):
        # Pick any CSE app
        r = requests.get(f"{API_BASE}/api/recruitment/applications?department=CSE",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200
        apps = r.json()
        if not apps:
            pytest.skip("No CSE app available")
        app_id = apps[0]["application_id"]
        r2 = requests.put(f"{API_BASE}/api/recruitment/applications/{app_id}/status",
                          headers=_h(hod_token),
                          json={"status": forbidden_status}, timeout=30)
        assert r2.status_code == 403, \
            f"HOD should be 403 on status={forbidden_status} but got {r2.status_code}: {r2.text}"

    @pytest.mark.parametrize("allowed_status", ["hod_review", "shortlisted"])
    def test_hod_can_set_intermediate_statuses(self, hod_token, admin_token, allowed_status):
        # Ensure fresh submitted app
        _reset_app_to_submitted()
        r = requests.get(f"{API_BASE}/api/recruitment/applications?status=submitted&department=CSE",
                         headers=_h(admin_token), timeout=30)
        apps = r.json()
        if not apps:
            pytest.skip("No submitted CSE app available")
        app_id = apps[0]["application_id"]
        r2 = requests.put(f"{API_BASE}/api/recruitment/applications/{app_id}/status",
                          headers=_h(hod_token),
                          json={"status": allowed_status}, timeout=30)
        assert r2.status_code == 200, f"HOD denied for allowed status {allowed_status}: {r2.text}"
        assert r2.json().get("status") == allowed_status


# ---------- Regression — Super Admin global capabilities ----------
class TestSuperAdminRegression:
    def test_admin_lists_all_applications(self, admin_token):
        r = requests.get(f"{API_BASE}/api/recruitment/applications",
                         headers=_h(admin_token), timeout=30)
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_admin_can_reject_any_application(self, admin_token):
        _reset_app_to_submitted()
        r = requests.get(f"{API_BASE}/api/recruitment/applications?status=submitted&department=CSE",
                         headers=_h(admin_token), timeout=30)
        apps = r.json()
        if not apps:
            pytest.skip("No submitted CSE app available")
        app_id = apps[0]["application_id"]
        r2 = requests.put(f"{API_BASE}/api/recruitment/applications/{app_id}/status",
                          headers=_h(admin_token),
                          json={"status": "rejected", "note": "admin reject regression"},
                          timeout=30)
        assert r2.status_code == 200, r2.text
        assert r2.json().get("status") == "rejected"

    def test_admin_dashboard_widget_intact(self, admin_token):
        r = requests.get(f"{API_BASE}/api/dashboard/executive",
                         headers=_h(admin_token), timeout=60)
        assert r.status_code == 200
        assert "recruitment" in r.json()
