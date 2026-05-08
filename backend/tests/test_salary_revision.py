"""
Salary Revision Workflow Tests
Tests for:
- POST /api/salary-revisions - Finance creates a revision proposal
- GET /api/salary-revisions - List revisions with filters
- GET /api/salary-revisions/{revision_id} - Get single revision detail
- POST /api/salary-revisions/{revision_id}/action - Principal approves/rejects
- Access control: Employee gets 403, Finance can propose but NOT approve, Principal can approve
- Approval updates employee salary, rejection does NOT update
"""

import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials from review request
CREDENTIALS = {
    "admin": {"email": "admin@sgi.edu", "password": "admin123"},
    "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123"},
    "finance": {"email": "finance.sgi@sgi.edu", "password": "finance123"},
    "principal": {"email": "principal@sgi.edu", "password": "principal123"},
    "employee": {"email": "employee@sgi.edu", "password": "emp123"},
}

ENTITY_ID = "entity_2f2fd8bf"  # SGIEC entity


class TestSalaryRevisionAuth:
    """Test authentication and get tokens for different roles"""
    
    @pytest.fixture(scope="class")
    def tokens(self):
        """Get tokens for all roles"""
        tokens = {}
        for role, creds in CREDENTIALS.items():
            response = requests.post(
                f"{BASE_URL}/api/auth/login",
                json=creds,
                headers={"Content-Type": "application/json"}
            )
            if response.status_code == 200:
                data = response.json()
                tokens[role] = data.get("access_token")
                print(f"✓ {role} login successful")
            else:
                print(f"✗ {role} login failed: {response.status_code} - {response.text}")
                tokens[role] = None
        return tokens
    
    def test_all_roles_can_login(self, tokens):
        """Verify all test users can login"""
        for role, token in tokens.items():
            assert token is not None, f"{role} should be able to login"
        print("✓ All roles authenticated successfully")


class TestSalaryRevisionAccessControl:
    """Test access control for salary revision endpoints"""
    
    @pytest.fixture(scope="class")
    def tokens(self):
        """Get tokens for all roles"""
        tokens = {}
        for role, creds in CREDENTIALS.items():
            response = requests.post(
                f"{BASE_URL}/api/auth/login",
                json=creds,
                headers={"Content-Type": "application/json"}
            )
            if response.status_code == 200:
                tokens[role] = response.json().get("access_token")
            else:
                tokens[role] = None
        return tokens
    
    def test_employee_cannot_list_revisions(self, tokens):
        """Employee role should get 403 on GET /api/salary-revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['employee']}"}
        )
        assert response.status_code == 403, f"Employee should get 403, got {response.status_code}"
        print("✓ Employee correctly denied access to list revisions (403)")
    
    def test_employee_cannot_create_revision(self, tokens):
        """Employee role should get 403 on POST /api/salary-revisions"""
        response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json={
                "employee_id": "EMP123",
                "entity_id": ENTITY_ID,
                "effective_date": "2026-02-01",
                "reason": "Test",
                "proposed_changes": {"basic_salary": 50000}
            },
            headers={"Authorization": f"Bearer {tokens['employee']}"}
        )
        assert response.status_code == 403, f"Employee should get 403, got {response.status_code}"
        print("✓ Employee correctly denied access to create revision (403)")
    
    def test_finance_can_list_revisions(self, tokens):
        """Finance role should be able to list revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert response.status_code == 200, f"Finance should get 200, got {response.status_code}"
        data = response.json()
        assert isinstance(data, list), "Response should be a list"
        print(f"✓ Finance can list revisions (found {len(data)} revisions)")
    
    def test_hr_can_list_revisions(self, tokens):
        """HR role should be able to list revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['hr']}"}
        )
        assert response.status_code == 200, f"HR should get 200, got {response.status_code}"
        print("✓ HR can list revisions")
    
    def test_principal_can_list_revisions(self, tokens):
        """Principal role should be able to list revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['principal']}"}
        )
        assert response.status_code == 200, f"Principal should get 200, got {response.status_code}"
        print("✓ Principal can list revisions")
    
    def test_admin_can_list_revisions(self, tokens):
        """Admin role should be able to list revisions"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert response.status_code == 200, f"Admin should get 200, got {response.status_code}"
        print("✓ Admin can list revisions")


class TestSalaryRevisionWorkflow:
    """Test the full salary revision workflow: Create -> Approve/Reject -> Verify"""
    
    @pytest.fixture(scope="class")
    def tokens(self):
        """Get tokens for all roles"""
        tokens = {}
        for role, creds in CREDENTIALS.items():
            response = requests.post(
                f"{BASE_URL}/api/auth/login",
                json=creds,
                headers={"Content-Type": "application/json"}
            )
            if response.status_code == 200:
                tokens[role] = response.json().get("access_token")
            else:
                tokens[role] = None
        return tokens
    
    @pytest.fixture(scope="class")
    def test_employee(self, tokens):
        """Get an active employee for testing"""
        response = requests.get(
            f"{BASE_URL}/api/employees?is_active=true&entity_id={ENTITY_ID}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        if response.status_code == 200:
            employees = response.json()
            if employees:
                emp = employees[0]
                print(f"✓ Using test employee: {emp['first_name']} {emp['last_name']} ({emp['employee_id']})")
                return emp
        pytest.skip("No active employees found for testing")
    
    def test_finance_can_create_revision(self, tokens, test_employee):
        """Finance can create a salary revision proposal"""
        unique_suffix = uuid.uuid4().hex[:6]
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": ENTITY_ID,
            "effective_date": "2026-03-01",
            "reason": f"TEST_Annual increment {unique_suffix}",
            "proposed_changes": {
                "basic_salary": (test_employee.get("basic_salary", 50000) or 50000) + 5000
            }
        }
        
        response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json=payload,
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        
        assert response.status_code == 200, f"Finance should create revision, got {response.status_code}: {response.text}"
        data = response.json()
        
        # Validate response structure
        assert "revision_id" in data, "Response should contain revision_id"
        assert data["employee_id"] == test_employee["employee_id"]
        assert data["status"] == "pending"
        assert "current_salary" in data, "Response should contain current_salary snapshot"
        assert "proposed_changes" in data
        
        print(f"✓ Finance created revision: {data['revision_id']}")
        return data
    
    def test_hr_can_create_revision(self, tokens, test_employee):
        """HR can also create a salary revision proposal"""
        unique_suffix = uuid.uuid4().hex[:6]
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": ENTITY_ID,
            "effective_date": "2026-04-01",
            "reason": f"TEST_HR proposed increment {unique_suffix}",
            "proposed_changes": {
                "hra": (test_employee.get("hra", 10000) or 10000) + 2000
            }
        }
        
        response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json=payload,
            headers={"Authorization": f"Bearer {tokens['hr']}"}
        )
        
        assert response.status_code == 200, f"HR should create revision, got {response.status_code}: {response.text}"
        data = response.json()
        assert data["status"] == "pending"
        print(f"✓ HR created revision: {data['revision_id']}")
    
    def test_finance_cannot_approve_revision(self, tokens, test_employee):
        """Finance can propose but CANNOT approve (403 on action endpoint)"""
        # First create a revision
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": ENTITY_ID,
            "effective_date": "2026-05-01",
            "reason": "TEST_Finance approval test",
            "proposed_changes": {"da": 5000}
        }
        
        create_response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json=payload,
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert create_response.status_code == 200
        revision_id = create_response.json()["revision_id"]
        
        # Try to approve as finance - should fail
        action_response = requests.post(
            f"{BASE_URL}/api/salary-revisions/{revision_id}/action",
            json={"action": "approve"},
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        
        assert action_response.status_code == 403, f"Finance should get 403 on approve, got {action_response.status_code}"
        print("✓ Finance correctly denied approval action (403)")
    
    def test_principal_can_approve_revision(self, tokens, test_employee):
        """Principal can approve a revision and employee salary is updated"""
        # Get current employee salary
        emp_response = requests.get(
            f"{BASE_URL}/api/employees/{test_employee['employee_id']}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert emp_response.status_code == 200
        current_emp = emp_response.json()
        original_basic = current_emp.get("basic_salary", 0) or 0
        
        # Create a revision with finance
        new_basic = original_basic + 10000
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": ENTITY_ID,
            "effective_date": "2026-06-01",
            "reason": "TEST_Principal approval test",
            "proposed_changes": {"basic_salary": new_basic}
        }
        
        create_response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json=payload,
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert create_response.status_code == 200
        revision_id = create_response.json()["revision_id"]
        print(f"  Created revision {revision_id} with basic_salary: {original_basic} -> {new_basic}")
        
        # Principal approves
        action_response = requests.post(
            f"{BASE_URL}/api/salary-revisions/{revision_id}/action",
            json={"action": "approve", "comment": "Approved for annual increment"},
            headers={"Authorization": f"Bearer {tokens['principal']}"}
        )
        
        assert action_response.status_code == 200, f"Principal should approve, got {action_response.status_code}: {action_response.text}"
        action_data = action_response.json()
        assert action_data["status"] == "approved"
        print(f"  Principal approved revision")
        
        # Verify employee salary was updated
        updated_emp_response = requests.get(
            f"{BASE_URL}/api/employees/{test_employee['employee_id']}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert updated_emp_response.status_code == 200
        updated_emp = updated_emp_response.json()
        
        assert updated_emp.get("basic_salary") == new_basic, \
            f"Employee basic_salary should be {new_basic}, got {updated_emp.get('basic_salary')}"
        print(f"✓ Principal approved revision and employee salary updated: {original_basic} -> {new_basic}")
    
    def test_rejection_does_not_update_employee(self, tokens, test_employee):
        """Rejecting a revision does NOT update the employee record"""
        # Get current employee salary
        emp_response = requests.get(
            f"{BASE_URL}/api/employees/{test_employee['employee_id']}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert emp_response.status_code == 200
        current_emp = emp_response.json()
        original_hra = current_emp.get("hra", 0) or 0
        
        # Create a revision
        new_hra = original_hra + 50000  # Large increase that should NOT be applied
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": ENTITY_ID,
            "effective_date": "2026-07-01",
            "reason": "TEST_Rejection test",
            "proposed_changes": {"hra": new_hra}
        }
        
        create_response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json=payload,
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert create_response.status_code == 200
        revision_id = create_response.json()["revision_id"]
        print(f"  Created revision {revision_id} with hra: {original_hra} -> {new_hra}")
        
        # Principal rejects
        action_response = requests.post(
            f"{BASE_URL}/api/salary-revisions/{revision_id}/action",
            json={"action": "reject", "comment": "Budget constraints"},
            headers={"Authorization": f"Bearer {tokens['principal']}"}
        )
        
        assert action_response.status_code == 200
        action_data = action_response.json()
        assert action_data["status"] == "rejected"
        print(f"  Principal rejected revision")
        
        # Verify employee salary was NOT updated
        updated_emp_response = requests.get(
            f"{BASE_URL}/api/employees/{test_employee['employee_id']}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert updated_emp_response.status_code == 200
        updated_emp = updated_emp_response.json()
        
        # Compare with None handling (0 and None are both "no value")
        updated_hra = updated_emp.get("hra") or 0
        assert updated_hra == original_hra, \
            f"Employee hra should remain {original_hra}, got {updated_hra}"
        print(f"✓ Rejection did NOT update employee salary (hra remains {original_hra})")


class TestSalaryRevisionFilters:
    """Test filtering and listing salary revisions"""
    
    @pytest.fixture(scope="class")
    def tokens(self):
        """Get tokens for all roles"""
        tokens = {}
        for role, creds in CREDENTIALS.items():
            response = requests.post(
                f"{BASE_URL}/api/auth/login",
                json=creds,
                headers={"Content-Type": "application/json"}
            )
            if response.status_code == 200:
                tokens[role] = response.json().get("access_token")
            else:
                tokens[role] = None
        return tokens
    
    def test_list_revisions_with_status_filter(self, tokens):
        """Test filtering revisions by status"""
        # Test pending filter
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?status=pending",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert response.status_code == 200
        data = response.json()
        for rev in data:
            assert rev["status"] == "pending", f"Expected pending, got {rev['status']}"
        print(f"✓ Status filter works: found {len(data)} pending revisions")
        
        # Test approved filter
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?status=approved",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert response.status_code == 200
        data = response.json()
        for rev in data:
            assert rev["status"] == "approved", f"Expected approved, got {rev['status']}"
        print(f"✓ Status filter works: found {len(data)} approved revisions")
    
    def test_list_revisions_with_entity_filter(self, tokens):
        """Test filtering revisions by entity_id"""
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?entity_id={ENTITY_ID}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert response.status_code == 200
        data = response.json()
        for rev in data:
            assert rev["entity_id"] == ENTITY_ID, f"Expected entity {ENTITY_ID}, got {rev['entity_id']}"
        print(f"✓ Entity filter works: found {len(data)} revisions for {ENTITY_ID}")
    
    def test_get_single_revision_detail(self, tokens):
        """Test getting a single revision by ID"""
        # First get list to find a revision ID
        list_response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert list_response.status_code == 200
        revisions = list_response.json()
        
        if not revisions:
            pytest.skip("No revisions found to test detail endpoint")
        
        revision_id = revisions[0]["revision_id"]
        
        # Get single revision
        detail_response = requests.get(
            f"{BASE_URL}/api/salary-revisions/{revision_id}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        assert detail_response.status_code == 200
        data = detail_response.json()
        
        # Validate structure
        assert data["revision_id"] == revision_id
        assert "employee_id" in data
        assert "employee_name" in data
        assert "current_salary" in data
        assert "proposed_changes" in data
        assert "status" in data
        assert "effective_date" in data
        assert "reason" in data
        assert "proposed_by" in data
        
        print(f"✓ Single revision detail works: {revision_id}")
    
    def test_employee_cannot_view_revision_detail(self, tokens):
        """Employee should get 403 when trying to view revision detail"""
        # First get a revision ID as admin
        list_response = requests.get(
            f"{BASE_URL}/api/salary-revisions",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        if list_response.status_code != 200 or not list_response.json():
            pytest.skip("No revisions found")
        
        revision_id = list_response.json()[0]["revision_id"]
        
        # Try to access as employee
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions/{revision_id}",
            headers={"Authorization": f"Bearer {tokens['employee']}"}
        )
        assert response.status_code == 403, f"Employee should get 403, got {response.status_code}"
        print("✓ Employee correctly denied access to revision detail (403)")


class TestSalaryRevisionValidation:
    """Test validation and edge cases"""
    
    @pytest.fixture(scope="class")
    def tokens(self):
        """Get tokens for all roles"""
        tokens = {}
        for role, creds in CREDENTIALS.items():
            response = requests.post(
                f"{BASE_URL}/api/auth/login",
                json=creds,
                headers={"Content-Type": "application/json"}
            )
            if response.status_code == 200:
                tokens[role] = response.json().get("access_token")
            else:
                tokens[role] = None
        return tokens
    
    def test_invalid_salary_field_rejected(self, tokens):
        """Creating revision with invalid salary field should fail"""
        # First get a valid employee
        emp_response = requests.get(
            f"{BASE_URL}/api/employees?is_active=true&entity_id={ENTITY_ID}",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        if emp_response.status_code != 200 or not emp_response.json():
            pytest.skip("No employees found")
        
        employee_id = emp_response.json()[0]["employee_id"]
        
        response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json={
                "employee_id": employee_id,
                "entity_id": ENTITY_ID,
                "effective_date": "2026-02-01",
                "reason": "Test invalid field",
                "proposed_changes": {"invalid_field": 50000}
            },
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert response.status_code == 400, f"Invalid field should return 400, got {response.status_code}"
        print("✓ Invalid salary field correctly rejected (400)")
    
    def test_nonexistent_employee_rejected(self, tokens):
        """Creating revision for non-existent employee should fail"""
        response = requests.post(
            f"{BASE_URL}/api/salary-revisions",
            json={
                "employee_id": "NONEXISTENT_EMP_12345",
                "entity_id": ENTITY_ID,
                "effective_date": "2026-02-01",
                "reason": "Test nonexistent employee",
                "proposed_changes": {"basic_salary": 50000}
            },
            headers={"Authorization": f"Bearer {tokens['finance']}"}
        )
        assert response.status_code == 404, f"Nonexistent employee should return 404, got {response.status_code}"
        print("✓ Nonexistent employee correctly rejected (404)")
    
    def test_cannot_action_already_processed_revision(self, tokens):
        """Cannot approve/reject an already processed revision"""
        # Get an approved or rejected revision
        response = requests.get(
            f"{BASE_URL}/api/salary-revisions?status=approved",
            headers={"Authorization": f"Bearer {tokens['admin']}"}
        )
        if response.status_code != 200 or not response.json():
            # Try rejected
            response = requests.get(
                f"{BASE_URL}/api/salary-revisions?status=rejected",
                headers={"Authorization": f"Bearer {tokens['admin']}"}
            )
        
        if response.status_code != 200 or not response.json():
            pytest.skip("No processed revisions found")
        
        revision_id = response.json()[0]["revision_id"]
        
        # Try to approve again
        action_response = requests.post(
            f"{BASE_URL}/api/salary-revisions/{revision_id}/action",
            json={"action": "approve"},
            headers={"Authorization": f"Bearer {tokens['principal']}"}
        )
        
        assert action_response.status_code == 400, f"Already processed revision should return 400, got {action_response.status_code}"
        print("✓ Cannot action already processed revision (400)")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
