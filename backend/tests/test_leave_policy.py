"""
Test Leave Policy Management Feature
- Policy Templates CRUD (Create, Read, Update, Delete)
- Assign policy to employee
- Modify individual employee leave balance
- Change logs visibility
- Role-based access (HR, Admin, Super Admin)
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_CREDENTIALS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
SUPER_ADMIN_CREDENTIALS = {"email": "admin@sgi.edu", "password": "admin123"}
EMPLOYEE_CREDENTIALS = {"email": "employee@sgi.edu", "password": "emp123"}

# Test data
TEST_POLICY_NAME = f"TEST_Policy_{uuid.uuid4().hex[:6]}"
TEST_POLICY_ID = None
TEST_EMPLOYEE_ID = "EMP8DF8A588"  # Existing employee from context


class TestLeavePolicyAuth:
    """Test authentication and role-based access"""
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        """Get HR authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip(f"HR login failed: {response.status_code} - {response.text}")
    
    @pytest.fixture(scope="class")
    def super_admin_token(self):
        """Get Super Admin authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDENTIALS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip(f"Super Admin login failed: {response.status_code} - {response.text}")
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        """Get Employee authentication token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDENTIALS)
        if response.status_code == 200:
            return response.json().get("access_token")
        pytest.skip(f"Employee login failed: {response.status_code} - {response.text}")
    
    def test_hr_login_success(self):
        """Test HR can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        assert response.status_code == 200, f"HR login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hr"
        print(f"HR login successful: {data['user']['email']}")
    
    def test_super_admin_login_success(self):
        """Test Super Admin can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDENTIALS)
        assert response.status_code == 200, f"Super Admin login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "super_admin"
        print(f"Super Admin login successful: {data['user']['email']}")


class TestLeavePolicyTemplates:
    """Test Leave Policy Templates CRUD operations"""
    
    @pytest.fixture(scope="class")
    def hr_session(self):
        """Get authenticated HR session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("HR authentication failed")
    
    @pytest.fixture(scope="class")
    def super_admin_session(self):
        """Get authenticated Super Admin session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("Super Admin authentication failed")
    
    def test_get_existing_policies(self, hr_session):
        """Test GET /api/leave-policies returns existing policies"""
        response = hr_session.get(f"{BASE_URL}/api/leave-policies")
        assert response.status_code == 200, f"Failed to get policies: {response.text}"
        policies = response.json()
        assert isinstance(policies, list)
        print(f"Found {len(policies)} existing policies")
        # Check for existing policies mentioned in context
        policy_names = [p.get("name") for p in policies]
        print(f"Policy names: {policy_names}")
    
    def test_create_leave_policy(self, hr_session):
        """Test POST /api/leave-policies creates a new policy"""
        global TEST_POLICY_ID
        
        # Get entity_id from HR user
        me_response = hr_session.get(f"{BASE_URL}/api/auth/me")
        entity_id = me_response.json().get("entity_id", "")
        
        params = {
            "name": TEST_POLICY_NAME,
            "appointment_type": "Temporary",
            "entity_id": entity_id,
            "casual_leave": 8,
            "earned_leave": 10,
            "medical_leave": 5,
            "maternity_leave": 90,
            "paternity_leave": 7,
            "study_leave": 5,
            "academic_leave": 6,
            "on_duty": 8,
            "vacation_leave": 10
        }
        
        response = hr_session.post(f"{BASE_URL}/api/leave-policies", params=params)
        assert response.status_code == 200, f"Failed to create policy: {response.text}"
        
        data = response.json()
        assert "policy_id" in data
        assert data["name"] == TEST_POLICY_NAME
        assert data["appointment_type"] == "Temporary"
        assert data["leave_quotas"]["Casual Leave"] == 8
        
        TEST_POLICY_ID = data["policy_id"]
        print(f"Created policy: {TEST_POLICY_ID} - {TEST_POLICY_NAME}")
    
    def test_get_policy_after_create(self, hr_session):
        """Verify created policy appears in list"""
        response = hr_session.get(f"{BASE_URL}/api/leave-policies")
        assert response.status_code == 200
        
        policies = response.json()
        policy_ids = [p.get("policy_id") for p in policies]
        assert TEST_POLICY_ID in policy_ids, f"Created policy {TEST_POLICY_ID} not found in list"
        print(f"Verified policy {TEST_POLICY_ID} exists in list")
    
    def test_update_leave_policy(self, hr_session):
        """Test PUT /api/leave-policies/{id} updates policy"""
        if not TEST_POLICY_ID:
            pytest.skip("No test policy created")
        
        params = {
            "name": f"{TEST_POLICY_NAME}_Updated",
            "casual_leave": 10,
            "earned_leave": 12
        }
        
        response = hr_session.put(f"{BASE_URL}/api/leave-policies/{TEST_POLICY_ID}", params=params)
        assert response.status_code == 200, f"Failed to update policy: {response.text}"
        print(f"Updated policy {TEST_POLICY_ID}")
    
    def test_verify_policy_update(self, hr_session):
        """Verify policy was updated correctly"""
        if not TEST_POLICY_ID:
            pytest.skip("No test policy created")
        
        response = hr_session.get(f"{BASE_URL}/api/leave-policies")
        assert response.status_code == 200
        
        policies = response.json()
        updated_policy = next((p for p in policies if p.get("policy_id") == TEST_POLICY_ID), None)
        assert updated_policy is not None
        assert updated_policy["name"] == f"{TEST_POLICY_NAME}_Updated"
        assert updated_policy["leave_quotas"]["Casual Leave"] == 10
        print(f"Verified policy update: {updated_policy['name']}")


class TestEmployeeLeaveManagement:
    """Test Employee Leave Balance Management"""
    
    @pytest.fixture(scope="class")
    def hr_session(self):
        """Get authenticated HR session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("HR authentication failed")
    
    def test_get_employees_list(self, hr_session):
        """Test GET /api/employees returns employee list"""
        response = hr_session.get(f"{BASE_URL}/api/employees")
        assert response.status_code == 200, f"Failed to get employees: {response.text}"
        
        employees = response.json()
        assert isinstance(employees, list)
        assert len(employees) > 0, "No employees found"
        print(f"Found {len(employees)} employees")
        
        # Check for test employee
        emp_ids = [e.get("employee_id") for e in employees]
        print(f"Employee IDs: {emp_ids[:5]}...")
    
    def test_get_employee_leave_balance(self, hr_session):
        """Test GET /api/leaves/balance/{employee_id} returns leave balances"""
        response = hr_session.get(f"{BASE_URL}/api/leaves/balance/{TEST_EMPLOYEE_ID}")
        assert response.status_code == 200, f"Failed to get leave balance: {response.text}"
        
        balances = response.json()
        assert isinstance(balances, list)
        print(f"Employee {TEST_EMPLOYEE_ID} has {len(balances)} leave types")
        for b in balances[:3]:
            print(f"  - {b.get('leave_type')}: {b.get('balance')}/{b.get('total')}")
    
    def test_apply_policy_to_employee(self, hr_session):
        """Test POST /api/employees/{id}/apply-leave-policy"""
        # Get existing policies
        policies_response = hr_session.get(f"{BASE_URL}/api/leave-policies")
        policies = policies_response.json()
        
        if not policies:
            pytest.skip("No policies available to apply")
        
        policy_id = policies[0]["policy_id"]
        policy_name = policies[0]["name"]
        
        params = {"policy_id": policy_id}
        response = hr_session.post(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/apply-leave-policy",
            params=params
        )
        assert response.status_code == 200, f"Failed to apply policy: {response.text}"
        
        data = response.json()
        assert "message" in data
        assert "log" in data
        print(f"Applied policy '{policy_name}' to employee {TEST_EMPLOYEE_ID}")
    
    def test_modify_employee_leave_balance(self, hr_session):
        """Test PUT /api/employees/{id}/leave-balance"""
        params = {
            "leave_type": "Casual Leave",
            "new_total": 15,
            "reason": "TEST: Special allocation for testing"
        }
        
        response = hr_session.put(
            f"{BASE_URL}/api/employees/{TEST_EMPLOYEE_ID}/leave-balance",
            params=params
        )
        assert response.status_code == 200, f"Failed to modify leave balance: {response.text}"
        
        data = response.json()
        assert "message" in data
        assert "log" in data
        print(f"Modified leave balance: {data['message']}")
    
    def test_verify_leave_balance_after_modification(self, hr_session):
        """Verify leave balance was updated"""
        response = hr_session.get(f"{BASE_URL}/api/leaves/balance/{TEST_EMPLOYEE_ID}")
        assert response.status_code == 200
        
        balances = response.json()
        casual_leave = next((b for b in balances if b.get("leave_type") == "Casual Leave"), None)
        assert casual_leave is not None
        assert casual_leave["total"] == 15, f"Expected total 15, got {casual_leave['total']}"
        print(f"Verified Casual Leave total: {casual_leave['total']}")


class TestChangeLogs:
    """Test Leave Policy Change Logs"""
    
    @pytest.fixture(scope="class")
    def hr_session(self):
        """Get authenticated HR session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("HR authentication failed")
    
    @pytest.fixture(scope="class")
    def super_admin_session(self):
        """Get authenticated Super Admin session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("Super Admin authentication failed")
    
    def test_hr_can_view_logs(self, hr_session):
        """Test HR can view change logs"""
        response = hr_session.get(f"{BASE_URL}/api/leave-policy-logs")
        assert response.status_code == 200, f"Failed to get logs: {response.text}"
        
        logs = response.json()
        assert isinstance(logs, list)
        print(f"HR can see {len(logs)} log entries")
        
        if logs:
            log = logs[0]
            print(f"Latest log: {log.get('action')} - {log.get('details')}")
    
    def test_super_admin_can_view_all_logs(self, super_admin_session):
        """Test Super Admin can view all logs across entities"""
        response = super_admin_session.get(f"{BASE_URL}/api/leave-policy-logs")
        assert response.status_code == 200, f"Failed to get logs: {response.text}"
        
        logs = response.json()
        assert isinstance(logs, list)
        print(f"Super Admin can see {len(logs)} log entries across all entities")
    
    def test_logs_contain_required_fields(self, hr_session):
        """Verify log entries have required fields"""
        response = hr_session.get(f"{BASE_URL}/api/leave-policy-logs")
        logs = response.json()
        
        if not logs:
            pytest.skip("No logs to verify")
        
        log = logs[0]
        required_fields = ["log_id", "action", "employee_id", "employee_name", "changed_by_name", "created_at"]
        for field in required_fields:
            assert field in log, f"Missing field: {field}"
        print(f"Log entry has all required fields: {list(log.keys())}")


class TestRoleBasedAccess:
    """Test role-based access control for leave policy features"""
    
    @pytest.fixture(scope="class")
    def employee_session(self):
        """Get authenticated Employee session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("Employee authentication failed")
    
    def test_employee_cannot_access_policies(self, employee_session):
        """Test employee cannot access leave policies endpoint"""
        response = employee_session.get(f"{BASE_URL}/api/leave-policies")
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("Employee correctly denied access to leave policies")
    
    def test_employee_cannot_view_logs(self, employee_session):
        """Test employee cannot view change logs"""
        response = employee_session.get(f"{BASE_URL}/api/leave-policy-logs")
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("Employee correctly denied access to change logs")
    
    def test_employee_can_view_own_leave_balance(self, employee_session):
        """Test employee can view their own leave balance via /api/me/leave-balance"""
        response = employee_session.get(f"{BASE_URL}/api/me/leave-balance")
        assert response.status_code == 200, f"Failed to get own leave balance: {response.text}"
        
        balances = response.json()
        assert isinstance(balances, list)
        print(f"Employee can view own leave balance: {len(balances)} types")


class TestCleanup:
    """Cleanup test data"""
    
    @pytest.fixture(scope="class")
    def hr_session(self):
        """Get authenticated HR session"""
        session = requests.Session()
        response = session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDENTIALS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            session.headers.update({"Authorization": f"Bearer {token}"})
            return session
        pytest.skip("HR authentication failed")
    
    def test_delete_test_policy(self, hr_session):
        """Delete test policy created during tests"""
        if not TEST_POLICY_ID:
            pytest.skip("No test policy to delete")
        
        response = hr_session.delete(f"{BASE_URL}/api/leave-policies/{TEST_POLICY_ID}")
        assert response.status_code == 200, f"Failed to delete policy: {response.text}"
        print(f"Deleted test policy: {TEST_POLICY_ID}")
    
    def test_verify_policy_deleted(self, hr_session):
        """Verify test policy is no longer in active list"""
        if not TEST_POLICY_ID:
            pytest.skip("No test policy to verify")
        
        response = hr_session.get(f"{BASE_URL}/api/leave-policies")
        policies = response.json()
        policy_ids = [p.get("policy_id") for p in policies]
        assert TEST_POLICY_ID not in policy_ids, "Test policy still in active list"
        print(f"Verified policy {TEST_POLICY_ID} is deleted (soft delete)")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
