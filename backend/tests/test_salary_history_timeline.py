"""
Test Salary History Timeline API - Employee Detail Page Integration
Tests the GET /api/salary-revisions?employee_id={id} endpoint for timeline display
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://talent-pipeline-65.preview.emergentagent.com')


class TestSalaryHistoryTimeline:
    """Tests for Salary History Timeline on Employee Detail page"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        """Login as HR to get auth token"""
        login_response = requests.post(
            f"{BASE_URL}/api/auth/login",
            json={"email": "hr.sgiec@sgi.edu", "password": "hr123"}
        )
        assert login_response.status_code == 200, "HR login failed"
        self.hr_token = login_response.json()["access_token"]
        self.hr_headers = {
            "Authorization": f"Bearer {self.hr_token}",
            "Content-Type": "application/json"
        }
        
        # Login as Finance
        finance_response = requests.post(
            f"{BASE_URL}/api/auth/login",
            json={"email": "finance.sgi@sgi.edu", "password": "finance123"}
        )
        assert finance_response.status_code == 200, "Finance login failed"
        self.finance_token = finance_response.json()["access_token"]
        self.finance_headers = {
            "Authorization": f"Bearer {self.finance_token}",
            "Content-Type": "application/json"
        }
        
        # Login as Employee (should NOT have access)
        emp_response = requests.post(
            f"{BASE_URL}/api/auth/login",
            json={"email": "employee@sgi.edu", "password": "emp123"}
        )
        assert emp_response.status_code == 200, "Employee login failed"
        self.emp_token = emp_response.json()["access_token"]
        self.emp_headers = {
            "Authorization": f"Bearer {self.emp_token}",
            "Content-Type": "application/json"
        }
    
    # ========== Employee with Revisions (EMP58C00FD2) ==========
    
    def test_hr_can_view_salary_revisions_for_employee(self):
        """HR role can view salary revisions for a specific employee"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 2, "Expected at least 2 revisions for EMP58C00FD2"
        
        # Verify revision structure
        for rev in data:
            assert "revision_id" in rev
            assert "employee_id" in rev
            assert rev["employee_id"] == "EMP58C00FD2"
            assert "current_salary" in rev
            assert "proposed_changes" in rev
            assert "effective_date" in rev
            assert "status" in rev
            assert "proposed_by_email" in rev
            assert "approval_log" in rev
    
    def test_finance_can_view_salary_revisions_for_employee(self):
        """Finance role can view salary revisions for a specific employee"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.finance_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 2
    
    def test_employee_cannot_view_salary_revisions(self):
        """Employee role should NOT have access to salary revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.emp_headers
        )
        assert response.status_code == 403, "Employee should get 403 Access Denied"
    
    def test_revision_contains_approved_status(self):
        """Verify approved revision has correct status and approval_log"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        approved_revisions = [r for r in data if r["status"] == "approved"]
        assert len(approved_revisions) >= 1, "Expected at least 1 approved revision"
        
        approved = approved_revisions[0]
        assert approved["status"] == "approved"
        assert len(approved["approval_log"]) > 0, "Approved revision should have approval_log"
        
        log_entry = approved["approval_log"][0]
        assert "email" in log_entry
        assert "action" in log_entry
        assert log_entry["action"] == "approve"
    
    def test_revision_contains_pending_status(self):
        """Verify pending revision has correct status"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        pending_revisions = [r for r in data if r["status"] == "pending"]
        assert len(pending_revisions) >= 1, "Expected at least 1 pending revision"
        
        pending = pending_revisions[0]
        assert pending["status"] == "pending"
        assert len(pending["approval_log"]) == 0, "Pending revision should have empty approval_log"
    
    def test_revision_current_salary_snapshot(self):
        """Verify current_salary contains salary component snapshot"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        assert len(data) > 0
        
        rev = data[0]
        current_salary = rev["current_salary"]
        
        # Check for expected salary fields
        expected_fields = ["basic_salary", "gross_salary", "agp", "da", "hra"]
        for field in expected_fields:
            assert field in current_salary, f"Missing field: {field}"
    
    def test_revision_proposed_changes(self):
        """Verify proposed_changes contains the changes to be applied"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        assert len(data) > 0
        
        rev = data[0]
        proposed_changes = rev["proposed_changes"]
        
        assert isinstance(proposed_changes, dict)
        assert len(proposed_changes) > 0, "proposed_changes should not be empty"
    
    # ========== Employee without Revisions ==========
    
    def test_employee_with_no_revisions_returns_empty_list(self):
        """Employee with no salary revisions returns empty list"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP3A0C2D26",
            headers=self.hr_headers
        )
        assert response.status_code == 200
        
        data = response.json()
        assert isinstance(data, list)
        assert len(data) == 0, "Expected empty list for employee with no revisions"
    
    # ========== Unauthenticated Access ==========
    
    def test_unauthenticated_access_denied(self):
        """Unauthenticated request should be denied"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?employee_id=EMP58C00FD2"
        )
        assert response.status_code == 401


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
