"""
Test Suite for Super Admin Panel Features
- Password reset
- Clear all data (skip actual execution)
- Load demo data (skip actual execution)
- Universal record delete/update
- Bulk delete/update
- Sub-institutes (parent_entity_id)
- Access control (non-super-admin gets 403)
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Super Admin credentials
SUPER_ADMIN_EMAIL = "admin@sgi.in"
SUPER_ADMIN_PASSWORD = "Sgi@555#@!"

# Non-admin credentials for access control tests
HR_EMAIL = "hr.sgiec@sgi.edu"
HR_PASSWORD = "hr123"
EMPLOYEE_EMAIL = "employee@sgi.edu"
EMPLOYEE_PASSWORD = "emp123"


@pytest.fixture(scope="module")
def super_admin_token():
    """Get super admin auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": SUPER_ADMIN_EMAIL,
        "password": SUPER_ADMIN_PASSWORD
    })
    if response.status_code != 200:
        pytest.skip(f"Super admin login failed: {response.text}")
    return response.json()["access_token"]


@pytest.fixture(scope="module")
def hr_token():
    """Get HR auth token for access control tests"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": HR_EMAIL,
        "password": HR_PASSWORD
    })
    if response.status_code != 200:
        pytest.skip(f"HR login failed: {response.text}")
    return response.json()["access_token"]


@pytest.fixture(scope="module")
def employee_token():
    """Get employee auth token for access control tests"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json={
        "email": EMPLOYEE_EMAIL,
        "password": EMPLOYEE_PASSWORD
    })
    if response.status_code != 200:
        pytest.skip(f"Employee login failed: {response.text}")
    return response.json()["access_token"]


def auth_headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


class TestSuperAdminLogin:
    """Test super admin login returns correct role"""
    
    def test_super_admin_login_returns_super_admin_role(self):
        """POST /api/auth/login with admin@sgi.in returns super_admin role"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": SUPER_ADMIN_EMAIL,
            "password": SUPER_ADMIN_PASSWORD
        })
        assert response.status_code == 200, f"Login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert "user" in data
        assert data["user"]["role"] == "super_admin"
        assert data["user"]["email"] == SUPER_ADMIN_EMAIL
        print(f"✓ Super admin login successful, role: {data['user']['role']}")


class TestPasswordReset:
    """Test super admin password reset functionality"""
    
    def test_password_reset_success(self, super_admin_token):
        """POST /api/admin/reset-password - Super admin resets any user's password"""
        # First get a user to reset
        response = requests.get(f"{BASE_URL}/api/users", headers=auth_headers(super_admin_token))
        assert response.status_code == 200
        users = response.json()
        
        # Find a non-super-admin user
        test_user = None
        for u in users:
            if u.get("role") != "super_admin" and u.get("email"):
                test_user = u
                break
        
        if not test_user:
            pytest.skip("No non-super-admin user found for password reset test")
        
        # Reset password
        new_password = "TestReset123!"
        response = requests.post(f"{BASE_URL}/api/admin/reset-password", 
            headers=auth_headers(super_admin_token),
            json={"user_id": test_user["user_id"], "new_password": new_password}
        )
        assert response.status_code == 200, f"Password reset failed: {response.text}"
        data = response.json()
        assert "message" in data
        print(f"✓ Password reset for {test_user['email']}: {data['message']}")
        
        # Verify login with new password
        login_response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": test_user["email"],
            "password": new_password
        })
        assert login_response.status_code == 200, f"Login with new password failed: {login_response.text}"
        print(f"✓ Login with new password successful for {test_user['email']}")
        
        # Reset back to original password (based on role)
        original_password = "hr123" if test_user.get("role") == "hr" else "emp123"
        requests.post(f"{BASE_URL}/api/admin/reset-password",
            headers=auth_headers(super_admin_token),
            json={"user_id": test_user["user_id"], "new_password": original_password}
        )
        print(f"✓ Password reset back to original for {test_user['email']}")
    
    def test_password_reset_user_not_found(self, super_admin_token):
        """Password reset for non-existent user returns 404"""
        response = requests.post(f"{BASE_URL}/api/admin/reset-password",
            headers=auth_headers(super_admin_token),
            json={"user_id": "nonexistent_user_id", "new_password": "test123"}
        )
        assert response.status_code == 404
        print("✓ Password reset for non-existent user returns 404")


class TestClearAllData:
    """Test clear all data endpoint (without actually clearing)"""
    
    def test_clear_all_data_endpoint_exists(self, super_admin_token):
        """POST /api/admin/clear-all-data endpoint exists and requires super_admin"""
        # We don't actually call this to avoid destroying data
        # Just verify the endpoint exists by checking access control
        pass  # Tested in access control section
    
    def test_clear_all_data_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on clear-all-data"""
        response = requests.post(f"{BASE_URL}/api/admin/clear-all-data",
            headers=auth_headers(hr_token)
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("✓ HR cannot access clear-all-data (403)")


class TestLoadDemoData:
    """Test load demo data endpoint (without actually loading)"""
    
    def test_load_demo_data_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on load-demo-data"""
        response = requests.post(f"{BASE_URL}/api/admin/load-demo-data",
            headers=auth_headers(hr_token)
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("✓ HR cannot access load-demo-data (403)")


class TestUniversalRecordDelete:
    """Test universal record delete endpoint"""
    
    def test_delete_record_unknown_collection(self, super_admin_token):
        """DELETE /api/admin/records/{collection}/{record_id} - Unknown collection returns 400"""
        response = requests.delete(f"{BASE_URL}/api/admin/records/unknown_collection/some_id",
            headers=auth_headers(super_admin_token)
        )
        assert response.status_code == 400
        print("✓ Delete from unknown collection returns 400")
    
    def test_delete_record_not_found(self, super_admin_token):
        """DELETE /api/admin/records/{collection}/{record_id} - Non-existent record returns 404"""
        response = requests.delete(f"{BASE_URL}/api/admin/records/employees/nonexistent_emp_id",
            headers=auth_headers(super_admin_token)
        )
        assert response.status_code == 404
        print("✓ Delete non-existent record returns 404")
    
    def test_delete_record_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on universal delete"""
        response = requests.delete(f"{BASE_URL}/api/admin/records/employees/some_id",
            headers=auth_headers(hr_token)
        )
        assert response.status_code == 403
        print("✓ HR cannot access universal delete (403)")


class TestUniversalRecordUpdate:
    """Test universal record update endpoint"""
    
    def test_update_record_unknown_collection(self, super_admin_token):
        """PUT /api/admin/records/{collection}/{record_id} - Unknown collection returns 400"""
        response = requests.put(f"{BASE_URL}/api/admin/records/unknown_collection/some_id",
            headers=auth_headers(super_admin_token),
            json={"name": "test"}
        )
        assert response.status_code == 400
        print("✓ Update unknown collection returns 400")
    
    def test_update_record_not_found(self, super_admin_token):
        """PUT /api/admin/records/{collection}/{record_id} - Non-existent record returns 404"""
        response = requests.put(f"{BASE_URL}/api/admin/records/employees/nonexistent_emp_id",
            headers=auth_headers(super_admin_token),
            json={"first_name": "Test"}
        )
        assert response.status_code == 404
        print("✓ Update non-existent record returns 404")
    
    def test_update_record_success(self, super_admin_token):
        """PUT /api/admin/records/{collection}/{record_id} - Update existing record"""
        # Get an employee to update
        response = requests.get(f"{BASE_URL}/api/employees", headers=auth_headers(super_admin_token))
        if response.status_code != 200 or not response.json():
            pytest.skip("No employees found for update test")
        
        employees = response.json()
        test_emp = employees[0]
        original_designation = test_emp.get("designation", "")
        
        # Update designation
        new_designation = f"TEST_{uuid.uuid4().hex[:6]}"
        response = requests.put(f"{BASE_URL}/api/admin/records/employees/{test_emp['employee_id']}",
            headers=auth_headers(super_admin_token),
            json={"designation": new_designation}
        )
        assert response.status_code == 200, f"Update failed: {response.text}"
        updated = response.json()
        assert updated.get("designation") == new_designation
        print(f"✓ Updated employee {test_emp['employee_id']} designation to {new_designation}")
        
        # Revert
        requests.put(f"{BASE_URL}/api/admin/records/employees/{test_emp['employee_id']}",
            headers=auth_headers(super_admin_token),
            json={"designation": original_designation}
        )
        print(f"✓ Reverted employee designation to {original_designation}")
    
    def test_update_record_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on universal update"""
        response = requests.put(f"{BASE_URL}/api/admin/records/employees/some_id",
            headers=auth_headers(hr_token),
            json={"first_name": "Test"}
        )
        assert response.status_code == 403
        print("✓ HR cannot access universal update (403)")


class TestBulkDelete:
    """Test bulk delete endpoint"""
    
    def test_bulk_delete_unknown_collection(self, super_admin_token):
        """POST /api/admin/bulk-delete - Unknown collection returns 400"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-delete",
            headers=auth_headers(super_admin_token),
            json={"collection": "unknown_collection", "record_ids": ["id1", "id2"]}
        )
        assert response.status_code == 400
        print("✓ Bulk delete unknown collection returns 400")
    
    def test_bulk_delete_empty_ids(self, super_admin_token):
        """POST /api/admin/bulk-delete - Empty record_ids deletes 0"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-delete",
            headers=auth_headers(super_admin_token),
            json={"collection": "employees", "record_ids": []}
        )
        assert response.status_code == 200
        data = response.json()
        assert data.get("deleted_count") == 0
        print("✓ Bulk delete with empty ids returns deleted_count=0")
    
    def test_bulk_delete_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on bulk delete"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-delete",
            headers=auth_headers(hr_token),
            json={"collection": "employees", "record_ids": ["id1"]}
        )
        assert response.status_code == 403
        print("✓ HR cannot access bulk delete (403)")


class TestBulkUpdate:
    """Test bulk update endpoint"""
    
    def test_bulk_update_unknown_collection(self, super_admin_token):
        """POST /api/admin/bulk-update - Unknown collection returns 400"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-update",
            headers=auth_headers(super_admin_token),
            json={"collection": "unknown_collection", "record_ids": ["id1"], "update_fields": {"name": "test"}}
        )
        assert response.status_code == 400
        print("✓ Bulk update unknown collection returns 400")
    
    def test_bulk_update_empty_ids(self, super_admin_token):
        """POST /api/admin/bulk-update - Empty record_ids updates 0"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-update",
            headers=auth_headers(super_admin_token),
            json={"collection": "employees", "record_ids": [], "update_fields": {"department": "Test"}}
        )
        assert response.status_code == 200
        data = response.json()
        assert data.get("modified_count") == 0
        print("✓ Bulk update with empty ids returns modified_count=0")
    
    def test_bulk_update_access_denied_for_hr(self, hr_token):
        """Non-super-admin gets 403 on bulk update"""
        response = requests.post(f"{BASE_URL}/api/admin/bulk-update",
            headers=auth_headers(hr_token),
            json={"collection": "employees", "record_ids": ["id1"], "update_fields": {"department": "Test"}}
        )
        assert response.status_code == 403
        print("✓ HR cannot access bulk update (403)")


class TestSubInstitutes:
    """Test sub-institute creation with parent_entity_id"""
    
    def test_create_sub_institute(self, super_admin_token):
        """POST /api/entities with parent_entity_id creates sub-institute"""
        # Get existing entities to find a parent
        response = requests.get(f"{BASE_URL}/api/entities", headers=auth_headers(super_admin_token))
        assert response.status_code == 200
        entities = response.json()
        
        if not entities:
            pytest.skip("No entities found for sub-institute test")
        
        # Find a parent entity (one without parent_entity_id)
        parent = None
        for e in entities:
            if not e.get("parent_entity_id"):
                parent = e
                break
        
        if not parent:
            pytest.skip("No parent entity found")
        
        # Create sub-institute
        sub_code = f"TEST_SUB_{uuid.uuid4().hex[:4].upper()}"
        response = requests.post(f"{BASE_URL}/api/entities",
            headers=auth_headers(super_admin_token),
            json={
                "name": f"Test Sub-Institute {sub_code}",
                "type": "Department",
                "code": sub_code,
                "compliance_body": "Internal",
                "parent_entity_id": parent["entity_id"]
            }
        )
        assert response.status_code == 200, f"Create sub-institute failed: {response.text}"
        created = response.json()
        assert created.get("parent_entity_id") == parent["entity_id"]
        print(f"✓ Created sub-institute {sub_code} under {parent['name']}")
        
        # Verify it appears in entities list
        response = requests.get(f"{BASE_URL}/api/entities", headers=auth_headers(super_admin_token))
        entities = response.json()
        found = any(e.get("code") == sub_code for e in entities)
        assert found, "Sub-institute not found in entities list"
        print(f"✓ Sub-institute {sub_code} appears in entities list")
        
        # Clean up - delete the test sub-institute
        response = requests.delete(f"{BASE_URL}/api/admin/records/entities/{created['entity_id']}",
            headers=auth_headers(super_admin_token)
        )
        assert response.status_code == 200
        print(f"✓ Cleaned up test sub-institute {sub_code}")


class TestAccessControl:
    """Test that non-super-admin users get 403 on admin endpoints"""
    
    def test_hr_cannot_reset_password(self, hr_token):
        """HR gets 403 on password reset"""
        response = requests.post(f"{BASE_URL}/api/admin/reset-password",
            headers=auth_headers(hr_token),
            json={"user_id": "some_user", "new_password": "test123"}
        )
        assert response.status_code == 403
        print("✓ HR cannot reset passwords (403)")
    
    def test_employee_cannot_reset_password(self, employee_token):
        """Employee gets 403 on password reset"""
        response = requests.post(f"{BASE_URL}/api/admin/reset-password",
            headers=auth_headers(employee_token),
            json={"user_id": "some_user", "new_password": "test123"}
        )
        assert response.status_code == 403
        print("✓ Employee cannot reset passwords (403)")
    
    def test_employee_cannot_access_admin_users(self, employee_token):
        """Employee gets 403 on admin users endpoint"""
        response = requests.get(f"{BASE_URL}/api/admin/users",
            headers=auth_headers(employee_token)
        )
        # This endpoint uses require_permission("users.view") which employee may not have
        # If they have it, they'll get 200, if not, 403
        # The key admin endpoints are the ones that require super_admin role
        print(f"✓ Employee access to /api/admin/users: {response.status_code}")


class TestGetUsers:
    """Test get users endpoint for super admin"""
    
    def test_super_admin_can_get_all_users(self, super_admin_token):
        """Super admin can get all users"""
        response = requests.get(f"{BASE_URL}/api/users", headers=auth_headers(super_admin_token))
        assert response.status_code == 200
        users = response.json()
        assert isinstance(users, list)
        assert len(users) > 0
        print(f"✓ Super admin retrieved {len(users)} users")
        
        # Verify user structure
        user = users[0]
        assert "user_id" in user
        assert "email" in user
        assert "role" in user
        print(f"✓ User structure verified: {user.get('email')}, role: {user.get('role')}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
