import requests
import sys
from datetime import datetime
import json

class HRMSAPITester:
    def __init__(self, base_url="https://talent-pipeline-65.preview.emergentagent.com"):
        self.base_url = base_url
        self.token = None
        self.tests_run = 0
        self.tests_passed = 0
        self.admin_user = None
        self.sample_entity = None
        self.sample_employee = None

    def run_test(self, name, method, endpoint, expected_status, data=None, headers=None):
        """Run a single API test"""
        url = f"{self.base_url}/api/{endpoint}"
        test_headers = {'Content-Type': 'application/json'}
        
        if self.token:
            test_headers['Authorization'] = f'Bearer {self.token}'
        if headers:
            test_headers.update(headers)

        self.tests_run += 1
        print(f"\n🔍 Testing {name}...")
        print(f"   URL: {url}")
        
        try:
            if method == 'GET':
                response = requests.get(url, headers=test_headers)
            elif method == 'POST':
                response = requests.post(url, json=data, headers=test_headers)
            elif method == 'PUT':
                response = requests.put(url, json=data, headers=test_headers)
            elif method == 'DELETE':
                response = requests.delete(url, headers=test_headers)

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

    def test_health_check(self):
        """Test basic health endpoints"""
        print("\n=== HEALTH CHECK TESTS ===")
        
        # Test root endpoint
        success, _ = self.run_test("Root Endpoint", "GET", "", 200)
        
        # Test health endpoint
        success, _ = self.run_test("Health Check", "GET", "health", 200)
        
        return success

    def test_seed_data(self):
        """Seed initial data"""
        print("\n=== SEEDING DATA ===")
        success, response = self.run_test("Seed Initial Data", "POST", "seed-data", 200)
        if success:
            print(f"   Admin credentials: {response.get('admin_email')} / {response.get('admin_password')}")
        return success

    def test_authentication(self):
        """Test authentication endpoints"""
        print("\n=== AUTHENTICATION TESTS ===")
        
        # Test login with admin credentials
        login_data = {
            "email": "admin@sgi.edu",
            "password": "admin123"
        }
        
        success, response = self.run_test("Admin Login", "POST", "auth/login", 200, login_data)
        if success and 'access_token' in response:
            self.token = response['access_token']
            self.admin_user = response.get('user')
            print(f"   Token obtained: {self.token[:20]}...")
            print(f"   User role: {self.admin_user.get('role')}")
            
            # Test get current user
            success, user_data = self.run_test("Get Current User", "GET", "auth/me", 200)
            return success
        
        return False

    def test_entities(self):
        """Test entity management"""
        print("\n=== ENTITY TESTS ===")
        
        # Get entities
        success, entities = self.run_test("Get Entities", "GET", "entities", 200)
        if success and entities:
            self.sample_entity = entities[0]
            print(f"   Found {len(entities)} entities")
            print(f"   Sample entity: {self.sample_entity.get('name')}")
        
        return success

    def test_employees(self):
        """Test employee management"""
        print("\n=== EMPLOYEE TESTS ===")
        
        # Get employees
        success, employees = self.run_test("Get Employees", "GET", "employees", 200)
        if success:
            print(f"   Found {len(employees)} employees")
            if employees:
                self.sample_employee = employees[0]
                print(f"   Sample employee: {self.sample_employee.get('first_name')} {self.sample_employee.get('last_name')}")
        
        # Test create employee
        if self.sample_entity:
            employee_data = {
                "entity_id": self.sample_entity['entity_id'],
                "first_name": "Test",
                "last_name": "Employee",
                "email": f"test.employee.{datetime.now().strftime('%H%M%S')}@sgi.edu",
                "category": "Assistant Professor",
                "department": "Computer Science",
                "designation": "Assistant Professor",
                "date_of_joining": "2024-01-15",
                "appointment_type": "Permanent",
                "basic_salary": 50000
            }
            
            success, new_emp = self.run_test("Create Employee", "POST", "employees", 200, employee_data)
            if success:
                print(f"   Created employee: {new_emp.get('employee_id')}")
        
        return success

    def test_attendance(self):
        """Test attendance management"""
        print("\n=== ATTENDANCE TESTS ===")
        
        # Get attendance
        success, attendance = self.run_test("Get Attendance", "GET", "attendance", 200)
        if success:
            print(f"   Found {len(attendance)} attendance records")
        
        # Test create attendance if we have an employee
        if self.sample_employee:
            attendance_data = {
                "employee_id": self.sample_employee['employee_id'],
                "entity_id": self.sample_employee['entity_id'],
                "date": datetime.now().strftime('%Y-%m-%d'),
                "check_in": "09:00:00",
                "check_out": "17:30:00",
                "status": "present",
                "attendance_type": "manual"
            }
            
            success, _ = self.run_test("Create Attendance", "POST", "attendance", 200, attendance_data)
        
        return success

    def test_leaves(self):
        """Test leave management"""
        print("\n=== LEAVE TESTS ===")
        
        # Get leave requests
        success, leaves = self.run_test("Get Leave Requests", "GET", "leaves", 200)
        if success:
            print(f"   Found {len(leaves)} leave requests")
        
        # Test create leave request
        if self.sample_employee:
            leave_data = {
                "employee_id": self.sample_employee['employee_id'],
                "entity_id": self.sample_employee['entity_id'],
                "leave_type": "Casual Leave",
                "start_date": "2024-12-25",
                "end_date": "2024-12-26",
                "days": 2,
                "reason": "Test leave request"
            }
            
            success, new_leave = self.run_test("Create Leave Request", "POST", "leaves", 200, leave_data)
            if success and new_leave:
                leave_id = new_leave.get('leave_id')
                print(f"   Created leave request: {leave_id}")
                
                # Test approve leave
                success, _ = self.run_test("Approve Leave", "PUT", f"leaves/{leave_id}/approve", 200)
        
        return success

    def test_payroll(self):
        """Test payroll management"""
        print("\n=== PAYROLL TESTS ===")
        
        # Get payroll records
        success, payroll = self.run_test("Get Payroll Records", "GET", "payroll", 200)
        if success:
            print(f"   Found {len(payroll)} payroll records")
        
        # Test generate payroll
        if self.sample_employee:
            payroll_data = {
                "employee_id": self.sample_employee['employee_id'],
                "entity_id": self.sample_employee['entity_id'],
                "month": datetime.now().strftime('%Y-%m')
            }
            
            success, new_payroll = self.run_test("Generate Payroll", "POST", "payroll/generate", 200, payroll_data)
            if success and new_payroll:
                payroll_id = new_payroll.get('payroll_id')
                print(f"   Generated payroll: {payroll_id}")
                print(f"   Net salary: ₹{new_payroll.get('net_salary', 0)}")
        
        return success

    def test_dashboard(self):
        """Test dashboard endpoints"""
        print("\n=== DASHBOARD TESTS ===")
        
        # Test dashboard stats
        success, stats = self.run_test("Dashboard Stats", "GET", "dashboard/stats", 200)
        if success:
            print(f"   Total employees: {stats.get('total_employees', 0)}")
            print(f"   Present today: {stats.get('present_today', 0)}")
            print(f"   Attendance rate: {stats.get('attendance_rate', 0)}%")
        
        # Test attendance trend
        success, trend = self.run_test("Attendance Trend", "GET", "dashboard/attendance-trend", 200)
        if success:
            print(f"   Trend data points: {len(trend)}")
        
        # Test compliance status
        success, compliance = self.run_test("Compliance Status", "GET", "dashboard/compliance-status", 200)
        if success:
            print(f"   UGC compliance: {compliance.get('ugc_compliance_rate', 0)}%")
            print(f"   AICTE compliance: {compliance.get('aicte_compliance_rate', 0)}%")
        
        return success

    def test_constants(self):
        """Test constants endpoint"""
        print("\n=== CONSTANTS TESTS ===")
        
        success, constants = self.run_test("Get Constants", "GET", "constants", 200)
        if success:
            print(f"   Entity types: {len(constants.get('entity_types', []))}")
            print(f"   Employee categories: {len(constants.get('employee_categories', []))}")
            print(f"   Leave types: {len(constants.get('leave_types', []))}")
        
        return success

def main():
    print("🚀 Starting HRMS API Tests")
    print("=" * 50)
    
    tester = HRMSAPITester()
    
    # Run all tests
    tests = [
        tester.test_health_check,
        tester.test_seed_data,
        tester.test_authentication,
        tester.test_constants,
        tester.test_entities,
        tester.test_employees,
        tester.test_attendance,
        tester.test_leaves,
        tester.test_payroll,
        tester.test_dashboard
    ]
    
    for test in tests:
        try:
            test()
        except Exception as e:
            print(f"❌ Test failed with exception: {e}")
    
    # Print results
    print("\n" + "=" * 50)
    print(f"📊 FINAL RESULTS")
    print(f"Tests passed: {tester.tests_passed}/{tester.tests_run}")
    success_rate = (tester.tests_passed / tester.tests_run * 100) if tester.tests_run > 0 else 0
    print(f"Success rate: {success_rate:.1f}%")
    
    if success_rate >= 80:
        print("🎉 Backend tests PASSED!")
        return 0
    else:
        print("⚠️  Backend tests have issues")
        return 1

if __name__ == "__main__":
    sys.exit(main())