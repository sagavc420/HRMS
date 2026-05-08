"""Tests for Force-Password-Change & GPS Fine-Tuning (Geo-fence) features."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
ADMIN_EMAIL = "admin@sgi.edu"
ADMIN_PASSWORD = "admin123"
TEST_EMP_EMAIL = "test.employee@sgi.edu"
TEST_EMP_PASSWORD = "test123"


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, f"Admin login failed: {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_user():
    r = requests.post(f"{BASE_URL}/api/auth/login",
                      json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    return r.json()["user"]


# ====== Force Password Change Tests ======

class TestForcePasswordChange:
    def test_admin_login_no_force_change(self, admin_user):
        """Admin should NOT have must_change_password flag."""
        assert admin_user.get("must_change_password") in (False, None)
        assert admin_user["email"] == ADMIN_EMAIL

    def test_employee_login_returns_must_change_password_true(self):
        """Test employee should have must_change_password=true."""
        r = requests.post(f"{BASE_URL}/api/auth/login",
                          json={"email": TEST_EMP_EMAIL, "password": TEST_EMP_PASSWORD})
        assert r.status_code == 200, f"Login failed: {r.text}"
        data = r.json()
        assert "user" in data
        assert data["user"]["must_change_password"] is True, \
            f"Expected must_change_password=true, got {data['user'].get('must_change_password')}"

    def test_change_password_rejects_short(self):
        """Reject password shorter than 4 chars."""
        login = requests.post(f"{BASE_URL}/api/auth/login",
                              json={"email": TEST_EMP_EMAIL, "password": TEST_EMP_PASSWORD})
        token = login.json()["access_token"]
        r = requests.post(f"{BASE_URL}/api/auth/change-password",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"current_password": TEST_EMP_PASSWORD, "new_password": "ab"})
        assert r.status_code == 400
        assert "4 characters" in r.text or "at least" in r.text.lower()

    def test_change_password_rejects_wrong_current(self):
        """Reject when current password is wrong."""
        login = requests.post(f"{BASE_URL}/api/auth/login",
                              json={"email": TEST_EMP_EMAIL, "password": TEST_EMP_PASSWORD})
        if login.status_code != 200:
            pytest.skip("Test employee password may have changed in previous test")
        token = login.json()["access_token"]
        r = requests.post(f"{BASE_URL}/api/auth/change-password",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"current_password": "wrongpass", "new_password": "newpass123"})
        assert r.status_code == 400
        assert "incorrect" in r.text.lower() or "current" in r.text.lower()

    def test_change_password_success_clears_flag(self):
        """Successful change clears must_change_password flag."""
        login = requests.post(f"{BASE_URL}/api/auth/login",
                              json={"email": TEST_EMP_EMAIL, "password": TEST_EMP_PASSWORD})
        if login.status_code != 200:
            pytest.skip("Cannot login with default test password (already changed)")
        token = login.json()["access_token"]
        new_pwd = "test123"  # change to same to keep idempotent for re-runs
        r = requests.post(f"{BASE_URL}/api/auth/change-password",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"current_password": TEST_EMP_PASSWORD, "new_password": new_pwd})
        assert r.status_code == 200, f"Change-password failed: {r.text}"
        data = r.json()
        assert "successfully" in data.get("message", "").lower()

        # Verify flag cleared by re-login & GET /auth/me
        login2 = requests.post(f"{BASE_URL}/api/auth/login",
                               json={"email": TEST_EMP_EMAIL, "password": new_pwd})
        assert login2.status_code == 200
        assert login2.json()["user"]["must_change_password"] is False, \
            "must_change_password should be cleared after successful change"

        # Also verify via /auth/me
        token2 = login2.json()["access_token"]
        me = requests.get(f"{BASE_URL}/api/auth/me",
                          headers={"Authorization": f"Bearer {token2}"})
        assert me.status_code == 200
        assert me.json().get("must_change_password") is False


# ====== Geo-Fence API Tests ======

class TestGeofenceAPI:
    def test_get_entities(self, admin_token):
        r = requests.get(f"{BASE_URL}/api/entities",
                         headers={"Authorization": f"Bearer {admin_token}"})
        assert r.status_code == 200
        entities = r.json()
        assert isinstance(entities, list) and len(entities) > 0
        return entities

    def test_get_geofence_config(self, admin_token):
        ents = requests.get(f"{BASE_URL}/api/entities",
                            headers={"Authorization": f"Bearer {admin_token}"}).json()
        eid = ents[0]["entity_id"]
        r = requests.get(f"{BASE_URL}/api/geofence/{eid}",
                         headers={"Authorization": f"Bearer {admin_token}"})
        assert r.status_code == 200, f"Failed: {r.text}"
        cfg = r.json()
        for key in ("enabled", "latitude", "longitude", "radius"):
            assert key in cfg, f"Missing key {key} in geofence config"
        assert isinstance(cfg["latitude"], (int, float))
        assert isinstance(cfg["longitude"], (int, float))
        assert isinstance(cfg["radius"], (int, float))

    def test_put_geofence_config(self, admin_token):
        ents = requests.get(f"{BASE_URL}/api/entities",
                            headers={"Authorization": f"Bearer {admin_token}"}).json()
        eid = ents[0]["entity_id"]
        cur = requests.get(f"{BASE_URL}/api/geofence/{eid}",
                           headers={"Authorization": f"Bearer {admin_token}"}).json()
        # Persist same values (idempotent), but tweak radius
        original_radius = cur["radius"]
        new_radius = 450 if original_radius != 450 else 400
        payload = {**cur, "radius": new_radius}
        r = requests.put(f"{BASE_URL}/api/geofence/{eid}",
                         headers={"Authorization": f"Bearer {admin_token}",
                                  "Content-Type": "application/json"},
                         json=payload)
        assert r.status_code == 200, f"PUT failed: {r.text}"
        assert r.json()["radius"] == new_radius

        # Verify persistence
        verify = requests.get(f"{BASE_URL}/api/geofence/{eid}",
                              headers={"Authorization": f"Bearer {admin_token}"}).json()
        assert verify["radius"] == new_radius

        # Restore
        payload["radius"] = original_radius
        requests.put(f"{BASE_URL}/api/geofence/{eid}",
                     headers={"Authorization": f"Bearer {admin_token}",
                              "Content-Type": "application/json"},
                     json=payload)
