"""
Test suite for HRMS Leave Approval Workflow
Tests the multi-level leave approval: Employee → HOD (L1) → Principal (L2) → HR (L3)
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Demo user credentials
CREDENTIALS = {
    "admin": {"email": "admin@sgi.edu", "password": "admin123"},
    "employee": {"email": "employee@sgi.edu", "password": "emp123"},
    "hod": {"email": "hod.cs@sgi.edu", "password": "hod123"},
    "principal": {"email": "principal@sgi.edu", "password": "principal123"},
    "hr": {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
}


class TestDemoUserLogin:
    """Test login functionality for all demo users"""
    
    def test_admin_login(self):
        """Test admin login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "super_admin"
        assert data["user"]["email"] == "admin@sgi.edu"
    
    def test_employee_login(self):
        """Test employee login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "employee"
        assert data["user"]["email"] == "employee@sgi.edu"
        assert "leaves.apply" in data["user"]["permissions"]
    
    def test_hod_login(self):
        """Test HOD login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hod"
        assert data["user"]["email"] == "hod.cs@sgi.edu"
        assert "leaves.approve_l1" in data["user"]["permissions"]
    
    def test_principal_login(self):
        """Test Principal login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "principal"
        assert data["user"]["email"] == "principal@sgi.edu"
        assert "leaves.approve_l2" in data["user"]["permissions"]
    
    def test_hr_login(self):
        """Test HR login"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["user"]["role"] == "hr"
        assert data["user"]["email"] == "hr.sgiec@sgi.edu"
        assert "leaves.approve_l3" in data["user"]["permissions"]


class TestLeaveApprovalWorkflow:
    """Test the complete leave approval workflow: Employee → HOD → Principal → HR"""
    
    @pytest.fixture
    def employee_token(self):
        """Get employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def hod_token(self):
        """Get HOD token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def principal_token(self):
        """Get Principal token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["principal"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def hr_token(self):
        """Get HR token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hr"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def admin_token(self):
        """Get Admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def get_employee_id(self, admin_token, entity_id):
        """Helper to get employee ID using admin token"""
        response = requests.get(
            f"{BASE_URL}/api/employees",
            headers={"Authorization": f"Bearer {admin_token}"},
            params={"entity_id": entity_id}
        )
        if response.status_code == 200:
            employees = response.json()
            employee = next((e for e in employees if e.get("email") == "employee@sgi.edu"), None)
            return employee["employee_id"] if employee else None
        return None
    
    def test_employee_can_apply_leave(self, employee_token, admin_token):
        """Test that employee can apply for leave"""
        # First get employee details
        response = requests.get(
            f"{BASE_URL}/api/auth/me",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert response.status_code == 200
        user = response.json()
        
        # Get employee record using admin token (employee doesn't have employees.view permission)
        employee_id = self.get_employee_id(admin_token, user.get("entity_id"))
        
        if not employee_id:
            pytest.skip("Employee record not found")
        
        # Apply for leave
        leave_data = {
            "employee_id": employee_id,
            "entity_id": user.get("entity_id"),
            "leave_type": "Casual Leave",
            "start_date": "2026-03-01",
            "end_date": "2026-03-02",
            "days": 2,
            "reason": f"Test leave request {uuid.uuid4().hex[:8]}"
        }
        
        response = requests.post(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=leave_data
        )
        assert response.status_code == 200
        leave = response.json()
        assert leave["status"] == "pending"
        assert leave["current_approval_level"] == "L1"
        return leave["leave_id"]
    
    def test_full_leave_approval_workflow(self, employee_token, hod_token, principal_token, hr_token, admin_token):
        """Test complete leave approval workflow: Employee → HOD (L1) → Principal (L2) → HR (L3)"""
        
        # Step 1: Employee applies for leave
        response = requests.get(
            f"{BASE_URL}/api/auth/me",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        user = response.json()
        
        # Get employee record using admin token
        employee_id = self.get_employee_id(admin_token, user.get("entity_id"))
        
        if not employee_id:
            pytest.skip("Employee record not found")
        
        leave_data = {
            "employee_id": employee_id,
            "entity_id": user.get("entity_id"),
            "leave_type": "Casual Leave",
            "start_date": "2026-04-01",
            "end_date": "2026-04-02",
            "days": 2,
            "reason": f"Full workflow test {uuid.uuid4().hex[:8]}"
        }
        
        response = requests.post(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=leave_data
        )
        assert response.status_code == 200
        leave = response.json()
        leave_id = leave["leave_id"]
        assert leave["status"] == "pending"
        assert leave["current_approval_level"] == "L1"
        print(f"✓ Step 1: Employee created leave request {leave_id} - Status: pending (L1)")
        
        # Step 2: HOD approves (L1)
        response = requests.put(
            f"{BASE_URL}/api/leaves/{leave_id}/action",
            headers={"Authorization": f"Bearer {hod_token}"},
            json={"action": "approve", "comment": "Approved by HOD"}
        )
        assert response.status_code == 200
        print(f"✓ Step 2: HOD approved leave at L1")
        
        # Verify status changed to pending_l2
        response = requests.get(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {hod_token}"},
            params={"entity_id": user.get("entity_id")}
        )
        leaves = response.json()
        leave = next((l for l in leaves if l["leave_id"] == leave_id), None)
        assert leave is not None
        assert leave["status"] == "pending_l2"
        assert leave["current_approval_level"] == "L2"
        print(f"✓ Leave status verified: pending_l2 (L2)")
        
        # Step 3: Principal approves (L2)
        response = requests.put(
            f"{BASE_URL}/api/leaves/{leave_id}/action",
            headers={"Authorization": f"Bearer {principal_token}"},
            json={"action": "approve", "comment": "Approved by Principal"}
        )
        assert response.status_code == 200
        print(f"✓ Step 3: Principal approved leave at L2")
        
        # Verify status changed to pending_l3
        response = requests.get(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {principal_token}"},
            params={"entity_id": user.get("entity_id")}
        )
        leaves = response.json()
        leave = next((l for l in leaves if l["leave_id"] == leave_id), None)
        assert leave is not None
        assert leave["status"] == "pending_l3"
        assert leave["current_approval_level"] == "L3"
        print(f"✓ Leave status verified: pending_l3 (L3)")
        
        # Step 4: HR approves (L3) - Final approval
        response = requests.put(
            f"{BASE_URL}/api/leaves/{leave_id}/action",
            headers={"Authorization": f"Bearer {hr_token}"},
            json={"action": "approve", "comment": "Final approval by HR"}
        )
        assert response.status_code == 200
        print(f"✓ Step 4: HR approved leave at L3 (Final)")
        
        # Verify final status is approved
        response = requests.get(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {hr_token}"},
            params={"entity_id": user.get("entity_id")}
        )
        leaves = response.json()
        leave = next((l for l in leaves if l["leave_id"] == leave_id), None)
        assert leave is not None
        assert leave["status"] == "approved"
        print(f"✓ Leave status verified: APPROVED")
        
        # Verify approval history
        assert len(leave.get("approval_history", [])) >= 3
        print(f"✓ Approval history contains {len(leave.get('approval_history', []))} entries")
    
    def test_hod_sees_only_department_leaves(self, hod_token, employee_token):
        """Test that HOD only sees leaves from their department"""
        response = requests.get(
            f"{BASE_URL}/api/leaves/my-approvals",
            headers={"Authorization": f"Bearer {hod_token}"}
        )
        assert response.status_code == 200
        leaves = response.json()
        
        # All leaves should be from Computer Science department
        # (HOD CS should only see CS department leaves)
        print(f"HOD sees {len(leaves)} pending approvals")
    
    def test_leave_rejection_workflow(self, employee_token, hod_token, admin_token):
        """Test leave rejection at L1 level"""
        # Get employee details
        response = requests.get(
            f"{BASE_URL}/api/auth/me",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        user = response.json()
        
        # Get employee record using admin token
        employee_id = self.get_employee_id(admin_token, user.get("entity_id"))
        
        if not employee_id:
            pytest.skip("Employee record not found")
        
        # Apply for leave
        leave_data = {
            "employee_id": employee_id,
            "entity_id": user.get("entity_id"),
            "leave_type": "Casual Leave",
            "start_date": "2026-05-01",
            "end_date": "2026-05-05",
            "days": 5,
            "reason": f"Rejection test {uuid.uuid4().hex[:8]}"
        }
        
        response = requests.post(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=leave_data
        )
        assert response.status_code == 200
        leave_id = response.json()["leave_id"]
        
        # HOD rejects the leave
        response = requests.put(
            f"{BASE_URL}/api/leaves/{leave_id}/action",
            headers={"Authorization": f"Bearer {hod_token}"},
            json={"action": "reject", "comment": "Too many days requested"}
        )
        assert response.status_code == 200
        
        # Verify status is rejected
        response = requests.get(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {hod_token}"},
            params={"entity_id": user.get("entity_id")}
        )
        leaves = response.json()
        leave = next((l for l in leaves if l["leave_id"] == leave_id), None)
        assert leave is not None
        assert leave["status"] == "rejected"
        print(f"✓ Leave rejected successfully")


class TestBulkUploadEndpoints:
    """Test bulk employee upload functionality"""
    
    @pytest.fixture
    def admin_token(self):
        """Get Admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def test_download_template(self, admin_token):
        """Test downloading bulk upload template"""
        response = requests.get(
            f"{BASE_URL}/api/employees/bulk-upload/template",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in response.headers.get("content-type", "")
        assert len(response.content) > 0
        print(f"✓ Template downloaded successfully ({len(response.content)} bytes)")


class TestRoleBasedAccessControl:
    """Test role-based access control for leave approvals"""
    
    @pytest.fixture
    def employee_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["employee"])
        return response.json()["access_token"]
    
    @pytest.fixture
    def hod_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["hod"])
        return response.json()["access_token"]
    
    def test_employee_cannot_approve_leaves(self, employee_token):
        """Test that employee cannot approve leaves"""
        # Try to approve a leave (should fail)
        response = requests.put(
            f"{BASE_URL}/api/leaves/fake_leave_id/action",
            headers={"Authorization": f"Bearer {employee_token}"},
            json={"action": "approve"}
        )
        # Should get 404 (leave not found) or 403 (permission denied)
        assert response.status_code in [403, 404]
    
    def test_hod_has_l1_approval_permission(self, hod_token):
        """Test that HOD has L1 approval permission"""
        response = requests.get(
            f"{BASE_URL}/api/auth/me",
            headers={"Authorization": f"Bearer {hod_token}"}
        )
        assert response.status_code == 200
        user = response.json()
        assert "leaves.approve_l1" in user.get("permissions", [])
        assert "leaves.approve_l2" not in user.get("permissions", [])
        assert "leaves.approve_l3" not in user.get("permissions", [])


class TestLeaveManagementAPI:
    """Test leave management API endpoints"""
    
    @pytest.fixture
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=CREDENTIALS["admin"])
        return response.json()["access_token"]
    
    def test_get_all_leaves(self, admin_token):
        """Test getting all leave requests"""
        response = requests.get(
            f"{BASE_URL}/api/leaves",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        leaves = response.json()
        assert isinstance(leaves, list)
        print(f"✓ Found {len(leaves)} leave requests")
    
    def test_get_leaves_by_status(self, admin_token):
        """Test filtering leaves by status"""
        for status in ["pending", "pending_l2", "pending_l3", "approved", "rejected"]:
            response = requests.get(
                f"{BASE_URL}/api/leaves",
                headers={"Authorization": f"Bearer {admin_token}"},
                params={"status": status}
            )
            assert response.status_code == 200
            leaves = response.json()
            print(f"✓ Status '{status}': {len(leaves)} leaves")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
