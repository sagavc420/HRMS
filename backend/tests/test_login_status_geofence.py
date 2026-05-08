"""Backend tests for iteration 30: login-status dashboard endpoint and per-entity geofence access."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

SUPER_ADMIN = {"email": "admin@sgi.edu", "password": "admin123"}
HR_SGIJC = {"email": "hr@sgjjc.in", "password": "hr@sgijc123"}

ENTITY_SGIJC = "entity_a1b1dc51"
ENTITY_SGI = "entity_5b6eba04"


def _login(creds):
    r = requests.post(f"{API}/auth/login", json=creds, timeout=30)
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    return r.json().get("access_token") or r.json().get("token")


@pytest.fixture(scope="module")
def admin_token():
    return _login(SUPER_ADMIN)


@pytest.fixture(scope="module")
def hr_token():
    return _login(HR_SGIJC)


def _h(t):
    return {"Authorization": f"Bearer {t}", "Content-Type": "application/json"}


# ==================== LOGIN STATUS ====================

class TestLoginStatus:
    def test_super_admin_login_status_all(self, admin_token):
        r = requests.get(f"{API}/dashboard/login-status", headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        for k in ("total_employees", "has_account", "changed_password", "pending_password_change", "password_change_rate"):
            assert k in data, f"Missing key {k}"
        assert isinstance(data["total_employees"], int)
        assert data["total_employees"] >= data["has_account"]
        # All institutes view should >= SGIJC count (31)
        assert data["total_employees"] >= 31

    def test_super_admin_login_status_filter_sgijc(self, admin_token):
        r = requests.get(f"{API}/dashboard/login-status", headers=_h(admin_token),
                         params={"entity_id": ENTITY_SGIJC}, timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["total_employees"] == 31, f"SGIJC expected 31, got {data['total_employees']}"
        assert data["has_account"] >= 0
        # entity filter should give fewer/equal employees than All
        assert isinstance(data.get("pending_list"), list)

    def test_super_admin_login_status_filter_sgi(self, admin_token):
        r = requests.get(f"{API}/dashboard/login-status", headers=_h(admin_token),
                         params={"entity_id": ENTITY_SGI}, timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        # SGI has 9 employees per problem statement
        assert data["total_employees"] >= 1

    def test_hr_login_status_scoped_to_own_entity(self, hr_token):
        r = requests.get(f"{API}/dashboard/login-status", headers=_h(hr_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        # HR should be auto-scoped to SGIJC (31)
        assert data["total_employees"] == 31, f"HR expected SGIJC 31, got {data['total_employees']}"

    def test_login_status_unauthorized(self):
        r = requests.get(f"{API}/dashboard/login-status", timeout=30)
        # No token: 401 or 403
        assert r.status_code in (401, 403)


# ==================== GEOFENCE PER ENTITY ====================

class TestGeofencePerEntity:
    def test_get_sgijc_geofence(self, admin_token):
        r = requests.get(f"{API}/geofence/{ENTITY_SGIJC}", headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["entity_id"] == ENTITY_SGIJC
        assert "latitude" in data and "longitude" in data

    def test_get_sgi_geofence(self, admin_token):
        r = requests.get(f"{API}/geofence/{ENTITY_SGI}", headers=_h(admin_token), timeout=30)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["entity_id"] == ENTITY_SGI

    def test_hr_can_update_own_entity_geofence(self, hr_token):
        # HR for SGIJC should be allowed
        payload = {"latitude": 16.74495, "longitude": 74.38269, "radius": 300, "enabled": True}
        r = requests.put(f"{API}/geofence/{ENTITY_SGIJC}", headers=_h(hr_token), json=payload, timeout=30)
        assert r.status_code == 200, f"HR own entity update: {r.status_code} {r.text}"
        data = r.json()
        assert data["entity_id"] == ENTITY_SGIJC
        assert abs(data["latitude"] - 16.74495) < 0.0001

    def test_hr_cannot_update_other_entity_geofence(self, hr_token):
        payload = {"latitude": 18.5, "longitude": 73.8, "radius": 500, "enabled": True}
        r = requests.put(f"{API}/geofence/{ENTITY_SGI}", headers=_h(hr_token), json=payload, timeout=30)
        assert r.status_code == 403, f"HR should not update other entity: got {r.status_code} {r.text}"

    def test_super_admin_can_update_any_entity_geofence(self, admin_token):
        payload = {"latitude": 16.74495, "longitude": 74.38269, "radius": 300, "enabled": True}
        r = requests.put(f"{API}/geofence/{ENTITY_SGI}", headers=_h(admin_token), json=payload, timeout=30)
        assert r.status_code == 200, r.text

    def test_geofence_configs_independent_per_entity(self, admin_token):
        # Update SGIJC and SGI with different coords; verify they are stored separately
        p1 = {"latitude": 16.74495, "longitude": 74.38269, "radius": 300, "enabled": True}
        p2 = {"latitude": 16.85000, "longitude": 74.50000, "radius": 400, "enabled": True}
        r1 = requests.put(f"{API}/geofence/{ENTITY_SGIJC}", headers=_h(admin_token), json=p1, timeout=30)
        r2 = requests.put(f"{API}/geofence/{ENTITY_SGI}", headers=_h(admin_token), json=p2, timeout=30)
        assert r1.status_code == 200 and r2.status_code == 200
        g1 = requests.get(f"{API}/geofence/{ENTITY_SGIJC}", headers=_h(admin_token), timeout=30).json()
        g2 = requests.get(f"{API}/geofence/{ENTITY_SGI}", headers=_h(admin_token), timeout=30).json()
        assert g1["entity_id"] == ENTITY_SGIJC
        assert g2["entity_id"] == ENTITY_SGI
        assert abs(g1["latitude"] - 16.74495) < 0.0001
        assert abs(g2["latitude"] - 16.85000) < 0.0001
        assert g1["radius"] != g2["radius"]
        # Restore to original same coords (per problem statement they currently match)
        restore = {"latitude": 16.74495, "longitude": 74.38269, "radius": 300, "enabled": True}
        requests.put(f"{API}/geofence/{ENTITY_SGI}", headers=_h(admin_token), json=restore, timeout=30)
