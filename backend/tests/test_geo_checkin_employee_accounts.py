"""
Test Suite: Geo-Fencing Attendance & Employee Account Creation
Tests for iteration 26 - Geo-fence check-in/check-out and bulk employee account creation

Features tested:
1. POST /api/admin/bulk-create-employee-accounts - Creates login accounts for employees
2. Employee login with generated credentials
3. GET /api/attendance/my-status - Returns employee attendance status + geo-fence info
4. POST /api/attendance/geo-checkin from OUTSIDE campus → should be BLOCKED with 403
5. POST /api/attendance/geo-checkin from INSIDE campus → should succeed
6. GET /api/geofence/{entity_id} - Returns geo-fence config with strict_mode
"""

import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials from the review request
SUPER_ADMIN_EMAIL = "admin@sgi.edu"
SUPER_ADMIN_PASSWORD = "admin123"

# Employee credentials (SGIJC)
EMPLOYEE_SGIJC_EMAIL = "kurhadeishwar123@gmail.com"
EMPLOYEE_SGIJC_PASSWORD = "ishwC0A4"

# Employee credentials (SGI)
EMPLOYEE_SGI_EMAIL = "sagar.chavan@sginstitute.in"
EMPLOYEE_SGI_PASSWORD = "saga3C82"

# Entity IDs
SGIJC_ENTITY_ID = "entity_a1b1dc51"
SGI_ENTITY_ID = "entity_5b6eba04"

# Campus GPS coordinates (inside geo-fence)
CAMPUS_LAT = 16.7450
CAMPUS_LON = 74.3827

# Mumbai GPS coordinates (outside geo-fence - ~300km away)
MUMBAI_LAT = 19.0760
MUMBAI_LON = 72.8777


class TestEmployeeLogin:
    """Test employee login with generated credentials"""
    
    def test_super_admin_login(self):
        """Test super admin login works"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        print(f"Super admin login: {response.status_code}")
        assert response.status_code == 200, f"Super admin login failed: {response.text}"
        data = response.json()
        assert "token" in data or "access_token" in data
        print("✓ Super admin login successful")
    
    def test_employee_sgijc_login(self):
        """Test SGIJC employee login with generated credentials"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": EMPLOYEE_SGIJC_EMAIL,
            "password": EMPLOYEE_SGIJC_PASSWORD
        })
        print(f"SGIJC employee login: {response.status_code}")
        if response.status_code != 200:
            print(f"Login response: {response.text}")
        assert response.status_code == 200, f"SGIJC employee login failed: {response.text}"
        data = response.json()
        assert "token" in data or "access_token" in data
        print(f"✓ SGIJC employee login successful: {EMPLOYEE_SGIJC_EMAIL}")
    
    def test_employee_sgi_login(self):
        """Test SGI employee login with generated credentials"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": EMPLOYEE_SGI_EMAIL,
            "password": EMPLOYEE_SGI_PASSWORD
        })
        print(f"SGI employee login: {response.status_code}")
        if response.status_code != 200:
            print(f"Login response: {response.text}")
        assert response.status_code == 200, f"SGI employee login failed: {response.text}"
        data = response.json()
        assert "token" in data or "access_token" in data
        print(f"✓ SGI employee login successful: {EMPLOYEE_SGI_EMAIL}")


class TestGeoFenceConfig:
    """Test geo-fence configuration endpoints"""
    
    @pytest.fixture
    def admin_token(self):
        """Get admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")
        pytest.skip("Admin login failed")
    
    def test_get_sgijc_geofence_config(self, admin_token):
        """Test GET /api/geofence/entity_a1b1dc51 returns SGIJC geo-fence config"""
        response = requests.get(
            f"{BASE_URL}/api/geofence/{SGIJC_ENTITY_ID}",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        print(f"SGIJC geofence config: {response.status_code}")
        assert response.status_code == 200, f"Failed to get SGIJC geofence: {response.text}"
        
        data = response.json()
        print(f"SGIJC geofence data: {data}")
        
        # Verify geo-fence is enabled with strict mode
        assert data.get("enabled") == True, "SGIJC geo-fence should be enabled"
        assert data.get("strict_mode") == True, "SGIJC geo-fence should have strict_mode=true"
        assert data.get("entity_id") == SGIJC_ENTITY_ID
        print(f"✓ SGIJC geo-fence config: enabled={data.get('enabled')}, strict_mode={data.get('strict_mode')}, radius={data.get('radius')}m")
    
    def test_get_sgi_geofence_config(self, admin_token):
        """Test GET /api/geofence/entity_5b6eba04 returns SGI geo-fence config"""
        response = requests.get(
            f"{BASE_URL}/api/geofence/{SGI_ENTITY_ID}",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        print(f"SGI geofence config: {response.status_code}")
        assert response.status_code == 200, f"Failed to get SGI geofence: {response.text}"
        
        data = response.json()
        print(f"SGI geofence data: {data}")
        
        # Verify geo-fence is enabled with strict mode
        assert data.get("enabled") == True, "SGI geo-fence should be enabled"
        assert data.get("strict_mode") == True, "SGI geo-fence should have strict_mode=true"
        assert data.get("entity_id") == SGI_ENTITY_ID
        print(f"✓ SGI geo-fence config: enabled={data.get('enabled')}, strict_mode={data.get('strict_mode')}, radius={data.get('radius')}m")


class TestGeoCheckIn:
    """Test geo check-in functionality with geo-fencing"""
    
    @pytest.fixture
    def employee_sgijc_token(self):
        """Get SGIJC employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": EMPLOYEE_SGIJC_EMAIL,
            "password": EMPLOYEE_SGIJC_PASSWORD
        })
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")
        pytest.skip(f"SGIJC employee login failed: {response.text}")
    
    @pytest.fixture
    def employee_sgi_token(self):
        """Get SGI employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": EMPLOYEE_SGI_EMAIL,
            "password": EMPLOYEE_SGI_PASSWORD
        })
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")
        pytest.skip(f"SGI employee login failed: {response.text}")
    
    def test_my_status_endpoint(self, employee_sgijc_token):
        """Test GET /api/attendance/my-status returns employee status + geo-fence info"""
        response = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {employee_sgijc_token}"}
        )
        print(f"My status response: {response.status_code}")
        assert response.status_code == 200, f"My status failed: {response.text}"
        
        data = response.json()
        print(f"My status data: {data}")
        
        # Verify response structure
        assert "has_employee_profile" in data
        assert data.get("has_employee_profile") == True, "Employee should have profile"
        assert "employee_id" in data
        assert "entity_id" in data
        assert "geofence_enabled" in data
        assert "status" in data
        
        print(f"✓ My status: employee_id={data.get('employee_id')}, geofence_enabled={data.get('geofence_enabled')}, status={data.get('status')}")
    
    def test_geo_checkin_outside_campus_blocked(self, employee_sgi_token):
        """Test POST /api/attendance/geo-checkin from OUTSIDE campus (Mumbai) → should be BLOCKED with 403"""
        response = requests.post(
            f"{BASE_URL}/api/attendance/geo-checkin",
            headers={"Authorization": f"Bearer {employee_sgi_token}"},
            json={
                "latitude": MUMBAI_LAT,
                "longitude": MUMBAI_LON
            }
        )
        print(f"Geo check-in from Mumbai (outside): {response.status_code}")
        print(f"Response: {response.text}")
        
        # Should be blocked with 403 due to strict mode
        assert response.status_code == 403, f"Expected 403 for outside geo-fence, got {response.status_code}: {response.text}"
        
        data = response.json()
        assert "detail" in data
        assert "rejected" in data["detail"].lower() or "outside" in data["detail"].lower() or "strict" in data["detail"].lower()
        print(f"✓ Geo check-in from outside campus correctly BLOCKED: {data.get('detail')}")
    
    def test_geo_checkin_inside_campus_success(self, employee_sgi_token):
        """Test POST /api/attendance/geo-checkin from INSIDE campus → should succeed"""
        response = requests.post(
            f"{BASE_URL}/api/attendance/geo-checkin",
            headers={"Authorization": f"Bearer {employee_sgi_token}"},
            json={
                "latitude": CAMPUS_LAT,
                "longitude": CAMPUS_LON
            }
        )
        print(f"Geo check-in from campus (inside): {response.status_code}")
        print(f"Response: {response.text}")
        
        # Should succeed (200) or return 400 if already checked in
        if response.status_code == 400:
            data = response.json()
            if "already" in data.get("detail", "").lower():
                print(f"✓ Employee already checked in today - this is expected: {data.get('detail')}")
                return
        
        assert response.status_code == 200, f"Expected 200 for inside geo-fence, got {response.status_code}: {response.text}"
        
        data = response.json()
        assert "action" in data
        assert data["action"] in ["check_in", "check_out"]
        assert "record" in data
        assert "inside_geofence" in data
        assert data["inside_geofence"] == True
        print(f"✓ Geo check-in from inside campus SUCCESS: action={data.get('action')}, inside_geofence={data.get('inside_geofence')}")


class TestBulkEmployeeAccounts:
    """Test bulk employee account creation endpoint"""
    
    @pytest.fixture
    def admin_token(self):
        """Get admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")
        pytest.skip("Admin login failed")
    
    def test_bulk_create_employee_accounts_endpoint_exists(self, admin_token):
        """Test POST /api/admin/bulk-create-employee-accounts endpoint exists and works"""
        response = requests.post(
            f"{BASE_URL}/api/admin/bulk-create-employee-accounts",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        print(f"Bulk create employee accounts: {response.status_code}")
        print(f"Response: {response.text}")
        
        # Should return 200 with results (created/skipped counts)
        assert response.status_code == 200, f"Bulk create failed: {response.text}"
        
        data = response.json()
        assert "created" in data
        assert "skipped" in data
        print(f"✓ Bulk create employee accounts: created={data.get('created')}, skipped={data.get('skipped')}")
        
        # If accounts were created, verify the accounts list
        if data.get("accounts"):
            print(f"  Sample accounts created: {data['accounts'][:3]}")


class TestAttendanceHistory:
    """Test attendance history retrieval"""
    
    @pytest.fixture
    def employee_token(self):
        """Get employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": EMPLOYEE_SGIJC_EMAIL,
            "password": EMPLOYEE_SGIJC_PASSWORD
        })
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")
        pytest.skip("Employee login failed")
    
    def test_get_attendance_history(self, employee_token):
        """Test GET /api/attendance returns attendance records"""
        from datetime import datetime, timedelta
        
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        
        response = requests.get(
            f"{BASE_URL}/api/attendance?start_date={start_date}&end_date={end_date}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        print(f"Attendance history: {response.status_code}")
        
        assert response.status_code == 200, f"Failed to get attendance: {response.text}"
        
        data = response.json()
        print(f"✓ Attendance history: {len(data)} records found")
        
        # Check if any records have geo type
        geo_records = [r for r in data if r.get("attendance_type") == "geo"]
        biometric_records = [r for r in data if r.get("attendance_type") == "biometric"]
        print(f"  Geo records: {len(geo_records)}, Biometric records: {len(biometric_records)}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
