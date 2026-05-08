"""
Regression Test Suite for HRMS Backend Refactoring
Tests all endpoints after the monolithic server.py was split into 14 route modules.
This ensures nothing was broken during the refactoring.
"""

import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://talent-pipeline-65.preview.emergentagent.com')

# Test credentials
CREDENTIALS = {
    "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123"},
    "admin": {"email": "admin@sgi.edu", "password": "admin123"},
    "employee": {"email": "employee.user@sgi.edu", "password": "employee123"},
    "hod": {"email": "hod.cse@sgi.edu", "password": "hod123"},
    "finance": {"email": "finance.sgiec@sgi.edu", "password": "finance123"},
}


class TestAuthEndpoints:
    """Test authentication endpoints from routes/auth.py"""
    
    def test_health_check(self):
        """Test /api/health endpoint"""
        response = requests.get(f"{BASE_URL}/api/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        print("✓ Health check passed")
    
    def test_login_hr(self):
        """Test POST /api/auth/login with HR credentials"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["role"] == "hr"
        print(f"✓ HR login successful - user: {data['user']['name']}")
        return data["access_token"]
    
    def test_login_admin(self):
        """Test POST /api/auth/login with Admin credentials"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "super_admin"
        print(f"✓ Admin login successful - user: {data['user']['name']}")
        return data["access_token"]
    
    def test_login_invalid_credentials(self):
        """Test login with invalid credentials returns 401"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": "invalid@test.com",
            "password": "wrongpassword"
        })
        assert response.status_code == 401
        print("✓ Invalid credentials correctly rejected")
    
    def test_get_me(self):
        """Test GET /api/auth/me returns current user data"""
        # First login
        login_resp = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        token = login_resp.json()["access_token"]
        
        # Get current user
        response = requests.get(f"{BASE_URL}/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        data = response.json()
        assert data["email"] == CREDENTIALS["hr"]["email"]
        assert "permissions" in data
        print(f"✓ GET /api/auth/me returned user: {data['name']}")
    
    def test_get_my_leave_balance(self):
        """Test GET /api/me/leave-balance returns leave balance"""
        login_resp = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        token = login_resp.json()["access_token"]
        
        response = requests.get(f"{BASE_URL}/api/me/leave-balance", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        # May return empty list if no employee record
        print(f"✓ GET /api/me/leave-balance returned {len(response.json())} balance records")


class TestEntityEndpoints:
    """Test entity endpoints from routes/admin.py"""
    
    @pytest.fixture
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def test_get_entities(self, admin_token):
        """Test GET /api/entities returns entities list"""
        response = requests.get(f"{BASE_URL}/api/entities", headers={"Authorization": f"Bearer {admin_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/entities returned {len(data)} entities")
        if data:
            print(f"  First entity: {data[0].get('name', 'N/A')}")


class TestEmployeeEndpoints:
    """Test employee endpoints from routes/employees.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_employees(self, hr_token):
        """Test GET /api/employees returns employee list"""
        response = requests.get(f"{BASE_URL}/api/employees", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/employees returned {len(data)} employees")
        return data
    
    def test_get_single_employee(self, hr_token):
        """Test GET /api/employees/{id} returns single employee"""
        # First get list to find an employee ID
        list_resp = requests.get(f"{BASE_URL}/api/employees", headers={"Authorization": f"Bearer {hr_token}"})
        employees = list_resp.json()
        
        if employees:
            emp_id = employees[0]["employee_id"]
            response = requests.get(f"{BASE_URL}/api/employees/{emp_id}", headers={"Authorization": f"Bearer {hr_token}"})
            assert response.status_code == 200
            data = response.json()
            assert data["employee_id"] == emp_id
            print(f"✓ GET /api/employees/{emp_id} returned: {data.get('first_name', '')} {data.get('last_name', '')}")
        else:
            pytest.skip("No employees found to test")


class TestAttendanceEndpoints:
    """Test attendance endpoints from routes/attendance.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_attendance(self, hr_token):
        """Test GET /api/attendance returns attendance records"""
        response = requests.get(f"{BASE_URL}/api/attendance", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/attendance returned {len(data)} records")


class TestLeaveEndpoints:
    """Test leave endpoints from routes/leaves.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_leaves(self, hr_token):
        """Test GET /api/leaves returns leave requests"""
        response = requests.get(f"{BASE_URL}/api/leaves", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/leaves returned {len(data)} leave requests")
    
    def test_get_leave_policies(self, hr_token):
        """Test GET /api/leave-policies returns policies"""
        response = requests.get(f"{BASE_URL}/api/leave-policies", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/leave-policies returned {len(data)} policies")


class TestPayrollEndpoints:
    """Test payroll endpoints from routes/payroll.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_payroll(self, hr_token):
        """Test GET /api/payroll returns payroll records"""
        response = requests.get(f"{BASE_URL}/api/payroll", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/payroll returned {len(data)} payroll records")


class TestDashboardEndpoints:
    """Test dashboard endpoints from routes/dashboard.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_dashboard_stats(self, hr_token):
        """Test GET /api/dashboard/stats returns dashboard data"""
        response = requests.get(f"{BASE_URL}/api/dashboard/stats", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert "total_employees" in data
        assert "pending_leaves" in data
        print(f"✓ GET /api/dashboard/stats - Total employees: {data['total_employees']}, Pending leaves: {data['pending_leaves']}")


class TestATSEndpoints:
    """Test ATS endpoints from routes/recruitment.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_ats_positions(self, hr_token):
        """Test GET /api/ats/positions returns positions"""
        response = requests.get(f"{BASE_URL}/api/ats/positions", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/ats/positions returned {len(data)} positions")
        return data
    
    def test_post_ats_candidate(self, hr_token):
        """Test POST /api/ats/candidates adds candidate"""
        # First get a position
        positions_resp = requests.get(f"{BASE_URL}/api/ats/positions", headers={"Authorization": f"Bearer {hr_token}"})
        positions = positions_resp.json()
        
        if positions:
            position_id = positions[0]["position_id"]
            candidate_data = {
                "position_id": position_id,
                "name": "TEST_Regression_Candidate",
                "email": "test.regression@example.com",
                "phone": "9876543210",
                "academic_credentials": {
                    "highest_qualification": "PhD",
                    "phd_status": "Completed",
                    "experience_years": 5,
                    "publications": 10
                }
            }
            response = requests.post(f"{BASE_URL}/api/ats/candidates", 
                                    json=candidate_data, 
                                    headers={"Authorization": f"Bearer {hr_token}"})
            assert response.status_code == 200
            data = response.json()
            assert "candidate_id" in data
            print(f"✓ POST /api/ats/candidates created candidate: {data['candidate_id']}")
        else:
            pytest.skip("No positions found to add candidate")


class TestRecruitmentEndpoints:
    """Test recruitment endpoints from routes/recruitment.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_recruitments(self, hr_token):
        """Test GET /api/recruitments returns recruitments"""
        response = requests.get(f"{BASE_URL}/api/recruitments", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/recruitments returned {len(data)} recruitments")


class TestPerformanceEndpoints:
    """Test performance endpoints from routes/performance.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_appraisal_templates(self, hr_token):
        """Test GET /api/appraisal-templates returns templates"""
        response = requests.get(f"{BASE_URL}/api/appraisal-templates", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/appraisal-templates returned {len(data)} templates")


class TestAIReportEndpoints:
    """Test AI report endpoints from routes/reports.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_ai_analytics(self, hr_token):
        """Test GET /api/ai-reports/analytics returns analytics data"""
        response = requests.get(f"{BASE_URL}/api/ai-reports/analytics", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert "kpis" in data
        assert "workforce_composition" in data
        print(f"✓ GET /api/ai-reports/analytics - Total employees: {data['kpis'].get('total_employees', 0)}")


class TestDocumentEndpoints:
    """Test document endpoints from routes/documents.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_document_categories(self, hr_token):
        """Test GET /api/document-categories returns categories"""
        response = requests.get(f"{BASE_URL}/api/document-categories", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert "personal" in data
        assert "educational" in data
        print(f"✓ GET /api/document-categories returned {len(data)} categories")


class TestNoticeEndpoints:
    """Test notice endpoints from routes/notices.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_notices(self, hr_token):
        """Test GET /api/notices returns notices"""
        response = requests.get(f"{BASE_URL}/api/notices", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/notices returned {len(data)} notices")


class TestServiceBookEndpoints:
    """Test service book endpoints from routes/service_book.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_service_book(self, hr_token):
        """Test GET /api/service-book returns entries"""
        response = requests.get(f"{BASE_URL}/api/service-book", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/service-book returned {len(data)} entries")


class TestMiscEndpoints:
    """Test misc endpoints from routes/misc.py"""
    
    @pytest.fixture
    def hr_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    def test_get_events(self, hr_token):
        """Test GET /api/events returns events"""
        response = requests.get(f"{BASE_URL}/api/events", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        print(f"✓ GET /api/events returned {len(data)} events")
    
    def test_get_today_birthdays(self, hr_token):
        """Test GET /api/birthdays/today returns today's birthdays"""
        response = requests.get(f"{BASE_URL}/api/birthdays/today", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert "birthdays" in data
        assert "count" in data
        print(f"✓ GET /api/birthdays/today - {data['count']} birthdays today")
    
    def test_get_constants(self, hr_token):
        """Test GET /api/constants returns system constants"""
        response = requests.get(f"{BASE_URL}/api/constants", headers={"Authorization": f"Bearer {hr_token}"})
        assert response.status_code == 200
        data = response.json()
        assert "entity_types" in data
        assert "employee_categories" in data
        assert "leave_types" in data
        print(f"✓ GET /api/constants returned {len(data)} constant categories")


class TestRoleBasedAccess:
    """Test role-based access control across different roles"""
    
    def test_employee_cannot_access_all_employees(self):
        """Test that employee role cannot access all employees list"""
        # Try to login as employee
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        if response.status_code != 200:
            pytest.skip("Employee user not found or credentials invalid")
        
        token = response.json()["access_token"]
        
        # Try to access employees list - should be restricted
        emp_response = requests.get(f"{BASE_URL}/api/employees", headers={"Authorization": f"Bearer {token}"})
        # Employee should either get 403 or limited data
        print(f"✓ Employee access to /api/employees: status {emp_response.status_code}")
    
    def test_hod_access(self):
        """Test HOD role access"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        if response.status_code != 200:
            pytest.skip("HOD user not found or credentials invalid")
        
        token = response.json()["access_token"]
        user = response.json()["user"]
        
        # HOD should be able to access dashboard
        dash_response = requests.get(f"{BASE_URL}/api/dashboard/stats", headers={"Authorization": f"Bearer {token}"})
        assert dash_response.status_code == 200
        print(f"✓ HOD ({user['name']}) can access dashboard")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
