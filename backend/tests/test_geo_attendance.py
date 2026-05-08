"""
Test suite for Geo-Tagged Attendance and Biometric Marking features.
Tests: Geo-fence configuration, Geo check-in/out, Biometric marking, Bulk marking, Role restrictions.
"""
import pytest
import requests
import os
from datetime import datetime

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_EMAIL = "hr.sgiec@sgi.edu"
HR_PASSWORD = "hr123"
ADMIN_EMAIL = "admin@sgi.edu"
ADMIN_PASSWORD = "admin123"
EMPLOYEE_EMAIL = "employee@sgi.edu"
EMPLOYEE_PASSWORD = "emp123"
FINANCE_EMAIL = "finance.sgi@sgi.edu"
FINANCE_PASSWORD = "finance123"

# Test entity IDs
ENTITY_SGIEC = "entity_sgiec001"
ENTITY_2F2FD8BF = "entity_2f2fd8bf"


@pytest.fixture(scope="module")
def hr_token():
    """Get HR user token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": HR_EMAIL,
        "password": HR_PASSWORD
    })
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("HR login failed")


@pytest.fixture(scope="module")
def admin_token():
    """Get Admin user token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": ADMIN_EMAIL,
        "password": ADMIN_PASSWORD
    })
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("Admin login failed")


@pytest.fixture(scope="module")
def employee_token():
    """Get Employee user token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": EMPLOYEE_EMAIL,
        "password": EMPLOYEE_PASSWORD
    })
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("Employee login failed")


@pytest.fixture(scope="module")
def finance_token():
    """Get Finance user token (has employee profile)"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": FINANCE_EMAIL,
        "password": FINANCE_PASSWORD
    })
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("Finance login failed")


class TestGeoFenceConfiguration:
    """Tests for geo-fence configuration endpoints"""
    
    def test_get_geofence_existing_entity(self, hr_token):
        """GET /api/geofence/{entity_id} returns config for existing entity"""
        response = requests.get(
            f"{BASE_URL}/api/geofence/{ENTITY_SGIEC}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        assert "entity_id" in data
        assert "enabled" in data
        assert "latitude" in data
        assert "longitude" in data
        assert "radius" in data
        assert "strict_mode" in data
        assert "grace_period" in data
        print(f"PASS: Geofence config retrieved for {ENTITY_SGIEC}")
    
    def test_get_geofence_nonexistent_entity_returns_default(self, hr_token):
        """GET /api/geofence/{entity_id} returns default config for non-existent entity"""
        response = requests.get(
            f"{BASE_URL}/api/geofence/entity_nonexistent_test",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["entity_id"] == "entity_nonexistent_test"
        assert data["enabled"] == False  # Default is disabled
        assert data["latitude"] == 0.0
        assert data["longitude"] == 0.0
        assert data["radius"] == 300  # Default radius
        print("PASS: Default geofence config returned for non-existent entity")
    
    def test_update_geofence_hr_allowed(self, hr_token):
        """PUT /api/geofence/{entity_id} - HR can update geofence config"""
        response = requests.put(
            f"{BASE_URL}/api/geofence/{ENTITY_SGIEC}",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json={
                "enabled": True,
                "latitude": 16.705,
                "longitude": 74.2433,
                "radius": 350,
                "strict_mode": False,
                "grace_period": 15
            }
        )
        assert response.status_code == 200
        data = response.json()
        assert data["enabled"] == True
        assert data["radius"] == 350
        assert data["grace_period"] == 15
        assert "updated_by" in data
        print("PASS: HR can update geofence configuration")
    
    def test_update_geofence_admin_allowed(self, admin_token):
        """PUT /api/geofence/{entity_id} - Admin can update geofence config"""
        response = requests.put(
            f"{BASE_URL}/api/geofence/{ENTITY_SGIEC}",
            headers={"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"},
            json={"radius": 300}
        )
        assert response.status_code == 200
        print("PASS: Admin can update geofence configuration")
    
    def test_update_geofence_employee_forbidden(self, employee_token):
        """PUT /api/geofence/{entity_id} - Employee cannot update geofence config"""
        response = requests.put(
            f"{BASE_URL}/api/geofence/{ENTITY_SGIEC}",
            headers={"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"},
            json={"radius": 500}
        )
        assert response.status_code == 403
        print("PASS: Employee cannot update geofence configuration (403)")


class TestMyAttendanceStatus:
    """Tests for my-status endpoint"""
    
    def test_my_status_hr_no_profile(self, hr_token):
        """GET /api/attendance/my-status - HR user without employee profile"""
        response = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["has_employee_profile"] == False
        assert data["status"] == "no_profile"
        print("PASS: HR user correctly shows no employee profile")
    
    def test_my_status_employee_with_profile(self, employee_token):
        """GET /api/attendance/my-status - Employee with profile"""
        response = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["has_employee_profile"] == True
        assert "employee_id" in data
        assert "entity_id" in data
        assert "status" in data
        assert "geofence_enabled" in data
        print(f"PASS: Employee status retrieved - {data['status']}")


class TestGeoCheckIn:
    """Tests for geo check-in/out functionality"""
    
    def test_geo_checkin_no_employee_profile(self, hr_token):
        """POST /api/attendance/geo-checkin - User without employee profile gets 404"""
        response = requests.post(
            f"{BASE_URL}/api/attendance/geo-checkin",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json={"latitude": 16.705, "longitude": 74.2433}
        )
        assert response.status_code == 404
        assert "Employee profile not found" in response.json()["detail"]
        print("PASS: Geo-checkin rejected for user without employee profile")
    
    def test_geo_checkin_strict_mode_outside_geofence(self, employee_token, hr_token):
        """POST /api/attendance/geo-checkin - Strict mode rejects outside geofence"""
        # First enable strict mode for the entity
        requests.put(
            f"{BASE_URL}/api/geofence/{ENTITY_2F2FD8BF}",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json={"enabled": True, "latitude": 16.705, "longitude": 74.2433, "radius": 300, "strict_mode": True}
        )
        
        # Try to check in from far away (about 1.5km)
        response = requests.post(
            f"{BASE_URL}/api/attendance/geo-checkin",
            headers={"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"},
            json={"latitude": 16.715, "longitude": 74.2533}
        )
        assert response.status_code == 403
        assert "Strict mode is enabled" in response.json()["detail"]
        print("PASS: Geo-checkin rejected outside geofence with strict mode")


class TestBiometricMarking:
    """Tests for biometric/HR manual attendance marking"""
    
    def test_biometric_mark_hr_allowed(self, hr_token):
        """POST /api/attendance/biometric - HR can mark attendance"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json={
                "employee_id": "EMP779951F5",
                "date": today,
                "status": "present",
                "check_in": "09:00:00",
                "check_out": "17:30:00",
                "remarks": "TEST_biometric_marking"
            }
        )
        assert response.status_code == 200
        data = response.json()
        assert "record" in data
        assert data["record"]["attendance_type"] == "biometric"
        assert data["record"]["marked_by"] is not None
        print("PASS: HR can mark biometric attendance")
    
    def test_biometric_mark_employee_forbidden(self, employee_token):
        """POST /api/attendance/biometric - Employee cannot mark biometric attendance"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric",
            headers={"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"},
            json={
                "employee_id": "EMP779951F5",
                "date": today,
                "status": "present"
            }
        )
        assert response.status_code == 403
        assert "Only HR/Admin" in response.json()["detail"]
        print("PASS: Employee cannot mark biometric attendance (403)")
    
    def test_biometric_mark_nonexistent_employee(self, hr_token):
        """POST /api/attendance/biometric - Non-existent employee returns 404"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json={
                "employee_id": "INVALID_EMP_ID",
                "date": today,
                "status": "present"
            }
        )
        assert response.status_code == 404
        print("PASS: Biometric marking returns 404 for non-existent employee")


class TestBulkBiometricMarking:
    """Tests for bulk biometric attendance marking"""
    
    def test_bulk_biometric_hr_allowed(self, hr_token):
        """POST /api/attendance/biometric/bulk - HR can bulk mark attendance"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric/bulk",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json=[
                {"employee_id": "EMP4957CFDF", "date": today, "status": "present"},
                {"employee_id": "EMP854D96AD", "date": today, "status": "present"}
            ]
        )
        assert response.status_code == 200
        data = response.json()
        assert "created" in data or "updated" in data
        assert "errors" in data
        print(f"PASS: Bulk biometric marking - created: {data.get('created', 0)}, updated: {data.get('updated', 0)}")
    
    def test_bulk_biometric_with_invalid_employees(self, hr_token):
        """POST /api/attendance/biometric/bulk - Returns errors for invalid employees"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric/bulk",
            headers={"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"},
            json=[
                {"employee_id": "INVALID_EMP_1", "date": today, "status": "present"},
                {"employee_id": "INVALID_EMP_2", "date": today, "status": "absent"}
            ]
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["errors"]) == 2
        assert "not found" in data["errors"][0]
        print("PASS: Bulk biometric returns errors for non-existent employees")
    
    def test_bulk_biometric_employee_forbidden(self, employee_token):
        """POST /api/attendance/biometric/bulk - Employee cannot bulk mark"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/attendance/biometric/bulk",
            headers={"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"},
            json=[{"employee_id": "EMP779951F5", "date": today, "status": "present"}]
        )
        assert response.status_code == 403
        print("PASS: Employee cannot bulk mark biometric attendance (403)")


class TestAttendanceRecordsWithNewFields:
    """Tests for attendance records with new geo fields"""
    
    def test_attendance_records_have_new_fields(self, hr_token):
        """GET /api/attendance - Records include new geo fields"""
        response = requests.get(
            f"{BASE_URL}/api/attendance",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        if len(data) > 0:
            record = data[0]
            # Check that new fields exist in schema (may be null)
            assert "attendance_type" in record
            assert "marked_by" in record
            # These fields may be null for non-geo records
            print(f"PASS: Attendance records have new fields - type: {record.get('attendance_type')}")
        else:
            print("PASS: Attendance endpoint works (no records to verify fields)")
    
    def test_attendance_filter_by_date(self, hr_token):
        """GET /api/attendance?date=YYYY-MM-DD - Filter by date works"""
        today = datetime.now().strftime("%Y-%m-%d")
        response = requests.get(
            f"{BASE_URL}/api/attendance?date={today}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        for record in data:
            assert record["date"] == today
        print(f"PASS: Attendance filter by date works - {len(data)} records for {today}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
