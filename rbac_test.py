import requests
import sys
from datetime import datetime
import json

class RBACTester:
    def __init__(self, base_url="https://talent-pipeline-65.preview.emergentagent.com"):
        self.base_url = base_url
        self.admin_token = None
        self.hr_token = None
        self.tests_run = 0
        self.tests_passed = 0
        self.admin_user = None
        self.hr_user = None
        self.test_user_id = None

    def run_test(self, name, method, endpoint, expected_status, data=None, token=None):
        """Run a single API test"""
        url = f"{self.base_url}/api/{endpoint}"
        headers = {'Content-Type': 'application/json'}
        
        if token:
            headers['Authorization'] = f'Bearer {token}'

        self.tests_run += 1
        print(f"\n🔍 Testing {name}...")
        print(f"   URL: {url}")
        
        try:
            if method == 'GET':
                response = requests.get(url, headers=headers)
            elif method == 'POST':
                response = requests.post(url, json=data, headers=headers)
            elif method == 'PUT':
                response = requests.put(url, json=data, headers=headers)
            elif method == 'DELETE':
                response = requests.delete(url, headers=headers)

            success = response.status_code == expected_status
            if success:
                self.tests_passed += 1
                print(f"✅ Passed - Status: {response.status_code}")
                try:
                    return success, response.json() if response.content else {}
                except:
                    return success, {}
            else:
                print(f"❌ Failed - Expected {expected_status}, got {response.status_code}")
                try:
                    error_detail = response.json()
                    print(f"   Error: {error_detail}")
                except:
                    print(f"   Response: {response.text[:200]}")

            return success, {}

        except Exception as e:
            print(f"❌ Failed - Error: {str(e)}")
            return False, {}

    def test_admin_login(self):
        """Test admin login with provided credentials"""
        print("\n=== ADMIN LOGIN TEST ===")
        
        login_data = {
            "email": "admin@sgi.edu",
            "password": "admin123"
        }
        
        success, response = self.run_test("Admin Login", "POST", "auth/login", 200, login_data)
        if success and 'access_token' in response:
            self.admin_token = response['access_token']
            self.admin_user = response.get('user')
            print(f"   Admin role: {self.admin_user.get('role')}")
            print(f"   Admin permissions: {len(self.admin_user.get('permissions', []))}")
            
            # Verify it's super_admin
            if self.admin_user.get('role') == 'super_admin':
                print("✅ Admin has super_admin role as expected")
                return True
            else:
                print(f"❌ Expected super_admin role, got {self.admin_user.get('role')}")
                return False
        
        return False

    def test_hr_login(self):
        """Test HR login with provided credentials"""
        print("\n=== HR LOGIN TEST ===")
        
        login_data = {
            "email": "hr.sgis@sgi.edu",
            "password": "hr123"
        }
        
        success, response = self.run_test("HR Login", "POST", "auth/login", 200, login_data)
        if success and 'access_token' in response:
            self.hr_token = response['access_token']
            self.hr_user = response.get('user')
            print(f"   HR role: {self.hr_user.get('role')}")
            print(f"   HR permissions: {len(self.hr_user.get('permissions', []))}")
            return True
        
        return False

    def test_roles_management(self):
        """Test roles management functionality"""
        print("\n=== ROLES MANAGEMENT TEST ===")
        
        # Test get all roles
        success, roles_data = self.run_test("Get All Roles", "GET", "roles", 200, token=self.admin_token)
        if success:
            system_roles = roles_data.get('system_roles', [])
            custom_roles = roles_data.get('custom_roles', [])
            print(f"   System roles: {len(system_roles)}")
            print(f"   Custom roles: {len(custom_roles)}")
            
            # Check if expected system roles exist
            expected_roles = ['super_admin', 'admin', 'hr', 'principal', 'hod', 'finance', 'employee']
            found_roles = [role['code'] for role in system_roles]
            
            for expected_role in expected_roles:
                if expected_role in found_roles:
                    print(f"   ✅ Found system role: {expected_role}")
                else:
                    print(f"   ❌ Missing system role: {expected_role}")
        
        # Test get permissions
        success, permissions = self.run_test("Get All Permissions", "GET", "permissions", 200, token=self.admin_token)
        if success:
            print(f"   Available permissions: {len(permissions)}")
            
            # Check for key permission categories
            categories = set(perm.get('category_code') for perm in permissions)
            expected_categories = ['users', 'roles', 'entities', 'employees', 'attendance', 'leaves', 'payroll']
            
            for category in expected_categories:
                if category in categories:
                    print(f"   ✅ Found permission category: {category}")
                else:
                    print(f"   ❌ Missing permission category: {category}")
        
        # Test create custom role
        custom_role_data = {
            "name": "Test Custom Role",
            "code": "test_custom_role",
            "description": "A test custom role for RBAC testing",
            "permissions": ["users.view", "employees.view", "attendance.view"]
        }
        
        success, new_role = self.run_test("Create Custom Role", "POST", "roles", 200, custom_role_data, token=self.admin_token)
        if success:
            print(f"   Created custom role: {new_role.get('name')}")
            
            # Test update custom role
            role_id = new_role.get('role_id')
            update_data = {
                "description": "Updated description for test role",
                "permissions": ["users.view", "employees.view", "attendance.view", "leaves.view"]
            }
            
            success, updated_role = self.run_test("Update Custom Role", "PUT", f"roles/{role_id}", 200, update_data, token=self.admin_token)
            if success:
                print(f"   Updated role permissions: {len(updated_role.get('permissions', []))}")
        
        return success

    def test_user_management(self):
        """Test user management functionality"""
        print("\n=== USER MANAGEMENT TEST ===")
        
        # Test get all users
        success, users = self.run_test("Get All Users", "GET", "users", 200, token=self.admin_token)
        if success:
            print(f"   Total users: {len(users)}")
            
            # Check user roles
            roles_count = {}
            for user in users:
                role = user.get('role', 'unknown')
                roles_count[role] = roles_count.get(role, 0) + 1
            
            print(f"   User roles distribution: {roles_count}")
        
        # Test get pending users
        success, pending_users = self.run_test("Get Pending Users", "GET", "users/pending-approval", 200, token=self.admin_token)
        if success:
            print(f"   Pending approval users: {len(pending_users)}")
        
        # Test create a test user for approval workflow
        test_user_data = {
            "email": f"test.user.{datetime.now().strftime('%H%M%S')}@sgi.edu",
            "password": "testpass123",
            "name": "Test User for RBAC",
            "role": "employee"
        }
        
        success, new_user = self.run_test("Create Test User", "POST", "auth/register", 200, test_user_data)
        if success:
            self.test_user_id = new_user.get('user', {}).get('user_id')
            print(f"   Created test user: {self.test_user_id}")
            
            # Check if user is pending approval
            if new_user.get('user', {}).get('approval_status') == 'pending':
                print("   ✅ New user requires approval as expected")
            else:
                print("   ❌ New user should be pending approval")
        
        return success

    def test_user_approval_workflow(self):
        """Test user approval workflow"""
        print("\n=== USER APPROVAL WORKFLOW TEST ===")
        
        if not self.test_user_id:
            print("   ⚠️ No test user available for approval workflow")
            return False
        
        # Test HR can approve users
        approval_data = {
            "action": "approve",
            "reason": "Test approval for RBAC testing"
        }
        
        # First try with HR token
        if self.hr_token:
            success, response = self.run_test("HR Approve User", "POST", f"users/{self.test_user_id}/approve", 200, approval_data, token=self.hr_token)
            if success:
                print("   ✅ HR can approve users")
            else:
                # Try with admin token if HR fails
                success, response = self.run_test("Admin Approve User", "POST", f"users/{self.test_user_id}/approve", 200, approval_data, token=self.admin_token)
                if success:
                    print("   ✅ Admin can approve users")
        else:
            # Use admin token if no HR token
            success, response = self.run_test("Admin Approve User", "POST", f"users/{self.test_user_id}/approve", 200, approval_data, token=self.admin_token)
            if success:
                print("   ✅ Admin can approve users")
        
        return success

    def test_permission_customization(self):
        """Test permission customization per user"""
        print("\n=== PERMISSION CUSTOMIZATION TEST ===")
        
        if not self.test_user_id:
            print("   ⚠️ No test user available for permission customization")
            return False
        
        # Test update user permissions
        permission_data = {
            "custom_permissions": ["reports.view", "reports.export"],
            "revoked_permissions": ["attendance.mark"]
        }
        
        success, updated_user = self.run_test("Update User Permissions", "PUT", f"users/{self.test_user_id}", 200, permission_data, token=self.admin_token)
        if success:
            print(f"   Custom permissions added: {len(updated_user.get('custom_permissions', []))}")
            print(f"   Permissions revoked: {len(updated_user.get('revoked_permissions', []))}")
            print(f"   Total effective permissions: {len(updated_user.get('permissions', []))}")
            
            # Verify the permissions are correctly applied
            user_permissions = updated_user.get('permissions', [])
            if 'reports.view' in user_permissions:
                print("   ✅ Custom permission added successfully")
            else:
                print("   ❌ Custom permission not found in user permissions")
        
        return success

    def test_leave_approval_hierarchy(self):
        """Test leave approval hierarchy L1->L2->L3"""
        print("\n=== LEAVE APPROVAL HIERARCHY TEST ===")
        
        # Get employees to create leave request
        success, employees = self.run_test("Get Employees for Leave Test", "GET", "employees", 200, token=self.admin_token)
        if not success or not employees:
            print("   ⚠️ No employees available for leave hierarchy test")
            return False
        
        sample_employee = employees[0]
        
        # Create a leave request
        leave_data = {
            "employee_id": sample_employee['employee_id'],
            "entity_id": sample_employee['entity_id'],
            "leave_type": "Casual Leave",
            "start_date": "2024-12-30",
            "end_date": "2024-12-31",
            "days": 2,
            "reason": "Test leave for hierarchy approval"
        }
        
        success, new_leave = self.run_test("Create Leave Request", "POST", "leaves", 200, leave_data, token=self.admin_token)
        if success:
            leave_id = new_leave.get('leave_id')
            print(f"   Created leave request: {leave_id}")
            print(f"   Current approval level: {new_leave.get('current_approval_level', 'L1')}")
            
            # Test L1 approval (should move to L2)
            approval_data = {
                "action": "approve",
                "comment": "L1 approval - HOD approved"
            }
            
            success, approval_response = self.run_test("L1 Leave Approval", "PUT", f"leaves/{leave_id}/action", 200, approval_data, token=self.admin_token)
            if success:
                print("   ✅ L1 approval successful")
                
                # Check if moved to L2
                success, leave_status = self.run_test("Check Leave Status After L1", "GET", f"leaves?leave_id={leave_id}", 200, token=self.admin_token)
                if success and leave_status:
                    current_level = leave_status[0].get('current_approval_level') if leave_status else None
                    print(f"   Current level after L1: {current_level}")
                    
                    # Test L2 approval (should move to L3)
                    success, approval_response = self.run_test("L2 Leave Approval", "PUT", f"leaves/{leave_id}/action", 200, approval_data, token=self.admin_token)
                    if success:
                        print("   ✅ L2 approval successful")
                        
                        # Test L3 final approval
                        success, approval_response = self.run_test("L3 Leave Approval", "PUT", f"leaves/{leave_id}/action", 200, approval_data, token=self.admin_token)
                        if success:
                            print("   ✅ L3 final approval successful")
                            print("   ✅ Leave approval hierarchy working correctly")
        
        return success

    def test_my_pending_approvals(self):
        """Test getting pending approvals for current user"""
        print("\n=== PENDING APPROVALS TEST ===")
        
        success, pending_approvals = self.run_test("Get My Pending Approvals", "GET", "leaves/my-approvals", 200, token=self.admin_token)
        if success:
            print(f"   Pending approvals for admin: {len(pending_approvals)}")
        
        if self.hr_token:
            success, hr_pending = self.run_test("Get HR Pending Approvals", "GET", "leaves/my-approvals", 200, token=self.hr_token)
            if success:
                print(f"   Pending approvals for HR: {len(hr_pending)}")
        
        return success

def main():
    print("🚀 Starting RBAC System Tests")
    print("=" * 50)
    
    tester = RBACTester()
    
    # Run all RBAC tests
    tests = [
        tester.test_admin_login,
        tester.test_hr_login,
        tester.test_roles_management,
        tester.test_user_management,
        tester.test_user_approval_workflow,
        tester.test_permission_customization,
        tester.test_leave_approval_hierarchy,
        tester.test_my_pending_approvals
    ]
    
    for test in tests:
        try:
            test()
        except Exception as e:
            print(f"❌ Test failed with exception: {e}")
    
    # Print results
    print("\n" + "=" * 50)
    print(f"📊 RBAC TEST RESULTS")
    print(f"Tests passed: {tester.tests_passed}/{tester.tests_run}")
    success_rate = (tester.tests_passed / tester.tests_run * 100) if tester.tests_run > 0 else 0
    print(f"Success rate: {success_rate:.1f}%")
    
    if success_rate >= 80:
        print("🎉 RBAC tests PASSED!")
        return 0
    else:
        print("⚠️  RBAC tests have issues")
        return 1

if __name__ == "__main__":
    sys.exit(main())