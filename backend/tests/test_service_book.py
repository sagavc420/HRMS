"""
Test Suite for Digital Service Book Feature
Tests: CRUD operations for service book entries (promotion, transfer, disciplinary)
Role-based access: HR/Admin/HOD can add, HR/Admin can delete, Employee cannot add/delete
"""
import pytest
import requests
import os
from datetime import datetime

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
CREDENTIALS = {
    "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123"},
    "hod": {"email": "hod.cs@sgi.edu", "password": "hod123"},
    "employee": {"email": "employee@sgi.edu", "password": "emp123"},
    "admin": {"email": "admin@sgi.edu", "password": "admin123"}
}

# Test employee ID (Sunita Verma - already has 3 service book entries)
TEST_EMPLOYEE_ID = "EMP779951F5"
TEST_ENTITY_ID = "entity_2f2fd8bf"


class TestServiceBookBackend:
    """Service Book API Tests"""
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        """Get HR authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("HR login failed")
    
    @pytest.fixture(scope="class")
    def hod_token(self):
        """Get HOD authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("HOD login failed")
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        """Get Employee authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Employee login failed")
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get Admin authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Admin login failed")
    
    def get_headers(self, token):
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    
    # ========== AUTHENTICATION TESTS ==========
    
    def test_hr_login(self):
        """Test HR can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        assert response.status_code == 200, f"HR login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hr"
        print("PASS: HR login successful")
    
    def test_hod_login(self):
        """Test HOD can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        assert response.status_code == 200, f"HOD login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hod"
        print("PASS: HOD login successful")
    
    def test_employee_login(self):
        """Test Employee can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        assert response.status_code == 200, f"Employee login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "employee"
        print("PASS: Employee login successful")
    
    # ========== GET SERVICE BOOK ENTRIES ==========
    
    def test_get_employee_service_book_hr(self, hr_token):
        """Test HR can get employee service book entries"""
        response = requests.get(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200, f"Failed to get service book: {response.text}"
        entries = response.json()
        assert isinstance(entries, list)
        print(f"PASS: HR retrieved {len(entries)} service book entries for {TEST_EMPLOYEE_ID}")
    
    def test_get_employee_service_book_sorted_by_date(self, hr_token):
        """Test service book entries are sorted by effective_date descending"""
        response = requests.get(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200
        entries = response.json()
        if len(entries) > 1:
            dates = [e.get("effective_date", "") for e in entries]
            assert dates == sorted(dates, reverse=True), "Entries not sorted by effective_date desc"
        print("PASS: Service book entries sorted by effective_date descending")
    
    # ========== CREATE PROMOTION ENTRY ==========
    
    def test_hr_create_promotion_entry(self, hr_token):
        """Test HR can create a promotion entry with all fields"""
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-15",
            "old_designation": "Assistant Professor",
            "new_designation": "Associate Professor",
            "old_pay_scale": "Level 10",
            "new_pay_scale": "Level 12",
            "old_basic_salary": 50000,
            "new_basic_salary": 65000,
            "order_reference": "TEST_PROMO_001",
            "remarks": "Test promotion entry"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200, f"Failed to create promotion: {response.text}"
        entry = response.json()
        assert entry["entry_type"] == "promotion"
        assert entry["new_designation"] == "Associate Professor"
        assert entry["old_designation"] == "Assistant Professor"
        assert entry["new_basic_salary"] == 65000
        assert entry["old_basic_salary"] == 50000
        assert "entry_id" in entry
        print(f"PASS: HR created promotion entry {entry['entry_id']}")
        return entry["entry_id"]
    
    def test_hod_create_promotion_entry(self, hod_token):
        """Test HOD can create a promotion entry"""
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-16",
            "old_designation": "Lecturer",
            "new_designation": "Senior Lecturer",
            "order_reference": "TEST_HOD_PROMO_001",
            "remarks": "HOD created promotion"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hod_token)
        )
        assert response.status_code == 200, f"HOD failed to create promotion: {response.text}"
        entry = response.json()
        assert entry["entry_type"] == "promotion"
        print(f"PASS: HOD created promotion entry {entry['entry_id']}")
    
    # ========== CREATE TRANSFER ENTRY ==========
    
    def test_hr_create_transfer_entry(self, hr_token):
        """Test HR can create a transfer entry with entity name resolution"""
        params = {
            "entry_type": "transfer",
            "effective_date": "2025-01-17",
            "from_entity_id": TEST_ENTITY_ID,
            "from_department": "Computer Science",
            "to_entity_id": TEST_ENTITY_ID,
            "to_department": "Information Technology",
            "transfer_reason": "Department restructuring",
            "order_reference": "TEST_TRANSFER_001",
            "remarks": "Test transfer entry"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200, f"Failed to create transfer: {response.text}"
        entry = response.json()
        assert entry["entry_type"] == "transfer"
        assert entry["from_department"] == "Computer Science"
        assert entry["to_department"] == "Information Technology"
        # Check entity name resolution
        assert "from_entity_name" in entry
        assert "to_entity_name" in entry
        print(f"PASS: HR created transfer entry {entry['entry_id']} with entity names resolved")
    
    # ========== CREATE DISCIPLINARY ENTRY ==========
    
    def test_hr_create_disciplinary_entry(self, hr_token):
        """Test HR can create a disciplinary entry"""
        params = {
            "entry_type": "disciplinary",
            "effective_date": "2025-01-18",
            "action_type": "Warning",
            "description": "Test disciplinary action - late attendance",
            "outcome": "Verbal warning issued",
            "order_reference": "TEST_DISC_001",
            "remarks": "Test disciplinary entry"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200, f"Failed to create disciplinary: {response.text}"
        entry = response.json()
        assert entry["entry_type"] == "disciplinary"
        assert entry["action_type"] == "Warning"
        assert entry["description"] == "Test disciplinary action - late attendance"
        assert entry["outcome"] == "Verbal warning issued"
        print(f"PASS: HR created disciplinary entry {entry['entry_id']}")
    
    # ========== ROLE-BASED ACCESS CONTROL ==========
    
    def test_employee_cannot_create_entry(self, employee_token):
        """Test Employee role cannot create service book entries (403)"""
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-19",
            "new_designation": "Should Fail"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(employee_token)
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}: {response.text}"
        print("PASS: Employee correctly denied from creating service book entry (403)")
    
    def test_employee_can_view_own_service_book(self, employee_token):
        """Test Employee can view service book entries (read access)"""
        response = requests.get(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            headers=self.get_headers(employee_token)
        )
        # Employee should be able to view (200) - this tests read access
        assert response.status_code == 200, f"Employee view failed: {response.text}"
        print("PASS: Employee can view service book entries")
    
    # ========== BULK SERVICE BOOK ENDPOINT ==========
    
    def test_bulk_service_book_hr(self, hr_token):
        """Test HR can access bulk service book endpoint"""
        response = requests.get(
            f"{BASE_URL}/api/service-book",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200, f"Bulk endpoint failed: {response.text}"
        entries = response.json()
        assert isinstance(entries, list)
        print(f"PASS: HR accessed bulk service book ({len(entries)} entries)")
    
    def test_bulk_service_book_filter_by_entity(self, hr_token):
        """Test bulk endpoint filtering by entity_id"""
        response = requests.get(
            f"{BASE_URL}/api/service-book?entity_id={TEST_ENTITY_ID}",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200
        entries = response.json()
        for entry in entries:
            assert entry.get("entity_id") == TEST_ENTITY_ID or entry.get("entity_id") == ""
        print(f"PASS: Bulk endpoint filtered by entity_id ({len(entries)} entries)")
    
    def test_bulk_service_book_filter_by_type(self, hr_token):
        """Test bulk endpoint filtering by entry_type"""
        response = requests.get(
            f"{BASE_URL}/api/service-book?entry_type=promotion",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200
        entries = response.json()
        for entry in entries:
            assert entry.get("entry_type") == "promotion"
        print(f"PASS: Bulk endpoint filtered by entry_type=promotion ({len(entries)} entries)")
    
    def test_bulk_service_book_filter_by_employee(self, hr_token):
        """Test bulk endpoint filtering by employee_id"""
        response = requests.get(
            f"{BASE_URL}/api/service-book?employee_id={TEST_EMPLOYEE_ID}",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 200
        entries = response.json()
        for entry in entries:
            assert entry.get("employee_id") == TEST_EMPLOYEE_ID
        print(f"PASS: Bulk endpoint filtered by employee_id ({len(entries)} entries)")
    
    def test_employee_cannot_access_bulk_endpoint(self, employee_token):
        """Test Employee cannot access bulk service book endpoint (403)"""
        response = requests.get(
            f"{BASE_URL}/api/service-book",
            headers=self.get_headers(employee_token)
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied from bulk service book endpoint (403)")
    
    # ========== DELETE SERVICE BOOK ENTRY ==========
    
    def test_hr_delete_entry(self, hr_token):
        """Test HR can delete a service book entry"""
        # First create an entry to delete
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-20",
            "new_designation": "To Be Deleted",
            "order_reference": "TEST_DELETE_001"
        }
        create_response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert create_response.status_code == 200
        entry_id = create_response.json()["entry_id"]
        
        # Now delete it
        delete_response = requests.delete(
            f"{BASE_URL}/api/service-book/{entry_id}",
            headers=self.get_headers(hr_token)
        )
        assert delete_response.status_code == 200, f"Delete failed: {delete_response.text}"
        
        # Verify it's deleted
        get_response = requests.get(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            headers=self.get_headers(hr_token)
        )
        entries = get_response.json()
        entry_ids = [e["entry_id"] for e in entries]
        assert entry_id not in entry_ids, "Entry still exists after deletion"
        print(f"PASS: HR deleted entry {entry_id} and verified removal")
    
    def test_employee_cannot_delete_entry(self, hr_token, employee_token):
        """Test Employee cannot delete service book entries (403)"""
        # First create an entry as HR
        params = {
            "entry_type": "disciplinary",
            "effective_date": "2025-01-21",
            "action_type": "Warning",
            "description": "Entry for delete test",
            "order_reference": "TEST_EMP_DELETE_001"
        }
        create_response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert create_response.status_code == 200
        entry_id = create_response.json()["entry_id"]
        
        # Try to delete as employee
        delete_response = requests.delete(
            f"{BASE_URL}/api/service-book/{entry_id}",
            headers=self.get_headers(employee_token)
        )
        assert delete_response.status_code == 403, f"Expected 403, got {delete_response.status_code}"
        print("PASS: Employee correctly denied from deleting service book entry (403)")
        
        # Cleanup - delete as HR
        requests.delete(f"{BASE_URL}/api/service-book/{entry_id}", headers=self.get_headers(hr_token))
    
    def test_hod_cannot_delete_entry(self, hr_token, hod_token):
        """Test HOD cannot delete service book entries (403)"""
        # First create an entry as HR
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-22",
            "new_designation": "HOD Delete Test",
            "order_reference": "TEST_HOD_DELETE_001"
        }
        create_response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert create_response.status_code == 200
        entry_id = create_response.json()["entry_id"]
        
        # Try to delete as HOD
        delete_response = requests.delete(
            f"{BASE_URL}/api/service-book/{entry_id}",
            headers=self.get_headers(hod_token)
        )
        assert delete_response.status_code == 403, f"Expected 403, got {delete_response.status_code}"
        print("PASS: HOD correctly denied from deleting service book entry (403)")
        
        # Cleanup - delete as HR
        requests.delete(f"{BASE_URL}/api/service-book/{entry_id}", headers=self.get_headers(hr_token))
    
    # ========== VALIDATION TESTS ==========
    
    def test_invalid_entry_type(self, hr_token):
        """Test invalid entry_type returns 400"""
        params = {
            "entry_type": "invalid_type",
            "effective_date": "2025-01-23"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 400, f"Expected 400, got {response.status_code}"
        print("PASS: Invalid entry_type correctly rejected (400)")
    
    def test_nonexistent_employee(self, hr_token):
        """Test creating entry for non-existent employee returns 404"""
        params = {
            "entry_type": "promotion",
            "effective_date": "2025-01-24",
            "new_designation": "Test"
        }
        response = requests.post(
            f"{BASE_URL}/api/employees/NONEXISTENT123/service-book",
            params=params,
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Non-existent employee correctly rejected (404)")
    
    def test_delete_nonexistent_entry(self, hr_token):
        """Test deleting non-existent entry returns 404"""
        response = requests.delete(
            f"{BASE_URL}/api/service-book/nonexistent_entry_id",
            headers=self.get_headers(hr_token)
        )
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Delete non-existent entry correctly rejected (404)")


# Cleanup fixture to remove test entries after all tests
@pytest.fixture(scope="module", autouse=True)
def cleanup_test_entries():
    """Cleanup TEST_ prefixed entries after tests"""
    yield
    # Cleanup after tests
    try:
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        if response.status_code == 200:
            token = response.json().get("access_token")
            headers = {"Authorization": f"Bearer {token}"}
            
            # Get all entries for test employee
            entries_response = requests.get(
                f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/service-book",
                headers=headers
            )
            if entries_response.status_code == 200:
                entries = entries_response.json()
                for entry in entries:
                    if entry.get("order_reference", "").startswith("TEST_"):
                        requests.delete(
                            f"{BASE_URL}/api/service-book/{entry['entry_id']}",
                            headers=headers
                        )
                        print(f"Cleaned up test entry: {entry['entry_id']}")
    except Exception as e:
        print(f"Cleanup error: {e}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
