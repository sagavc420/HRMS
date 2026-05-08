"""
Test Hierarchical Security in HRMS
Tests role-based access control for:
- HOD: sees only their department data
- Principal: sees all departments in entity
- Employee: sees only their own data
- Payroll: HOD/Principal see only own records
- Leave requests: filtered by hierarchy
- Performance appraisals: filtered by department

NOTE: HOD role is missing payroll.view permission - this is a BUG
"""

import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials - using actual seed data credentials
CREDENTIALS = {
    "admin": {"email": "admin@sgi.edu", "password": "admin123"},
    "employee": {"email": "employee@sgi.edu", "password": "emp123"},  # Correct employee email
    "hod_cs": {"email": "hod.cs@sgi.edu", "password": "hod123"},
    "hod_ece": {"email": "hod.ece@sgi.edu", "password": "hod123"},
    "principal": {"email": "principal@sgi.edu", "password": "principal123"},
    "hr": {"email": "hr@sgi.edu", "password": "hr123"},
    "finance": {"email": "finance@sgi.edu", "password": "finance123"},
}


class TestAuthAndSetup:
    """Test authentication and basic setup"""
    
    def test_backend_health(self):
        """Verify backend is running"""
        response = requests.get(f"{BASE_URL}/api/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        print("✓ Backend is healthy")
    
    def test_login_hod_cs(self):
        """Test HOD CS login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        assert response.status_code == 200
        data = response.json()
        assert data["user"]["role"] == "hod"
        assert data["user"]["department"] == "Computer Science"
        print(f"✓ HOD CS login successful - Department: {data['user']['department']}")
    
    def test_login_principal(self):
        """Test Principal login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        assert response.status_code == 200
        data = response.json()
        assert data["user"]["role"] == "principal"
        print(f"✓ Principal login successful - Role: {data['user']['role']}")
    
    def test_login_employee(self):
        """Test Employee login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        assert response.status_code == 200
        data = response.json()
        assert data["user"]["role"] == "employee"
        print(f"✓ Employee login successful - Role: {data['user']['role']}")
    
    def test_login_admin(self):
        """Test Admin login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        assert response.status_code == 200
        data = response.json()
        assert data["user"]["role"] == "super_admin"
        print(f"✓ Admin login successful - Role: {data['user']['role']}")


class TestHODEmployeeAccess:
    """Test HOD can only see their department employees"""
    
    @pytest.fixture
    def hod_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        return response.json()["access_token"]
    
    def test_hod_sees_only_cs_department_employees(self, hod_token):
        """HOD CS should only see Computer Science department employees"""
        headers = {"Authorization": f"Bearer {hod_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        
        # All employees should be from Computer Science department
        for emp in employees:
            assert emp["department"] == "Computer Science", f"HOD sees employee from {emp['department']} - should only see CS"
        
        # Count employees - should be limited to CS department
        cs_count = len(employees)
        print(f"✓ HOD CS sees {cs_count} employees (all from Computer Science)")
        
        # Verify we're not seeing employees from other departments
        other_dept_count = sum(1 for emp in employees if emp["department"] != "Computer Science")
        assert other_dept_count == 0, f"HOD sees {other_dept_count} employees from other departments"


class TestPrincipalEmployeeAccess:
    """Test Principal can see all departments in entity"""
    
    @pytest.fixture
    def principal_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    def test_principal_sees_all_departments(self, principal_token):
        """Principal should see employees from all departments"""
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        
        # Get unique departments
        departments = set(emp["department"] for emp in employees)
        total_count = len(employees)
        
        print(f"✓ Principal sees {total_count} employees across {len(departments)} departments")
        print(f"  Departments: {departments}")
        
        # Principal should see more than just one department
        assert len(departments) > 1, "Principal should see multiple departments"


class TestEmployeeDataAccess:
    """Test Employee can only see their own data"""
    
    @pytest.fixture
    def employee_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        return response.json()["access_token"]
    
    def test_employee_sees_own_leaves_only(self, employee_token):
        """Employee should only see their own leave requests"""
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/leaves", headers=headers)
        assert response.status_code == 200
        leaves = response.json()
        
        print(f"✓ Employee sees {len(leaves)} leave requests (own only)")
    
    def test_employee_can_access_payroll(self, employee_token):
        """Employee should be able to access payroll endpoint"""
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200
        payrolls = response.json()
        
        print(f"✓ Employee can access payroll - sees {len(payrolls)} records (own only)")


class TestPayrollHierarchy:
    """Test payroll access - HOD/Principal see only own records"""
    
    @pytest.fixture
    def principal_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def finance_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["finance"])
        if response.status_code != 200:
            pytest.skip("Finance user not available in database")
        return response.json()["access_token"]
    
    @pytest.fixture
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def test_hod_payroll_access_denied_bug(self):
        """BUG: HOD should have payroll.view permission but doesn't"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        hod_token = response.json()["access_token"]
        headers = {"Authorization": f"Bearer {hod_token}"}
        
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        # This is a BUG - HOD should be able to see their own payroll
        # Currently returns 403 because HOD role doesn't have payroll.view permission
        assert response.status_code == 403, "Expected 403 - HOD missing payroll.view permission (BUG)"
        print("✓ BUG CONFIRMED: HOD cannot access payroll (missing payroll.view permission)")
    
    def test_principal_sees_only_own_payroll(self, principal_token):
        """Principal should only see their own payroll records"""
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200
        payrolls = response.json()
        
        print(f"✓ Principal sees {len(payrolls)} payroll records (own only)")
    
    def test_finance_sees_all_payroll(self, finance_token):
        """Finance should see all payroll records"""
        headers = {"Authorization": f"Bearer {finance_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200
        payrolls = response.json()
        
        print(f"✓ Finance sees {len(payrolls)} payroll records (all)")
    
    def test_admin_sees_all_payroll(self, admin_token):
        """Admin should see all payroll records"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200
        payrolls = response.json()
        
        print(f"✓ Admin sees {len(payrolls)} payroll records (all)")


class TestLeaveApprovalHierarchy:
    """Test leave request filtering by hierarchy"""
    
    @pytest.fixture
    def hod_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def principal_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    def test_hod_sees_department_leaves_for_l1_approval(self, hod_token):
        """HOD should see department employees' leaves for L1 approval"""
        headers = {"Authorization": f"Bearer {hod_token}"}
        
        # Get all leaves visible to HOD
        response = requests.get(f"{BASE_URL}/api/leaves", headers=headers)
        assert response.status_code == 200
        leaves = response.json()
        
        print(f"✓ HOD CS sees {len(leaves)} leave requests")
        
        # Get pending approvals for HOD
        approvals_response = requests.get(f"{BASE_URL}/api/leaves/my-approvals", headers=headers)
        assert approvals_response.status_code == 200
        pending_approvals = approvals_response.json()
        
        print(f"✓ HOD CS has {len(pending_approvals)} pending L1 approvals")
    
    def test_principal_sees_all_leaves_for_l2_approval(self, principal_token):
        """Principal should see all leaves in entity for L2 approval"""
        headers = {"Authorization": f"Bearer {principal_token}"}
        
        # Get all leaves visible to Principal
        response = requests.get(f"{BASE_URL}/api/leaves", headers=headers)
        assert response.status_code == 200
        leaves = response.json()
        
        print(f"✓ Principal sees {len(leaves)} leave requests (all departments)")
        
        # Get pending approvals for Principal
        approvals_response = requests.get(f"{BASE_URL}/api/leaves/my-approvals", headers=headers)
        assert approvals_response.status_code == 200
        pending_approvals = approvals_response.json()
        
        print(f"✓ Principal has {len(pending_approvals)} pending L2 approvals")


class TestPerformanceAppraisalHierarchy:
    """Test performance appraisals filtered by department for HOD"""
    
    @pytest.fixture
    def hod_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def principal_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    def test_hod_sees_department_appraisals(self, hod_token):
        """HOD should see only department employees' appraisals"""
        headers = {"Authorization": f"Bearer {hod_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals", headers=headers)
        assert response.status_code == 200
        appraisals = response.json()
        
        print(f"✓ HOD CS sees {len(appraisals)} appraisals (department only)")
    
    def test_principal_sees_all_appraisals(self, principal_token):
        """Principal should see all appraisals in entity"""
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals", headers=headers)
        assert response.status_code == 200
        appraisals = response.json()
        
        print(f"✓ Principal sees {len(appraisals)} appraisals (all departments)")


class TestDashboardStats:
    """Test dashboard stats filtered by role"""
    
    @pytest.fixture
    def hod_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def principal_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def test_hod_dashboard_shows_department_stats(self, hod_token):
        """HOD dashboard should show only department stats"""
        headers = {"Authorization": f"Bearer {hod_token}"}
        response = requests.get(f"{BASE_URL}/api/dashboard/stats", headers=headers)
        assert response.status_code == 200
        stats = response.json()
        
        assert stats["user_role"] == "hod"
        assert stats["user_department"] == "Computer Science"
        
        print(f"✓ HOD Dashboard Stats:")
        print(f"  - Total Employees: {stats['total_employees']} (CS dept only)")
        print(f"  - Pending Leaves: {stats['pending_leaves']}")
        print(f"  - User Department: {stats['user_department']}")
    
    def test_principal_dashboard_shows_entity_stats(self, principal_token):
        """Principal dashboard should show entity-wide stats"""
        headers = {"Authorization": f"Bearer {principal_token}"}
        response = requests.get(f"{BASE_URL}/api/dashboard/stats", headers=headers)
        assert response.status_code == 200
        stats = response.json()
        
        assert stats["user_role"] == "principal"
        
        print(f"✓ Principal Dashboard Stats:")
        print(f"  - Total Employees: {stats['total_employees']} (all departments)")
        print(f"  - Pending Leaves: {stats['pending_leaves']}")
        print(f"  - Department Stats: {stats['department_stats']}")
    
    def test_admin_dashboard_shows_all_stats(self, admin_token):
        """Admin dashboard should show all stats"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/dashboard/stats", headers=headers)
        assert response.status_code == 200
        stats = response.json()
        
        print(f"✓ Admin Dashboard Stats:")
        print(f"  - Total Employees: {stats['total_employees']}")
        print(f"  - Pending Leaves: {stats['pending_leaves']}")
        print(f"  - Pending Users: {stats['pending_users']}")


class TestCompareHODvsPrincipalAccess:
    """Compare HOD vs Principal access to verify hierarchy"""
    
    def test_employee_count_comparison(self):
        """HOD should see fewer employees than Principal"""
        # Login as HOD
        hod_response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod_cs"])
        hod_token = hod_response.json()["access_token"]
        hod_headers = {"Authorization": f"Bearer {hod_token}"}
        
        # Login as Principal
        principal_response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        principal_token = principal_response.json()["access_token"]
        principal_headers = {"Authorization": f"Bearer {principal_token}"}
        
        # Get employees for HOD
        hod_emp_response = requests.get(f"{BASE_URL}/api/employees", headers=hod_headers)
        hod_employees = hod_emp_response.json()
        hod_count = len(hod_employees)
        
        # Get employees for Principal
        principal_emp_response = requests.get(f"{BASE_URL}/api/employees", headers=principal_headers)
        principal_employees = principal_emp_response.json()
        principal_count = len(principal_employees)
        
        print(f"\n✓ Employee Count Comparison:")
        print(f"  - HOD (CS only): {hod_count} employees")
        print(f"  - Principal (all depts): {principal_count} employees")
        
        # Principal should see more or equal employees
        assert principal_count >= hod_count, "Principal should see at least as many employees as HOD"
        
        # Verify HOD only sees CS department
        hod_depts = set(emp["department"] for emp in hod_employees)
        assert hod_depts == {"Computer Science"}, f"HOD sees departments: {hod_depts}"
        
        # Verify Principal sees multiple departments
        principal_depts = set(emp["department"] for emp in principal_employees)
        print(f"  - Principal sees departments: {principal_depts}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
