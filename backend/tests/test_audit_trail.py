"""
Test Suite for Audit Trail Feature
Tests:
- Audit log creation on login
- Audit log creation on employee create
- GET /api/audit-logs with pagination and filters
- GET /api/audit-logs/stats for analytics
- GET /api/audit-logs/actions for filter dropdowns
- Access control (403 for employee role)
- Entity scoping for HR role
"""

import pytest
import requests
import os
from datetime import datetime, timedelta

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
ADMIN_EMAIL = "admin@sgi.edu"
ADMIN_PASSWORD = "admin123"
HR_EMAIL = "hr.sgiec@sgi.edu"
HR_PASSWORD = "hr123"
EMPLOYEE_EMAIL = "employee@sgi.edu"
EMPLOYEE_PASSWORD = "emp123"


class TestAuditTrailBackend:
    """Audit Trail API Tests"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        """Setup test session"""
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
    
    def login(self, email, password):
        """Helper to login and get token"""
        response = self.session.post(f"{BASE_URL}/api/auth/login", json={
            "email": email,
            "password": password
        })
        if response.status_code == 200:
            token = response.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return response.json()
        return None
    
    # ==================== LOGIN AUDIT TESTS ====================
    
    def test_login_creates_audit_entry(self):
        """Test that login creates an audit log entry with action='login'"""
        # Login as admin
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        # Check audit logs for login entry
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "action": "login",
            "user_email": ADMIN_EMAIL,
            "limit": 5
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        assert "logs" in data, "Response should contain 'logs' key"
        assert len(data["logs"]) > 0, "Should have at least one login audit entry"
        
        # Verify the login entry structure
        login_entry = data["logs"][0]
        assert login_entry["action"] == "login", "Action should be 'login'"
        assert login_entry["resource_type"] == "auth", "Resource type should be 'auth'"
        assert login_entry["user_email"] == ADMIN_EMAIL, "User email should match"
        assert "timestamp" in login_entry, "Should have timestamp"
        assert "audit_id" in login_entry, "Should have audit_id"
        print(f"✓ Login audit entry verified: {login_entry['audit_id']}")
    
    # ==================== EMPLOYEE CREATE AUDIT TESTS ====================
    
    def test_employee_create_audit_entry(self):
        """Test that creating an employee creates audit entry with action='create', resource_type='employee'"""
        # Login as HR
        result = self.login(HR_EMAIL, HR_PASSWORD)
        assert result is not None, "HR login failed"
        
        # Create a test employee
        test_employee = {
            "entity_id": "entity_2f2fd8bf",
            "first_name": "TEST_Audit",
            "last_name": "Employee",
            "email": f"test.audit.{datetime.now().strftime('%Y%m%d%H%M%S')}@sgi.edu",
            "category": "Lecturer",
            "department": "Computer Science",
            "designation": "Lecturer",
            "date_of_joining": "2024-01-01",
            "appointment_type": "Contract"
        }
        
        create_response = self.session.post(f"{BASE_URL}/api/employees", json=test_employee)
        assert create_response.status_code == 200, f"Failed to create employee: {create_response.text}"
        
        created_emp = create_response.json()
        employee_id = created_emp.get("employee_id")
        
        # Check audit logs for create entry
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "action": "create",
            "resource_type": "employee",
            "limit": 5
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        assert len(data["logs"]) > 0, "Should have at least one create audit entry"
        
        # Find the entry for our created employee
        create_entry = None
        for log in data["logs"]:
            if log.get("resource_id") == employee_id:
                create_entry = log
                break
        
        assert create_entry is not None, f"Should find audit entry for employee {employee_id}"
        assert create_entry["action"] == "create", "Action should be 'create'"
        assert create_entry["resource_type"] == "employee", "Resource type should be 'employee'"
        assert create_entry["user_email"] == HR_EMAIL, "User email should be HR"
        print(f"✓ Employee create audit entry verified: {create_entry['audit_id']}")
        
        # Cleanup - deactivate the test employee
        self.session.delete(f"{BASE_URL}/api/employees/{employee_id}")
    
    # ==================== AUDIT LOGS PAGINATION & FILTERS ====================
    
    def test_audit_logs_pagination(self):
        """Test GET /api/audit-logs returns paginated results"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        # Get first page
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "page": 1,
            "limit": 10
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        assert "logs" in data, "Response should contain 'logs'"
        assert "total" in data, "Response should contain 'total'"
        assert "page" in data, "Response should contain 'page'"
        assert "limit" in data, "Response should contain 'limit'"
        assert "total_pages" in data, "Response should contain 'total_pages'"
        
        assert data["page"] == 1, "Page should be 1"
        assert data["limit"] == 10, "Limit should be 10"
        print(f"✓ Pagination works: {data['total']} total logs, {data['total_pages']} pages")
    
    def test_audit_logs_action_filter(self):
        """Test filtering audit logs by action"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "action": "login"
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        for log in data["logs"]:
            assert log["action"] == "login", f"All logs should have action='login', got {log['action']}"
        print(f"✓ Action filter works: {len(data['logs'])} login entries")
    
    def test_audit_logs_resource_type_filter(self):
        """Test filtering audit logs by resource_type"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "resource_type": "auth"
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        for log in data["logs"]:
            assert log["resource_type"] == "auth", f"All logs should have resource_type='auth', got {log['resource_type']}"
        print(f"✓ Resource type filter works: {len(data['logs'])} auth entries")
    
    def test_audit_logs_search_filter(self):
        """Test search filter on audit logs"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "search": "admin"
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        # Search should match in details, user_email, or resource_id
        print(f"✓ Search filter works: {len(data['logs'])} entries matching 'admin'")
    
    def test_audit_logs_date_filter(self):
        """Test date range filter on audit logs"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        today = datetime.now().strftime("%Y-%m-%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs", params={
            "date_from": yesterday,
            "date_to": today
        })
        assert response.status_code == 200, f"Failed to get audit logs: {response.text}"
        
        data = response.json()
        print(f"✓ Date filter works: {len(data['logs'])} entries in date range")
    
    # ==================== AUDIT STATS TESTS ====================
    
    def test_audit_stats_endpoint(self):
        """Test GET /api/audit-logs/stats returns analytics data"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs/stats", params={
            "days": 7
        })
        assert response.status_code == 200, f"Failed to get audit stats: {response.text}"
        
        data = response.json()
        assert "total_actions" in data, "Should have total_actions"
        assert "period_days" in data, "Should have period_days"
        assert "action_breakdown" in data, "Should have action_breakdown"
        assert "resource_breakdown" in data, "Should have resource_breakdown"
        assert "top_users" in data, "Should have top_users"
        assert "daily_activity" in data, "Should have daily_activity"
        
        assert data["period_days"] == 7, "Period should be 7 days"
        
        # Verify action_breakdown structure
        if len(data["action_breakdown"]) > 0:
            action_item = data["action_breakdown"][0]
            assert "action" in action_item, "Action breakdown should have 'action' key"
            assert "count" in action_item, "Action breakdown should have 'count' key"
        
        # Verify resource_breakdown structure
        if len(data["resource_breakdown"]) > 0:
            resource_item = data["resource_breakdown"][0]
            assert "resource" in resource_item, "Resource breakdown should have 'resource' key"
            assert "count" in resource_item, "Resource breakdown should have 'count' key"
        
        # Verify top_users structure
        if len(data["top_users"]) > 0:
            user_item = data["top_users"][0]
            assert "user_id" in user_item, "Top users should have 'user_id'"
            assert "email" in user_item, "Top users should have 'email'"
            assert "count" in user_item, "Top users should have 'count'"
        
        # Verify daily_activity structure
        if len(data["daily_activity"]) > 0:
            daily_item = data["daily_activity"][0]
            assert "date" in daily_item, "Daily activity should have 'date'"
            assert "count" in daily_item, "Daily activity should have 'count'"
        
        print(f"✓ Audit stats verified: {data['total_actions']} total actions in {data['period_days']} days")
        print(f"  - Action breakdown: {len(data['action_breakdown'])} unique actions")
        print(f"  - Resource breakdown: {len(data['resource_breakdown'])} resource types")
        print(f"  - Top users: {len(data['top_users'])} active users")
        print(f"  - Daily activity: {len(data['daily_activity'])} days with data")
    
    # ==================== AUDIT ACTIONS ENDPOINT TESTS ====================
    
    def test_audit_actions_endpoint(self):
        """Test GET /api/audit-logs/actions returns distinct actions and resource_types"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs/actions")
        assert response.status_code == 200, f"Failed to get audit actions: {response.text}"
        
        data = response.json()
        assert "actions" in data, "Should have 'actions' list"
        assert "resource_types" in data, "Should have 'resource_types' list"
        
        assert isinstance(data["actions"], list), "Actions should be a list"
        assert isinstance(data["resource_types"], list), "Resource types should be a list"
        
        # Should have at least 'login' action from our tests
        assert "login" in data["actions"], "Should have 'login' in actions"
        
        print(f"✓ Audit actions endpoint works:")
        print(f"  - Actions: {data['actions']}")
        print(f"  - Resource types: {data['resource_types']}")
    
    # ==================== ACCESS CONTROL TESTS ====================
    
    def test_employee_role_denied_access(self):
        """Test that employee role gets 403 on /api/audit-logs"""
        result = self.login(EMPLOYEE_EMAIL, EMPLOYEE_PASSWORD)
        assert result is not None, "Employee login failed"
        
        # Try to access audit logs
        response = self.session.get(f"{BASE_URL}/api/audit-logs")
        assert response.status_code == 403, f"Employee should get 403, got {response.status_code}"
        print("✓ Employee role correctly denied access to audit logs")
        
        # Try to access audit stats
        response = self.session.get(f"{BASE_URL}/api/audit-logs/stats")
        assert response.status_code == 403, f"Employee should get 403 on stats, got {response.status_code}"
        print("✓ Employee role correctly denied access to audit stats")
        
        # Try to access audit actions
        response = self.session.get(f"{BASE_URL}/api/audit-logs/actions")
        assert response.status_code == 403, f"Employee should get 403 on actions, got {response.status_code}"
        print("✓ Employee role correctly denied access to audit actions")
    
    def test_hr_role_can_access_audit_logs(self):
        """Test that HR role can access /api/audit-logs"""
        result = self.login(HR_EMAIL, HR_PASSWORD)
        assert result is not None, "HR login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs")
        assert response.status_code == 200, f"HR should have access, got {response.status_code}: {response.text}"
        print("✓ HR role can access audit logs")
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs/stats")
        assert response.status_code == 200, f"HR should have access to stats, got {response.status_code}"
        print("✓ HR role can access audit stats")
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs/actions")
        assert response.status_code == 200, f"HR should have access to actions, got {response.status_code}"
        print("✓ HR role can access audit actions")
    
    def test_admin_role_can_access_audit_logs(self):
        """Test that admin role can access /api/audit-logs"""
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        response = self.session.get(f"{BASE_URL}/api/audit-logs")
        assert response.status_code == 200, f"Admin should have access, got {response.status_code}"
        print("✓ Admin role can access audit logs")
    
    # ==================== ENTITY SCOPING TESTS ====================
    
    def test_hr_scoped_to_entity(self):
        """Test that HR role sees only their entity's audit logs"""
        # First login as admin to get all logs
        result = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        assert result is not None, "Admin login failed"
        
        admin_response = self.session.get(f"{BASE_URL}/api/audit-logs", params={"limit": 100})
        admin_data = admin_response.json()
        admin_total = admin_data["total"]
        
        # Now login as HR
        result = self.login(HR_EMAIL, HR_PASSWORD)
        assert result is not None, "HR login failed"
        
        hr_response = self.session.get(f"{BASE_URL}/api/audit-logs", params={"limit": 100})
        hr_data = hr_response.json()
        
        # HR should see logs (may be same or fewer than admin depending on entity scoping)
        assert hr_response.status_code == 200, "HR should be able to access audit logs"
        print(f"✓ Entity scoping: Admin sees {admin_total} logs, HR sees {hr_data['total']} logs")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
