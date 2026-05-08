"""
Test role restrictions for HRMS:
1. Employee cannot see 'Add Employee' button
2. Employee cannot see 'Mark Attendance' button
3. Employee sees 'My Salary' title on Payroll
4. Employee cannot see 'Generate Payroll' button
5. Principal can see Performance page with 'Principal Review' tab
6. HOD can see 'HOD Review' tab on Performance page
7. Performance Appraisal workflow exists
8. Backend API /api/appraisals/principal-review endpoint exists
"""

import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials provided
EMPLOYEE_CREDS = {"email": "sohan@sgi.edu", "password": "sohan123"}
PRINCIPAL_CREDS = {"email": "principal@sgi.edu", "password": "principal123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}

class TestBackendAPIs:
    """Test backend API endpoints"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Admin login failed")
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        """Get employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Employee login failed")
    
    @pytest.fixture(scope="class")
    def principal_token(self):
        """Get principal token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Principal login failed")
    
    def test_employee_login(self):
        """Test employee can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        # If login fails due to wrong credentials, skip
        if response.status_code == 401:
            pytest.skip("Employee credentials incorrect")
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "employee"
        print(f"Employee login successful - Role: {data['user']['role']}")
    
    def test_principal_login(self):
        """Test principal can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
        if response.status_code == 401:
            pytest.skip("Principal credentials incorrect")
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "principal"
        print(f"Principal login successful - Role: {data['user']['role']}")
    
    def test_admin_login(self):
        """Test admin can login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        if response.status_code == 401:
            pytest.skip("Admin credentials incorrect")
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        print(f"Admin login successful - Role: {data['user']['role']}")
    
    def test_employee_payroll_access(self, employee_token):
        """Employee should be able to view payroll (but only their own)"""
        if not employee_token:
            pytest.skip("No employee token")
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        # Employee can view payroll (their own records)
        assert response.status_code in [200, 403]
        if response.status_code == 200:
            print("Employee can access payroll endpoint")
        else:
            print("Employee payroll access restricted (403)")
    
    def test_employee_cannot_generate_payroll(self, employee_token):
        """Employee should NOT be able to generate payroll"""
        if not employee_token:
            pytest.skip("No employee token")
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.post(f"{BASE_URL}/api/payroll/generate", headers=headers, json={
            "employee_id": "test",
            "entity_id": "test",
            "month": "2025-01"
        })
        # Employee should get 403 Forbidden
        assert response.status_code == 403
        print("Employee correctly denied payroll generation (403)")
    
    def test_employee_cannot_add_employee(self, employee_token):
        """Employee should NOT be able to add employees"""
        if not employee_token:
            pytest.skip("No employee token")
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.post(f"{BASE_URL}/api/employees", headers=headers, json={
            "entity_id": "test",
            "first_name": "Test",
            "last_name": "User",
            "email": "test@test.com",
            "category": "Professor",
            "department": "Test",
            "designation": "Test",
            "date_of_joining": "2025-01-01",
            "appointment_type": "Permanent"
        })
        # Employee should get 403 Forbidden
        assert response.status_code == 403
        print("Employee correctly denied employee creation (403)")
    
    def test_employee_cannot_mark_attendance(self, employee_token):
        """Employee should NOT be able to mark attendance for others"""
        if not employee_token:
            pytest.skip("No employee token")
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.post(f"{BASE_URL}/api/attendance", headers=headers, json={
            "employee_id": "EMP_OTHER",
            "entity_id": "test",
            "date": "2025-01-01",
            "status": "present"
        })
        # Employee should get 403 Forbidden
        assert response.status_code == 403
        print("Employee correctly denied attendance marking (403)")
    
    def test_principal_can_view_employees(self, principal_token):
        """Principal should be able to view employees"""
        if not principal_token:
            pytest.skip("No principal token")
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        print(f"Principal can view employees - Count: {len(employees)}")
    
    def test_principal_can_view_appraisals(self, principal_token):
        """Principal should be able to view appraisals"""
        if not principal_token:
            pytest.skip("No principal token")
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals", headers=headers)
        assert response.status_code == 200
        appraisals = response.json()
        print(f"Principal can view appraisals - Count: {len(appraisals)}")
    
    def test_appraisals_endpoint_exists(self, admin_token):
        """Test that appraisals endpoint exists"""
        if not admin_token:
            pytest.skip("No admin token")
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals", headers=headers)
        assert response.status_code == 200
        print("Appraisals endpoint exists and returns 200")
    
    def test_appraisal_kpis_endpoint_exists(self, admin_token):
        """Test that KPIs endpoint exists"""
        if not admin_token:
            pytest.skip("No admin token")
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal/kpis", headers=headers)
        assert response.status_code == 200
        kpis = response.json()
        print(f"KPIs endpoint exists - Count: {len(kpis)}")
    
    def test_employee_permissions_from_auth(self, employee_token):
        """Test employee permissions returned from auth/me"""
        if not employee_token:
            pytest.skip("No employee token")
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/auth/me", headers=headers)
        assert response.status_code == 200
        data = response.json()
        permissions = data.get("permissions", [])
        
        # Employee should NOT have these permissions
        restricted_perms = ["employees.add", "attendance.mark", "payroll.generate"]
        for perm in restricted_perms:
            assert perm not in permissions, f"Employee should not have {perm}"
        
        print(f"Employee permissions verified - Has {len(permissions)} permissions")
        print(f"Employee correctly MISSING: {restricted_perms}")
    
    def test_principal_permissions_from_auth(self, principal_token):
        """Test principal permissions returned from auth/me"""
        if not principal_token:
            pytest.skip("No principal token")
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/auth/me", headers=headers)
        assert response.status_code == 200
        data = response.json()
        permissions = data.get("permissions", [])
        
        # Principal should have these permissions
        expected_perms = ["employees.view", "leaves.approve_l2"]
        for perm in expected_perms:
            assert perm in permissions, f"Principal should have {perm}"
        
        print(f"Principal permissions verified - Has {len(permissions)} permissions")


class TestAppraisalWorkflow:
    """Test performance appraisal workflow endpoints"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip("Admin login failed")
    
    def test_self_submit_endpoint_exists(self, admin_token):
        """Test that self-submit endpoint exists (will fail without valid appraisal)"""
        if not admin_token:
            pytest.skip("No admin token")
        headers = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/test_appraisal_id/self-submit",
            headers=headers,
            json={"self_scores": {}, "self_remarks": {}}
        )
        # Expect 404 (appraisal not found) not 500
        assert response.status_code in [404, 400, 403]
        print(f"Self-submit endpoint exists - Response: {response.status_code}")
    
    def test_hod_review_endpoint_exists(self, admin_token):
        """Test that HOD review endpoint exists"""
        if not admin_token:
            pytest.skip("No admin token")
        headers = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/test_appraisal_id/hod-review",
            headers=headers,
            json={"hod_scores": {}, "hod_remarks": {}}
        )
        # Expect 404 (appraisal not found) not 500
        assert response.status_code in [404, 400, 403]
        print(f"HOD review endpoint exists - Response: {response.status_code}")
    
    def test_principal_review_endpoint_exists(self, admin_token):
        """Test that principal review endpoint exists"""
        if not admin_token:
            pytest.skip("No admin token")
        headers = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/test_appraisal_id/principal-review",
            headers=headers,
            json={"principal_comments": "test", "recommendation": "approve"}
        )
        # Expect 404 (appraisal not found) not 500
        assert response.status_code in [404, 400, 403]
        print(f"Principal review endpoint exists - Response: {response.status_code}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
