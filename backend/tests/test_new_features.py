"""
Comprehensive tests for HRMS new features - Iteration 8
Features tested:
1. Finance Manager login and role permissions
2. Finance workflow: verify/reject/mark-paid payroll
3. Bank export CSV
4. Events CRUD (create, get, get today)
5. Employee exit management
6. Relieving and experience letter download
7. Custom reports download (employee details, bank details, monthly salary)
8. Employee photo upload API
"""
import pytest
import requests
import os
from datetime import datetime, timedelta

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
TEST_CREDENTIALS = {
    "super_admin": {"email": "admin@sgi.edu", "password": "admin123"},
    "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123"},
    "finance_sgi": {"email": "finance.sgi@sgi.edu", "password": "finance123"},
    "finance_sgis": {"email": "finance.sgis@sgi.edu", "password": "finance123"},
    "employee": {"email": "employee.user@sgi.edu", "password": "employee123"},
}


class TestAuth:
    """Authentication tests for different roles"""
    
    def test_admin_login(self):
        """Test super admin login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["super_admin"])
        assert response.status_code == 200, f"Admin login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "super_admin"
        print(f"✓ Super admin login successful - role: {data['user']['role']}")

    def test_hr_login(self):
        """Test HR login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["hr"])
        assert response.status_code == 200, f"HR login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hr"
        print(f"✓ HR login successful - role: {data['user']['role']}")

    def test_finance_manager_login(self):
        """Test Finance Manager login (SGI)"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["finance_sgi"])
        assert response.status_code == 200, f"Finance login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "finance"
        # Verify finance role has payroll permissions
        permissions = data["user"].get("permissions", [])
        assert "payroll.view" in permissions or "payroll.view_all" in permissions, "Finance should have payroll permissions"
        print(f"✓ Finance Manager login successful - role: {data['user']['role']}, permissions: {len(permissions)}")


@pytest.fixture
def admin_token():
    """Get admin token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["super_admin"])
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("Admin login failed")

@pytest.fixture
def hr_token():
    """Get HR token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["hr"])
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("HR login failed")

@pytest.fixture
def finance_token():
    """Get Finance Manager token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=TEST_CREDENTIALS["finance_sgi"])
    if response.status_code == 200:
        return response.json()["access_token"]
    pytest.skip("Finance login failed")


class TestEventsAPI:
    """Test Events CRUD operations"""

    def test_get_all_events(self, admin_token):
        """Test getting all events"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/events", headers=headers)
        assert response.status_code == 200, f"Get events failed: {response.text}"
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ Get all events successful - found {len(data)} events")

    def test_get_today_events(self, admin_token):
        """Test getting today's events for dashboard"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/events/today", headers=headers)
        assert response.status_code == 200, f"Get today events failed: {response.text}"
        data = response.json()
        assert "events" in data
        print(f"✓ Get today events successful - found {len(data['events'])} events")

    def test_create_event(self, admin_token):
        """Test creating a new event"""
        headers = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
        event_data = {
            "title": f"TEST_Event_{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "description": "Test event for automated testing",
            "event_date": (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d"),
            "event_type": "Meeting"
        }
        response = requests.post(f"{BASE_URL}/api/events", headers=headers, json=event_data)
        assert response.status_code == 200, f"Create event failed: {response.text}"
        data = response.json()
        assert "event_id" in data
        assert data["title"] == event_data["title"]
        print(f"✓ Create event successful - event_id: {data['event_id']}")
        return data["event_id"]


class TestFinanceWorkflow:
    """Test Finance Manager payroll workflow"""

    def test_finance_can_view_payroll(self, finance_token):
        """Finance Manager should be able to view payroll records"""
        headers = {"Authorization": f"Bearer {finance_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200, f"Finance view payroll failed: {response.text}"
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ Finance can view payroll - found {len(data)} records")

    def test_finance_verify_payroll(self, admin_token, finance_token):
        """Test Finance Manager can verify (finalize) payroll"""
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        finance_headers = {"Authorization": f"Bearer {finance_token}"}
        
        # Get a payroll record with status 'approved' or 'processed'
        response = requests.get(f"{BASE_URL}/api/payroll", headers=admin_headers)
        assert response.status_code == 200
        records = response.json()
        
        verifiable = [r for r in records if r.get("status") in ["approved", "processed"]]
        if not verifiable:
            pytest.skip("No payroll records available to verify")
        
        payroll_id = verifiable[0]["payroll_id"]
        
        # Finance verifies the payroll
        response = requests.put(
            f"{BASE_URL}/api/payroll/{payroll_id}/finance-review?action=verify",
            headers=finance_headers
        )
        assert response.status_code == 200, f"Finance verify failed: {response.text}"
        data = response.json()
        assert data.get("status") == "finalized"
        print(f"✓ Finance verify payroll successful - {payroll_id} now finalized")
        return payroll_id

    def test_finance_reject_payroll(self, admin_token, finance_token):
        """Test Finance Manager can reject (send back) payroll"""
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        finance_headers = {"Authorization": f"Bearer {finance_token}"}
        
        # Get a payroll record with status 'approved' or 'processed'
        response = requests.get(f"{BASE_URL}/api/payroll", headers=admin_headers)
        records = response.json()
        
        rejectable = [r for r in records if r.get("status") in ["approved", "processed"]]
        if not rejectable:
            pytest.skip("No payroll records available to reject")
        
        payroll_id = rejectable[0]["payroll_id"]
        
        # Finance rejects the payroll
        response = requests.put(
            f"{BASE_URL}/api/payroll/{payroll_id}/finance-review?action=reject&comment=Needs correction in deductions",
            headers=finance_headers
        )
        assert response.status_code == 200, f"Finance reject failed: {response.text}"
        data = response.json()
        assert data.get("status") == "corrections_needed"
        print(f"✓ Finance reject payroll successful - {payroll_id} now needs corrections")

    def test_finance_mark_paid(self, admin_token, finance_token):
        """Test Finance Manager can mark finalized payroll as paid"""
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        finance_headers = {"Authorization": f"Bearer {finance_token}"}
        
        # Get finalized payroll records
        response = requests.get(f"{BASE_URL}/api/payroll", headers=admin_headers)
        records = response.json()
        
        finalized = [r for r in records if r.get("status") == "finalized"]
        if not finalized:
            pytest.skip("No finalized payroll records available to mark as paid")
        
        payroll_id = finalized[0]["payroll_id"]
        
        # Finance marks as paid
        response = requests.put(
            f"{BASE_URL}/api/payroll/{payroll_id}/mark-paid",
            headers=finance_headers
        )
        assert response.status_code == 200, f"Mark paid failed: {response.text}"
        data = response.json()
        assert data.get("status") == "paid"
        print(f"✓ Finance mark paid successful - {payroll_id} now paid")


class TestBankExport:
    """Test Bank Export functionality"""

    def test_bank_export_csv(self, finance_token):
        """Test Finance Manager can export bank details as CSV"""
        headers = {"Authorization": f"Bearer {finance_token}"}
        month = datetime.now().strftime("%Y-%m")
        
        response = requests.get(f"{BASE_URL}/api/payroll/bank-export?month={month}", headers=headers)
        assert response.status_code == 200, f"Bank export failed: {response.text}"
        
        # Check content type is CSV
        content_type = response.headers.get("content-type", "")
        assert "text/csv" in content_type or "application/octet-stream" in content_type, f"Expected CSV, got {content_type}"
        
        # Check CSV has content
        content = response.text
        assert len(content) > 0, "CSV content is empty"
        
        # Verify CSV headers are present
        first_line = content.split('\n')[0] if '\n' in content else content
        assert "Employee" in first_line or "Bank" in first_line or "Account" in first_line or "IFSC" in first_line, \
            f"CSV headers look incorrect: {first_line[:100]}"
        
        print(f"✓ Bank export CSV successful - content length: {len(content)} bytes")


class TestEmployeeExit:
    """Test Employee Exit Management"""

    def test_exit_employee(self, hr_token, admin_token):
        """Test HR can exit an active employee"""
        hr_headers = {"Authorization": f"Bearer {hr_token}"}
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        
        # Get an active employee
        response = requests.get(f"{BASE_URL}/api/employees", headers=admin_headers)
        assert response.status_code == 200
        employees = response.json()
        
        active_employees = [e for e in employees if e.get("is_active", True) and "TEST_" in str(e.get("email", ""))]
        
        # If no test employee, create one
        if not active_employees:
            # Create a test employee for exit
            emp_data = {
                "entity_id": employees[0]["entity_id"] if employees else "entity_sgi",
                "first_name": "TEST_Exit",
                "last_name": "Employee",
                "email": f"test.exit.{datetime.now().strftime('%Y%m%d%H%M%S')}@test.com",
                "phone": "9999999999",
                "category": "Non-teaching Staff",
                "department": "Admin",
                "designation": "Test Role",
                "date_of_joining": "2020-01-01",
                "appointment_type": "Contract",
                "basic_salary": 30000
            }
            create_resp = requests.post(f"{BASE_URL}/api/employees", headers=admin_headers, json=emp_data)
            if create_resp.status_code in [200, 201]:
                employee_id = create_resp.json()["employee_id"]
            else:
                pytest.skip("Could not create test employee for exit test")
        else:
            employee_id = active_employees[0]["employee_id"]
        
        # Exit the employee
        exit_date = datetime.now().strftime("%Y-%m-%d")
        response = requests.post(
            f"{BASE_URL}/api/employees/{employee_id}/exit?exit_date={exit_date}&reason=Resignation&remarks=Test exit",
            headers=hr_headers
        )
        assert response.status_code == 200, f"Exit employee failed: {response.text}"
        data = response.json()
        assert data.get("is_active") == False
        print(f"✓ Exit employee successful - {employee_id} is now inactive")
        return employee_id

    def test_download_relieving_letter(self, hr_token, admin_token):
        """Test downloading relieving letter for exited employee"""
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        hr_headers = {"Authorization": f"Bearer {hr_token}"}
        
        # Get inactive employees
        response = requests.get(f"{BASE_URL}/api/employees", headers=admin_headers)
        employees = response.json()
        
        inactive = [e for e in employees if e.get("is_active") == False]
        if not inactive:
            pytest.skip("No inactive employees to test relieving letter")
        
        employee_id = inactive[0]["employee_id"]
        
        response = requests.get(f"{BASE_URL}/api/employees/{employee_id}/relieving-letter", headers=hr_headers)
        assert response.status_code == 200, f"Relieving letter download failed: {response.text}"
        
        content_type = response.headers.get("content-type", "")
        assert "pdf" in content_type.lower() or "application/octet-stream" in content_type, f"Expected PDF, got {content_type}"
        assert len(response.content) > 1000, "PDF content seems too small"
        
        print(f"✓ Relieving letter download successful - {len(response.content)} bytes")

    def test_download_experience_letter(self, hr_token, admin_token):
        """Test downloading experience letter for exited employee"""
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        hr_headers = {"Authorization": f"Bearer {hr_token}"}
        
        # Get inactive employees
        response = requests.get(f"{BASE_URL}/api/employees", headers=admin_headers)
        employees = response.json()
        
        inactive = [e for e in employees if e.get("is_active") == False]
        if not inactive:
            pytest.skip("No inactive employees to test experience letter")
        
        employee_id = inactive[0]["employee_id"]
        
        response = requests.get(f"{BASE_URL}/api/employees/{employee_id}/experience-letter", headers=hr_headers)
        assert response.status_code == 200, f"Experience letter download failed: {response.text}"
        
        content_type = response.headers.get("content-type", "")
        assert "pdf" in content_type.lower() or "application/octet-stream" in content_type, f"Expected PDF, got {content_type}"
        assert len(response.content) > 1000, "PDF content seems too small"
        
        print(f"✓ Experience letter download successful - {len(response.content)} bytes")


class TestCustomReports:
    """Test Custom Reports download"""

    def test_employee_details_report(self, admin_token):
        """Test downloading employee details CSV report"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        
        response = requests.get(
            f"{BASE_URL}/api/reports/custom/download?report_type=employee_details",
            headers=headers
        )
        assert response.status_code == 200, f"Employee details report failed: {response.text}"
        
        content_type = response.headers.get("content-type", "")
        assert "text/csv" in content_type or "application/octet-stream" in content_type
        
        content = response.text
        assert "Employee" in content or "Name" in content or "email" in content.lower()
        print(f"✓ Employee details report download successful - {len(content)} bytes")

    def test_bank_details_report(self, admin_token):
        """Test downloading bank details CSV report"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        
        response = requests.get(
            f"{BASE_URL}/api/reports/custom/download?report_type=bank_details",
            headers=headers
        )
        assert response.status_code == 200, f"Bank details report failed: {response.text}"
        
        content = response.text
        # Check for bank-related columns
        first_line = content.split('\n')[0] if content else ""
        assert "Bank" in first_line or "Account" in first_line or "IFSC" in first_line or len(content) > 0
        print(f"✓ Bank details report download successful - {len(content)} bytes")

    def test_monthly_salary_report(self, admin_token):
        """Test downloading monthly salary CSV report"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        month = datetime.now().strftime("%Y-%m")
        
        response = requests.get(
            f"{BASE_URL}/api/reports/custom/download?report_type=monthly_salary&month={month}",
            headers=headers
        )
        assert response.status_code == 200, f"Monthly salary report failed: {response.text}"
        
        content = response.text
        print(f"✓ Monthly salary report download successful - {len(content)} bytes")


class TestPhotoUpload:
    """Test Employee Photo Upload API"""

    def test_photo_upload_endpoint_exists(self, admin_token):
        """Test that photo upload endpoint exists"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        
        # Get an employee ID
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        employees = response.json()
        if not employees:
            pytest.skip("No employees to test photo upload")
        
        employee_id = employees[0]["employee_id"]
        
        # Try to upload without file - should return 422 (validation error) not 404
        response = requests.post(
            f"{BASE_URL}/api/employees/{employee_id}/photo",
            headers=headers
        )
        # 422 means endpoint exists but validation failed (no file)
        # 200 or 400 would also indicate endpoint exists
        assert response.status_code != 404, "Photo upload endpoint not found"
        print(f"✓ Photo upload endpoint exists - status: {response.status_code}")


class TestDashboardEvents:
    """Test Dashboard events section"""

    def test_events_appear_in_today_endpoint(self, admin_token):
        """Test that events endpoint returns data for dashboard"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        
        response = requests.get(f"{BASE_URL}/api/events/today", headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert "events" in data
        print(f"✓ Dashboard events endpoint working - {len(data['events'])} events returned")


# Run pytest with these tests
if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
