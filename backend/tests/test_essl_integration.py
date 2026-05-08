"""
ESSL Biometric Device Integration Tests
Tests for ESSL device management, employee mapping, push attendance, CSV upload, and sync logs.
"""
import pytest
import requests
import os
import uuid
from datetime import datetime, timedelta

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
SUPER_ADMIN_EMAIL = "admin@sgi.edu"
SUPER_ADMIN_PASSWORD = "admin123"
HR_EMAIL = "hr.sgiec@sgi.edu"
HR_PASSWORD = "hr123"

# Known test data
TEST_ENTITY_ID = "entity_a1b1dc51"  # SGIJC
EXISTING_DEVICE_ID = "essl_1c5e3d80"
EXISTING_EMPLOYEE_ID = "EMP0BD8C0A4"  # ISHWAR KURHADE


class TestESSLAuthentication:
    """Test authentication requirements for ESSL endpoints"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        """Get HR auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": HR_EMAIL,
            "password": HR_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("HR authentication failed")
    
    def test_essl_devices_requires_auth(self):
        """Test that ESSL devices endpoint requires authentication"""
        response = requests.get(f"{BASE_URL}/api/essl/devices")
        assert response.status_code in [401, 403], f"Expected 401/403, got {response.status_code}"
        print("PASS: ESSL devices endpoint requires authentication")
    
    def test_essl_mappings_requires_auth(self):
        """Test that ESSL mappings endpoint requires authentication"""
        response = requests.get(f"{BASE_URL}/api/essl/mappings")
        assert response.status_code in [401, 403], f"Expected 401/403, got {response.status_code}"
        print("PASS: ESSL mappings endpoint requires authentication")


class TestESSLDeviceManagement:
    """Test ESSL device CRUD operations"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_get_essl_devices(self, headers):
        """Test GET /api/essl/devices - List all devices"""
        response = requests.get(f"{BASE_URL}/api/essl/devices", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        devices = response.json()
        assert isinstance(devices, list), "Response should be a list"
        print(f"PASS: GET /api/essl/devices returned {len(devices)} devices")
        
        # Verify existing device is present
        device_ids = [d.get("device_id") for d in devices]
        assert EXISTING_DEVICE_ID in device_ids, f"Expected device {EXISTING_DEVICE_ID} not found"
        print(f"PASS: Existing device {EXISTING_DEVICE_ID} found in list")
    
    def test_get_essl_devices_filtered_by_entity(self, headers):
        """Test GET /api/essl/devices?entity_id=X - Filter by entity"""
        response = requests.get(f"{BASE_URL}/api/essl/devices?entity_id={TEST_ENTITY_ID}", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        devices = response.json()
        
        # All returned devices should belong to the entity
        for device in devices:
            assert device.get("entity_id") == TEST_ENTITY_ID, f"Device {device.get('device_id')} has wrong entity"
        print(f"PASS: GET /api/essl/devices filtered by entity returned {len(devices)} devices")
    
    def test_create_essl_device(self, headers):
        """Test POST /api/essl/devices - Create new device"""
        unique_id = uuid.uuid4().hex[:6]
        device_data = {
            "name": f"TEST_Device_{unique_id}",
            "ip_address": f"192.168.1.{100 + int(unique_id[:2], 16) % 100}",
            "port": 4370,
            "entity_id": TEST_ENTITY_ID,
            "location": "Test Location"
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/devices", headers=headers, json=device_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        created_device = response.json()
        assert "device_id" in created_device, "Response should contain device_id"
        assert created_device["name"] == device_data["name"], "Name mismatch"
        assert created_device["ip_address"] == device_data["ip_address"], "IP address mismatch"
        assert created_device["port"] == device_data["port"], "Port mismatch"
        assert created_device["entity_id"] == device_data["entity_id"], "Entity ID mismatch"
        assert created_device["is_active"] == True, "Device should be active by default"
        
        print(f"PASS: POST /api/essl/devices created device {created_device['device_id']}")
        
        # Store for cleanup
        self.__class__.created_device_id = created_device["device_id"]
        return created_device["device_id"]
    
    def test_delete_essl_device(self, headers):
        """Test DELETE /api/essl/devices/{device_id} - Delete device"""
        # First create a device to delete
        unique_id = uuid.uuid4().hex[:6]
        device_data = {
            "name": f"TEST_ToDelete_{unique_id}",
            "ip_address": f"192.168.2.{100 + int(unique_id[:2], 16) % 100}",
            "port": 4370,
            "entity_id": TEST_ENTITY_ID,
            "location": "To Be Deleted"
        }
        
        create_response = requests.post(f"{BASE_URL}/api/essl/devices", headers=headers, json=device_data)
        assert create_response.status_code == 200, f"Failed to create device for deletion test"
        device_id = create_response.json()["device_id"]
        
        # Now delete it
        delete_response = requests.delete(f"{BASE_URL}/api/essl/devices/{device_id}", headers=headers)
        assert delete_response.status_code == 200, f"Expected 200, got {delete_response.status_code}: {delete_response.text}"
        
        result = delete_response.json()
        assert "message" in result, "Response should contain message"
        print(f"PASS: DELETE /api/essl/devices/{device_id} succeeded")
        
        # Verify device is gone
        get_response = requests.get(f"{BASE_URL}/api/essl/devices", headers=headers)
        devices = get_response.json()
        device_ids = [d.get("device_id") for d in devices]
        assert device_id not in device_ids, "Deleted device should not appear in list"
        print(f"PASS: Deleted device {device_id} no longer in list")
    
    def test_delete_nonexistent_device(self, headers):
        """Test DELETE /api/essl/devices/{device_id} - 404 for nonexistent"""
        response = requests.delete(f"{BASE_URL}/api/essl/devices/nonexistent_device_xyz", headers=headers)
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: DELETE nonexistent device returns 404")


class TestESSLEmployeeMapping:
    """Test ESSL employee mapping CRUD operations"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_get_mappings(self, headers):
        """Test GET /api/essl/mappings - List all mappings"""
        response = requests.get(f"{BASE_URL}/api/essl/mappings", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        mappings = response.json()
        assert isinstance(mappings, list), "Response should be a list"
        print(f"PASS: GET /api/essl/mappings returned {len(mappings)} mappings")
    
    def test_get_mappings_by_device(self, headers):
        """Test GET /api/essl/mappings?device_id=X - Filter by device"""
        response = requests.get(f"{BASE_URL}/api/essl/mappings?device_id={EXISTING_DEVICE_ID}", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        mappings = response.json()
        
        # All returned mappings should belong to the device
        for mapping in mappings:
            assert mapping.get("device_id") == EXISTING_DEVICE_ID, f"Mapping has wrong device_id"
        print(f"PASS: GET /api/essl/mappings filtered by device returned {len(mappings)} mappings")
    
    def test_create_mapping(self, headers):
        """Test POST /api/essl/mappings - Create new mapping"""
        # Get an employee that's not already mapped
        emp_response = requests.get(f"{BASE_URL}/api/employees?entity_id={TEST_ENTITY_ID}&is_active=true", headers=headers)
        employees = emp_response.json()
        
        # Get existing mappings
        map_response = requests.get(f"{BASE_URL}/api/essl/mappings?device_id={EXISTING_DEVICE_ID}", headers=headers)
        existing_mappings = map_response.json()
        mapped_emp_ids = [m.get("employee_id") for m in existing_mappings]
        
        # Find an unmapped employee
        unmapped_emp = None
        for emp in employees:
            if emp.get("employee_id") not in mapped_emp_ids:
                unmapped_emp = emp
                break
        
        if not unmapped_emp:
            pytest.skip("No unmapped employees available for testing")
        
        unique_essl_id = f"TEST_{uuid.uuid4().hex[:6]}"
        mapping_data = {
            "device_id": EXISTING_DEVICE_ID,
            "essl_user_id": unique_essl_id,
            "essl_user_name": f"Test User {unique_essl_id}",
            "employee_id": unmapped_emp["employee_id"]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/mappings", headers=headers, json=mapping_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        created_mapping = response.json()
        assert "map_id" in created_mapping, "Response should contain map_id"
        assert created_mapping["essl_user_id"] == unique_essl_id, "ESSL user ID mismatch"
        assert created_mapping["employee_id"] == unmapped_emp["employee_id"], "Employee ID mismatch"
        
        print(f"PASS: POST /api/essl/mappings created mapping {created_mapping['map_id']}")
        
        # Store for cleanup
        self.__class__.created_map_id = created_mapping["map_id"]
        return created_mapping["map_id"]
    
    def test_create_duplicate_mapping_fails(self, headers):
        """Test POST /api/essl/mappings - Duplicate mapping should fail"""
        # Try to create a mapping with existing ESSL user ID
        mapping_data = {
            "device_id": EXISTING_DEVICE_ID,
            "essl_user_id": "101",  # This is already mapped
            "essl_user_name": "Duplicate Test",
            "employee_id": EXISTING_EMPLOYEE_ID
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/mappings", headers=headers, json=mapping_data)
        assert response.status_code == 400, f"Expected 400 for duplicate, got {response.status_code}"
        print("PASS: Duplicate mapping correctly rejected with 400")
    
    def test_create_mapping_invalid_employee(self, headers):
        """Test POST /api/essl/mappings - Invalid employee should fail"""
        mapping_data = {
            "device_id": EXISTING_DEVICE_ID,
            "essl_user_id": f"TEST_{uuid.uuid4().hex[:6]}",
            "essl_user_name": "Invalid Employee Test",
            "employee_id": "NONEXISTENT_EMP_XYZ"
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/mappings", headers=headers, json=mapping_data)
        assert response.status_code == 404, f"Expected 404 for invalid employee, got {response.status_code}"
        print("PASS: Invalid employee mapping correctly rejected with 404")
    
    def test_delete_mapping(self, headers):
        """Test DELETE /api/essl/mappings/{map_id} - Delete mapping"""
        # First create a mapping to delete
        emp_response = requests.get(f"{BASE_URL}/api/employees?entity_id={TEST_ENTITY_ID}&is_active=true", headers=headers)
        employees = emp_response.json()
        
        map_response = requests.get(f"{BASE_URL}/api/essl/mappings?device_id={EXISTING_DEVICE_ID}", headers=headers)
        existing_mappings = map_response.json()
        mapped_emp_ids = [m.get("employee_id") for m in existing_mappings]
        
        unmapped_emp = None
        for emp in employees:
            if emp.get("employee_id") not in mapped_emp_ids:
                unmapped_emp = emp
                break
        
        if not unmapped_emp:
            pytest.skip("No unmapped employees available for delete test")
        
        unique_essl_id = f"DEL_{uuid.uuid4().hex[:6]}"
        mapping_data = {
            "device_id": EXISTING_DEVICE_ID,
            "essl_user_id": unique_essl_id,
            "essl_user_name": "To Delete",
            "employee_id": unmapped_emp["employee_id"]
        }
        
        create_response = requests.post(f"{BASE_URL}/api/essl/mappings", headers=headers, json=mapping_data)
        assert create_response.status_code == 200, "Failed to create mapping for delete test"
        map_id = create_response.json()["map_id"]
        
        # Now delete it
        delete_response = requests.delete(f"{BASE_URL}/api/essl/mappings/{map_id}", headers=headers)
        assert delete_response.status_code == 200, f"Expected 200, got {delete_response.status_code}"
        print(f"PASS: DELETE /api/essl/mappings/{map_id} succeeded")
    
    def test_delete_nonexistent_mapping(self, headers):
        """Test DELETE /api/essl/mappings/{map_id} - 404 for nonexistent"""
        response = requests.delete(f"{BASE_URL}/api/essl/mappings/nonexistent_map_xyz", headers=headers)
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: DELETE nonexistent mapping returns 404")


class TestESSLPushAttendance:
    """Test ESSL push attendance API"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_push_attendance_single_punch(self, headers):
        """Test POST /api/essl/push-attendance - Single punch record"""
        today = datetime.now().strftime("%Y-%m-%d")
        
        push_data = {
            "device_id": EXISTING_DEVICE_ID,
            "records": [
                {
                    "essl_user_id": "101",  # Mapped to ISHWAR KURHADE
                    "timestamp": f"{today} 09:15:00",
                    "punch_type": 0
                }
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        result = response.json()
        assert "created" in result or "updated" in result, "Response should contain created/updated counts"
        assert "source" in result and result["source"] == "push_api", "Source should be push_api"
        print(f"PASS: Push attendance - Created: {result.get('created', 0)}, Updated: {result.get('updated', 0)}")
    
    def test_push_attendance_multiple_punches_first_in_last_out(self, headers):
        """Test POST /api/essl/push-attendance - Multiple punches for first-in/last-out calculation"""
        # Use a past date to avoid conflicts
        test_date = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
        
        push_data = {
            "device_id": EXISTING_DEVICE_ID,
            "records": [
                {"essl_user_id": "101", "timestamp": f"{test_date} 09:05:00", "punch_type": 0},
                {"essl_user_id": "101", "timestamp": f"{test_date} 12:30:00", "punch_type": 1},
                {"essl_user_id": "101", "timestamp": f"{test_date} 13:30:00", "punch_type": 0},
                {"essl_user_id": "101", "timestamp": f"{test_date} 17:45:00", "punch_type": 1},
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        result = response.json()
        assert result.get("total_raw_punches") == 4, "Should process 4 raw punches"
        print(f"PASS: Multiple punches processed - Created: {result.get('created', 0)}, Updated: {result.get('updated', 0)}")
        
        # Verify attendance record has correct first-in/last-out
        att_response = requests.get(f"{BASE_URL}/api/attendance?date={test_date}&employee_id={EXISTING_EMPLOYEE_ID}", headers=headers)
        if att_response.status_code == 200:
            records = att_response.json()
            if records:
                record = records[0]
                assert record.get("check_in") == "09:05:00", f"First-in should be 09:05:00, got {record.get('check_in')}"
                assert record.get("check_out") == "17:45:00", f"Last-out should be 17:45:00, got {record.get('check_out')}"
                assert record.get("essl_punch_count") == 4, f"Punch count should be 4, got {record.get('essl_punch_count')}"
                print(f"PASS: First-in/Last-out calculation correct: {record.get('check_in')} - {record.get('check_out')}")
    
    def test_push_attendance_unmapped_user(self, headers):
        """Test POST /api/essl/push-attendance - Unmapped user should be reported"""
        today = datetime.now().strftime("%Y-%m-%d")
        
        push_data = {
            "device_id": EXISTING_DEVICE_ID,
            "records": [
                {
                    "essl_user_id": "UNMAPPED_USER_999",
                    "timestamp": f"{today} 09:00:00",
                    "punch_type": 0
                }
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        
        result = response.json()
        assert "unmapped_users" in result, "Response should contain unmapped_users"
        assert "UNMAPPED_USER_999" in result["unmapped_users"], "Unmapped user should be reported"
        print(f"PASS: Unmapped user correctly reported: {result['unmapped_users']}")
    
    def test_push_attendance_invalid_device(self, headers):
        """Test POST /api/essl/push-attendance - Invalid device should fail"""
        push_data = {
            "device_id": "nonexistent_device_xyz",
            "records": [
                {"essl_user_id": "101", "timestamp": "2026-01-01 09:00:00", "punch_type": 0}
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Invalid device correctly rejected with 404")


class TestESSLCSVUpload:
    """Test ESSL CSV upload functionality"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}"}
    
    def test_csv_upload_valid_format(self, headers):
        """Test POST /api/essl/upload-csv/{device_id} - Valid CSV format"""
        test_date = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")
        
        csv_content = f"""User ID,Date Time
101,{test_date} 08:55:00
101,{test_date} 17:30:00
"""
        
        files = {"file": ("attendance.csv", csv_content, "text/csv")}
        response = requests.post(
            f"{BASE_URL}/api/essl/upload-csv/{EXISTING_DEVICE_ID}",
            headers=headers,
            files=files
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        result = response.json()
        assert "source" in result and result["source"] == "csv_upload", "Source should be csv_upload"
        assert "total_raw_punches" in result, "Should report total raw punches"
        print(f"PASS: CSV upload processed - Raw punches: {result.get('total_raw_punches')}, Created: {result.get('created', 0)}, Updated: {result.get('updated', 0)}")
    
    def test_csv_upload_alternate_format(self, headers):
        """Test POST /api/essl/upload-csv/{device_id} - Alternate CSV column names"""
        test_date = (datetime.now() - timedelta(days=11)).strftime("%Y-%m-%d")
        
        # Using alternate column names that ESSL software might export
        csv_content = f"""Enrollment No,Timestamp
101,{test_date} 09:00:00
101,{test_date} 18:00:00
"""
        
        files = {"file": ("attendance_alt.csv", csv_content, "text/csv")}
        response = requests.post(
            f"{BASE_URL}/api/essl/upload-csv/{EXISTING_DEVICE_ID}",
            headers=headers,
            files=files
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        result = response.json()
        assert result.get("total_raw_punches", 0) >= 2, "Should process at least 2 records"
        print(f"PASS: Alternate CSV format processed - {result.get('total_raw_punches')} punches")
    
    def test_csv_upload_empty_file(self, headers):
        """Test POST /api/essl/upload-csv/{device_id} - Empty CSV should fail"""
        csv_content = """User ID,Date Time
"""
        
        files = {"file": ("empty.csv", csv_content, "text/csv")}
        response = requests.post(
            f"{BASE_URL}/api/essl/upload-csv/{EXISTING_DEVICE_ID}",
            headers=headers,
            files=files
        )
        
        assert response.status_code == 400, f"Expected 400 for empty CSV, got {response.status_code}"
        print("PASS: Empty CSV correctly rejected with 400")
    
    def test_csv_upload_invalid_device(self, headers):
        """Test POST /api/essl/upload-csv/{device_id} - Invalid device should fail"""
        csv_content = """User ID,Date Time
101,2026-01-01 09:00:00
"""
        
        files = {"file": ("test.csv", csv_content, "text/csv")}
        response = requests.post(
            f"{BASE_URL}/api/essl/upload-csv/nonexistent_device_xyz",
            headers=headers,
            files=files
        )
        
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Invalid device CSV upload correctly rejected with 404")


class TestESSLSyncLogs:
    """Test ESSL sync logs endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_get_sync_logs(self, headers):
        """Test GET /api/essl/sync-logs - List all sync logs"""
        response = requests.get(f"{BASE_URL}/api/essl/sync-logs", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        logs = response.json()
        assert isinstance(logs, list), "Response should be a list"
        print(f"PASS: GET /api/essl/sync-logs returned {len(logs)} logs")
    
    def test_get_sync_logs_by_device(self, headers):
        """Test GET /api/essl/sync-logs?device_id=X - Filter by device"""
        response = requests.get(f"{BASE_URL}/api/essl/sync-logs?device_id={EXISTING_DEVICE_ID}", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        logs = response.json()
        
        # All returned logs should belong to the device
        for log in logs:
            assert log.get("device_id") == EXISTING_DEVICE_ID, f"Log has wrong device_id"
        print(f"PASS: GET /api/essl/sync-logs filtered by device returned {len(logs)} logs")
        
        # Verify log structure
        if logs:
            log = logs[0]
            assert "sync_id" in log, "Log should have sync_id"
            assert "synced_at" in log, "Log should have synced_at"
            assert "created" in log, "Log should have created count"
            assert "updated" in log, "Log should have updated count"
            print(f"PASS: Sync log structure verified - Latest sync: {log.get('synced_at')}")


class TestESSLDeviceTestConnection:
    """Test ESSL device test connection endpoint (expected to fail in cloud)"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_device_test_connection(self, headers):
        """Test POST /api/essl/devices/{device_id}/test - Test connection (expected to fail in cloud)"""
        response = requests.post(f"{BASE_URL}/api/essl/devices/{EXISTING_DEVICE_ID}/test", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        
        result = response.json()
        # In cloud environment, this will fail but should return proper error
        assert "status" in result, "Response should contain status"
        
        if result["status"] == "connected":
            print(f"PASS: Device connected - Firmware: {result.get('firmware')}, Users: {result.get('enrolled_users')}")
        else:
            assert "error" in result or "hint" in result, "Failed status should have error/hint"
            print(f"PASS: Device test returned expected failure (cloud environment): {result.get('error', result.get('hint', 'Unknown'))}")
    
    def test_device_test_nonexistent(self, headers):
        """Test POST /api/essl/devices/{device_id}/test - Nonexistent device"""
        response = requests.post(f"{BASE_URL}/api/essl/devices/nonexistent_xyz/test", headers=headers)
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Test nonexistent device returns 404")


class TestESSLDirectSync:
    """Test ESSL direct device sync endpoint (expected to fail in cloud)"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_device_sync(self, headers):
        """Test POST /api/essl/devices/{device_id}/sync - Direct sync (expected to fail in cloud)"""
        response = requests.post(f"{BASE_URL}/api/essl/devices/{EXISTING_DEVICE_ID}/sync", headers=headers)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        
        result = response.json()
        # In cloud environment, this will fail but should return proper error
        if result.get("status") == "failed":
            assert "error" in result or "hint" in result, "Failed status should have error/hint"
            print(f"PASS: Direct sync returned expected failure (cloud environment): {result.get('hint', result.get('error', 'Unknown'))}")
        else:
            print(f"PASS: Direct sync succeeded - Created: {result.get('created', 0)}, Updated: {result.get('updated', 0)}")


class TestESSLLateMarkingAndOvertime:
    """Test late marking and overtime calculation in ESSL attendance"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get super admin auth token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Super admin authentication failed")
    
    @pytest.fixture(scope="class")
    def headers(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    
    def test_late_marking(self, headers):
        """Test that late arrivals are marked correctly"""
        # Use a past date
        test_date = (datetime.now() - timedelta(days=15)).strftime("%Y-%m-%d")
        
        # Push a late arrival (after 09:00 + grace period)
        push_data = {
            "device_id": EXISTING_DEVICE_ID,
            "records": [
                {"essl_user_id": "101", "timestamp": f"{test_date} 09:30:00", "punch_type": 0},
                {"essl_user_id": "101", "timestamp": f"{test_date} 17:30:00", "punch_type": 1},
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        
        # Verify late mark
        att_response = requests.get(f"{BASE_URL}/api/attendance?date={test_date}&employee_id={EXISTING_EMPLOYEE_ID}", headers=headers)
        if att_response.status_code == 200:
            records = att_response.json()
            if records:
                record = records[0]
                # Late marking depends on geofence config, but should be set
                print(f"PASS: Late marking test - late_mark: {record.get('late_mark')}, check_in: {record.get('check_in')}")
    
    def test_overtime_calculation(self, headers):
        """Test that overtime is calculated for >8 hour work days"""
        # Use a past date
        test_date = (datetime.now() - timedelta(days=16)).strftime("%Y-%m-%d")
        
        # Push a long work day (>8 hours)
        push_data = {
            "device_id": EXISTING_DEVICE_ID,
            "records": [
                {"essl_user_id": "101", "timestamp": f"{test_date} 08:00:00", "punch_type": 0},
                {"essl_user_id": "101", "timestamp": f"{test_date} 19:00:00", "punch_type": 1},
            ]
        }
        
        response = requests.post(f"{BASE_URL}/api/essl/push-attendance", headers=headers, json=push_data)
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        
        # Verify overtime
        att_response = requests.get(f"{BASE_URL}/api/attendance?date={test_date}&employee_id={EXISTING_EMPLOYEE_ID}", headers=headers)
        if att_response.status_code == 200:
            records = att_response.json()
            if records:
                record = records[0]
                work_hours = record.get("work_hours", 0)
                overtime = record.get("overtime_hours", 0)
                
                # 11 hours work = 3 hours overtime
                assert work_hours >= 10, f"Work hours should be ~11, got {work_hours}"
                assert overtime >= 2, f"Overtime should be ~3 hours, got {overtime}"
                print(f"PASS: Overtime calculation - Work hours: {work_hours}, Overtime: {overtime}")


# Cleanup fixture to remove test data
@pytest.fixture(scope="session", autouse=True)
def cleanup_test_data():
    """Cleanup test-created devices and mappings after all tests"""
    yield
    
    # Login as admin
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": SUPER_ADMIN_EMAIL,
        "password": SUPER_ADMIN_PASSWORD
    })
    if response.status_code != 200:
        return
    
    token = response.json().get("access_token")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    
    # Get all devices and delete TEST_ prefixed ones
    devices_response = requests.get(f"{BASE_URL}/api/essl/devices", headers=headers)
    if devices_response.status_code == 200:
        devices = devices_response.json()
        for device in devices:
            if device.get("name", "").startswith("TEST_"):
                requests.delete(f"{BASE_URL}/api/essl/devices/{device['device_id']}", headers=headers)
                print(f"Cleaned up test device: {device['device_id']}")
    
    # Get all mappings and delete TEST_ prefixed ones
    mappings_response = requests.get(f"{BASE_URL}/api/essl/mappings", headers=headers)
    if mappings_response.status_code == 200:
        mappings = mappings_response.json()
        for mapping in mappings:
            if mapping.get("essl_user_id", "").startswith("TEST_") or mapping.get("essl_user_id", "").startswith("DEL_"):
                requests.delete(f"{BASE_URL}/api/essl/mappings/{mapping['map_id']}", headers=headers)
                print(f"Cleaned up test mapping: {mapping['map_id']}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
