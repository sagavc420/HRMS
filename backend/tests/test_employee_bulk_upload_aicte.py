"""
Test Employee Bulk Upload, New Salary/Deduction/Bank Fields, and AICTE API Score
Tests for iteration 18 features:
1. POST /api/employees - Creating employee with new salary/deduction/bank fields
2. GET /api/employees/bulk-upload/template - Download Excel template
3. POST /api/employees/bulk-upload - Upload filled Excel file
4. GET /api/lnd/api-score/{employee_id} - AICTE API Score calculation
"""

import pytest
import requests
import os
import io
import pandas as pd
from datetime import datetime

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_EMAIL = "hr.sgiec@sgi.edu"
HR_PASSWORD = "hr123"
ADMIN_EMAIL = "admin@sgi.edu"
ADMIN_PASSWORD = "admin123"
EMPLOYEE_EMAIL = "employee@sgi.edu"
EMPLOYEE_PASSWORD = "emp123"

# Known employee with L&D activities
EMPLOYEE_WITH_LND = "EMP58C00FD2"  # Amit Kumar

@pytest.fixture(scope="module")
def api_client():
    """Shared requests session"""
    session = requests.Session()
    session.headers.update({"Content-Type": "application/json"})
    return session

@pytest.fixture(scope="module")
def hr_token(api_client):
    """Get HR authentication token"""
    response = api_client.post(f"{BASE_URL}/api/auth/login", json={
        "email": HR_EMAIL,
        "password": HR_PASSWORD
    })
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip(f"HR Authentication failed: {response.status_code} - {response.text}")

@pytest.fixture(scope="module")
def admin_token(api_client):
    """Get Admin authentication token"""
    response = api_client.post(f"{BASE_URL}/api/auth/login", json={
        "email": ADMIN_EMAIL,
        "password": ADMIN_PASSWORD
    })
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip(f"Admin Authentication failed: {response.status_code} - {response.text}")

@pytest.fixture(scope="module")
def employee_token(api_client):
    """Get Employee authentication token"""
    response = api_client.post(f"{BASE_URL}/api/auth/login", json={
        "email": EMPLOYEE_EMAIL,
        "password": EMPLOYEE_PASSWORD
    })
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip(f"Employee Authentication failed: {response.status_code} - {response.text}")


class TestEmployeeCreationWithNewFields:
    """Test POST /api/employees with new salary/deduction/bank fields"""
    
    def test_create_employee_with_all_salary_fields(self, api_client, hr_token):
        """Test creating employee with all new salary components"""
        unique_email = f"test_salary_{datetime.now().strftime('%Y%m%d%H%M%S')}@sgi.edu"
        
        employee_data = {
            "entity_id": "entity_2f2fd8bf",
            "first_name": "TEST_Salary",
            "last_name": "Employee",
            "email": unique_email,
            "category": "Assistant Professor",
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "date_of_joining": "2024-01-15",
            "appointment_type": "Permanent",
            # Salary components
            "gross_salary": 120000,
            "basic_salary": 80000,
            "agp": 7000,
            "da": 12000,
            "hra": 10000,
            "cla": 3000,
            "other_allowance": 8000,
            # Deduction components
            "provident_fund": 9600,
            "profession_tax": 200,
            "bus": 500,
            "accommodation": 1000,
            "tds": 5000,
            "localmart": 200,
            "other_deduction": 300,
            # Bank details
            "bank_name": "State Bank of India",
            "bank_account": "1234567890123456",
            "ifsc_code": "SBIN0001234"
        }
        
        response = api_client.post(
            f"{BASE_URL}/api/employees",
            json=employee_data,
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200, f"Failed to create employee: {response.text}"
        data = response.json()
        
        # Verify salary fields
        assert data["gross_salary"] == 120000
        assert data["basic_salary"] == 80000
        assert data["agp"] == 7000
        assert data["da"] == 12000
        assert data["hra"] == 10000
        assert data["cla"] == 3000
        assert data["other_allowance"] == 8000
        
        # Verify deduction fields
        assert data["provident_fund"] == 9600
        assert data["profession_tax"] == 200
        assert data["bus"] == 500
        assert data["accommodation"] == 1000
        assert data["tds"] == 5000
        assert data["localmart"] == 200
        assert data["other_deduction"] == 300
        
        # Verify bank details
        assert data["bank_name"] == "State Bank of India"
        assert data["bank_account"] == "1234567890123456"
        assert data["ifsc_code"] == "SBIN0001234"
        
        print(f"✓ Employee created with all salary/deduction/bank fields: {data['employee_id']}")
        
        # Cleanup - deactivate the test employee
        api_client.delete(
            f"{BASE_URL}/api/employees/{data['employee_id']}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
    
    def test_create_employee_with_partial_salary_fields(self, api_client, hr_token):
        """Test creating employee with only some salary fields (others default to 0)"""
        unique_email = f"test_partial_{datetime.now().strftime('%Y%m%d%H%M%S')}@sgi.edu"
        
        employee_data = {
            "entity_id": "entity_2f2fd8bf",
            "first_name": "TEST_Partial",
            "last_name": "Salary",
            "email": unique_email,
            "category": "Lecturer",
            "department": "Electronics",
            "designation": "Lecturer",
            "date_of_joining": "2024-06-01",
            "appointment_type": "Contract",
            "basic_salary": 50000,
            "gross_salary": 60000
        }
        
        response = api_client.post(
            f"{BASE_URL}/api/employees",
            json=employee_data,
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200, f"Failed: {response.text}"
        data = response.json()
        
        # Verify provided fields
        assert data["basic_salary"] == 50000
        assert data["gross_salary"] == 60000
        
        # Verify defaults
        assert data["agp"] == 0
        assert data["da"] == 0
        assert data["hra"] == 0
        assert data["provident_fund"] == 0
        assert data["bank_name"] is None
        
        print(f"✓ Employee created with partial salary fields: {data['employee_id']}")
        
        # Cleanup
        api_client.delete(
            f"{BASE_URL}/api/employees/{data['employee_id']}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )


class TestBulkUploadTemplate:
    """Test GET /api/employees/bulk-upload/template"""
    
    def test_download_template_as_hr(self, api_client, hr_token):
        """HR can download the bulk upload template"""
        response = api_client.get(
            f"{BASE_URL}/api/employees/bulk-upload/template",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200, f"Failed to download template: {response.text}"
        assert 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' in response.headers.get('Content-Type', '')
        
        # Verify it's a valid Excel file
        content = response.content
        assert len(content) > 0, "Template file is empty"
        
        # Parse the Excel to verify structure
        df = pd.read_excel(io.BytesIO(content), sheet_name='Employees')
        
        # Verify all new columns are present
        expected_columns = [
            'first_name', 'last_name', 'email', 'category', 'department', 'designation',
            'date_of_joining', 'appointment_type',
            # Salary columns
            'gross_salary', 'basic_salary', 'agp', 'da', 'hra', 'cla', 'other_allowance',
            # Deduction columns
            'provident_fund', 'profession_tax', 'bus', 'accommodation', 'tds', 'localmart', 'other',
            # Bank columns
            'bank_name', 'bank_account', 'ifsc_code'
        ]
        
        for col in expected_columns:
            assert col in df.columns, f"Missing column: {col}"
        
        # Verify sample data exists
        assert len(df) >= 2, "Template should have sample rows"
        
        print(f"✓ Template downloaded with {len(df.columns)} columns and {len(df)} sample rows")
        print(f"  Columns: {list(df.columns)}")
    
    def test_download_template_as_admin(self, api_client, admin_token):
        """Admin can download the bulk upload template"""
        response = api_client.get(
            f"{BASE_URL}/api/employees/bulk-upload/template",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        
        assert response.status_code == 200, f"Failed: {response.text}"
        print("✓ Admin can download template")
    
    def test_download_template_unauthorized(self, api_client, employee_token):
        """Employee cannot download the bulk upload template"""
        response = api_client.get(
            f"{BASE_URL}/api/employees/bulk-upload/template",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        
        # Should be 403 Forbidden
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("✓ Employee correctly denied access to template")


class TestBulkUpload:
    """Test POST /api/employees/bulk-upload"""
    
    def test_bulk_upload_valid_excel(self, api_client, hr_token):
        """Test uploading a valid Excel file with employees"""
        # Create a test Excel file
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        test_data = {
            'first_name': ['TEST_Bulk1', 'TEST_Bulk2'],
            'middle_name': ['', ''],
            'last_name': ['Upload', 'Upload'],
            'email': [f'test_bulk1_{timestamp}@sgi.edu', f'test_bulk2_{timestamp}@sgi.edu'],
            'phone': ['9876543210', '9876543211'],
            'gender': ['Male', 'Female'],
            'date_of_birth': ['1990-01-15', '1992-05-20'],
            'category': ['Assistant Professor', 'Lecturer'],
            'department': ['Computer Science', 'Electronics'],
            'designation': ['Assistant Professor', 'Senior Lecturer'],
            'date_of_joining': ['2024-01-01', '2024-06-15'],
            'appointment_type': ['Permanent', 'Contract'],
            'gross_salary': [120000, 90000],
            'basic_salary': [80000, 60000],
            'agp': [7000, 6000],
            'da': [12000, 9000],
            'hra': [10000, 8000],
            'cla': [3000, 2000],
            'other_allowance': [8000, 5000],
            'provident_fund': [9600, 7200],
            'profession_tax': [200, 200],
            'bus': [0, 500],
            'accommodation': [0, 0],
            'tds': [5000, 3000],
            'localmart': [0, 0],
            'other': [0, 0],
            'highest_qualification': ['M.Tech', 'M.Sc'],
            'experience_years': [5, 3],
            'address': ['123 Main St', '456 Oak Ave'],
            'bank_name': ['SBI', 'HDFC'],
            'bank_account': ['1234567890', '0987654321'],
            'ifsc_code': ['SBIN0001234', 'HDFC0001234']
        }
        
        df = pd.DataFrame(test_data)
        
        # Create Excel file in memory
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Employees', index=False)
        output.seek(0)
        
        # Upload the file
        files = {'file': ('test_employees.xlsx', output, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
        
        response = requests.post(
            f"{BASE_URL}/api/employees/bulk-upload",
            files=files,
            data={'entity_id': 'entity_2f2fd8bf'},
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200, f"Bulk upload failed: {response.text}"
        data = response.json()
        
        assert "results" in data
        assert data["results"]["total_rows"] == 2
        assert len(data["results"]["success"]) == 2, f"Expected 2 successes, got {len(data['results']['success'])}"
        
        # Verify created employees have correct data
        for emp in data["results"]["success"]:
            emp_id = emp["employee_id"]
            
            # Fetch the employee to verify fields
            emp_response = api_client.get(
                f"{BASE_URL}/api/employees/{emp_id}",
                headers={"Authorization": f"Bearer {hr_token}"}
            )
            
            if emp_response.status_code == 200:
                emp_data = emp_response.json()
                assert emp_data["gross_salary"] > 0, "Gross salary not saved"
                assert emp_data["basic_salary"] > 0, "Basic salary not saved"
                assert emp_data["bank_name"] is not None, "Bank name not saved"
                print(f"  ✓ Employee {emp_id}: gross={emp_data['gross_salary']}, bank={emp_data['bank_name']}")
            
            # Cleanup
            api_client.delete(
                f"{BASE_URL}/api/employees/{emp_id}",
                headers={"Authorization": f"Bearer {hr_token}"}
            )
        
        print(f"✓ Bulk upload successful: {len(data['results']['success'])} employees created")
    
    def test_bulk_upload_invalid_file_type(self, api_client, hr_token):
        """Test uploading non-Excel file"""
        files = {'file': ('test.txt', b'not an excel file', 'text/plain')}
        
        response = requests.post(
            f"{BASE_URL}/api/employees/bulk-upload",
            files=files,
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 400, f"Expected 400, got {response.status_code}"
        print("✓ Invalid file type correctly rejected")
    
    def test_bulk_upload_duplicate_email(self, api_client, hr_token):
        """Test uploading Excel with duplicate email (using existing employee email)"""
        # First, get an existing employee email
        emp_response = api_client.get(
            f"{BASE_URL}/api/employees?entity_id=entity_2f2fd8bf",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        if emp_response.status_code != 200 or not emp_response.json():
            pytest.skip("No existing employees to test duplicate")
        
        existing_email = emp_response.json()[0]["email"]
        
        # Create Excel with existing email
        test_data = {
            'first_name': ['TEST_Dup'],
            'middle_name': [''],
            'last_name': ['Email'],
            'email': [existing_email],  # Use existing employee email
            'phone': ['9876543210'],
            'gender': ['Male'],
            'date_of_birth': ['1990-01-15'],
            'category': ['Assistant Professor'],
            'department': ['Computer Science'],
            'designation': ['Assistant Professor'],
            'date_of_joining': ['2024-01-01'],
            'appointment_type': ['Permanent'],
            'gross_salary': [100000],
            'basic_salary': [70000],
            'agp': [0],
            'da': [0],
            'hra': [0],
            'cla': [0],
            'other_allowance': [0],
            'provident_fund': [0],
            'profession_tax': [0],
            'bus': [0],
            'accommodation': [0],
            'tds': [0],
            'localmart': [0],
            'other': [0],
            'highest_qualification': ['M.Tech'],
            'experience_years': [5],
            'address': ['123 Main St'],
            'bank_name': ['SBI'],
            'bank_account': ['1234567890'],
            'ifsc_code': ['SBIN0001234']
        }
        
        df = pd.DataFrame(test_data)
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Employees', index=False)
        output.seek(0)
        
        files = {'file': ('test_dup.xlsx', output, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
        
        response = requests.post(
            f"{BASE_URL}/api/employees/bulk-upload",
            files=files,
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # Should have error for duplicate email
        assert len(data["results"]["errors"]) > 0, f"Expected error for duplicate email {existing_email}"
        assert "already exists" in data["results"]["errors"][0]["error"].lower()
        
        print(f"✓ Duplicate email ({existing_email}) correctly reported as error")


class TestAICTEApiScore:
    """Test GET /api/lnd/api-score/{employee_id}"""
    
    def test_get_api_score_for_employee_with_activities(self, api_client, hr_token):
        """Test AICTE API Score calculation for employee with L&D activities"""
        response = api_client.get(
            f"{BASE_URL}/api/lnd/api-score/{EMPLOYEE_WITH_LND}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert response.status_code == 200, f"Failed to get API score: {response.text}"
        data = response.json()
        
        # Verify response structure
        assert "total_api_score" in data
        assert "category_1_research" in data
        assert "category_2_teaching" in data
        assert "category_3_service" in data
        assert "breakdown" in data
        assert "total_activities" in data
        assert "verified_activities" in data
        
        print(f"✓ AICTE API Score for {EMPLOYEE_WITH_LND}:")
        print(f"  Total Score: {data['total_api_score']}")
        print(f"  Cat I (Research): {data['category_1_research']}")
        print(f"  Cat II (Teaching): {data['category_2_teaching']}")
        print(f"  Cat III (Service): {data['category_3_service']}")
        print(f"  Total Activities: {data['total_activities']}")
        print(f"  Verified Activities: {data['verified_activities']}")
    
    def test_api_score_employee_can_view_own(self, api_client, employee_token):
        """Employee can view their own API score"""
        # First get employee's ID
        response = api_client.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        
        if response.status_code == 200:
            activities = response.json()
            if activities:
                emp_id = activities[0].get("employee_id")
                
                score_response = api_client.get(
                    f"{BASE_URL}/api/lnd/api-score/{emp_id}",
                    headers={"Authorization": f"Bearer {employee_token}"}
                )
                
                assert score_response.status_code == 200, f"Failed: {score_response.text}"
                print("✓ Employee can view their own API score")
            else:
                print("⚠ No activities found for employee, skipping")
        else:
            pytest.skip("Could not get employee activities")
    
    def test_api_score_for_nonexistent_employee(self, api_client, hr_token):
        """Test API score for non-existent employee"""
        response = api_client.get(
            f"{BASE_URL}/api/lnd/api-score/NONEXISTENT123",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        # Should return 200 with 0 score (no activities)
        assert response.status_code == 200
        data = response.json()
        assert data["total_api_score"] == 0
        assert data["total_activities"] == 0
        
        print("✓ Non-existent employee returns 0 score")


class TestEmployeeFieldsRetrieval:
    """Test that new fields are correctly returned when fetching employees"""
    
    def test_newly_created_employee_has_all_fields(self, api_client, hr_token):
        """Verify newly created employee has all salary/deduction/bank fields"""
        # Create a new employee with all fields
        unique_email = f"test_fields_{datetime.now().strftime('%Y%m%d%H%M%S')}@sgi.edu"
        
        employee_data = {
            "entity_id": "entity_2f2fd8bf",
            "first_name": "TEST_Fields",
            "last_name": "Check",
            "email": unique_email,
            "category": "Lecturer",
            "department": "Test",
            "designation": "Test",
            "date_of_joining": "2024-01-01",
            "appointment_type": "Contract",
            "gross_salary": 100000,
            "basic_salary": 70000,
            "agp": 5000,
            "da": 3000,
            "hra": 2000,
            "cla": 1000,
            "other_allowance": 500,
            "provident_fund": 8400,
            "profession_tax": 200,
            "bus": 300,
            "accommodation": 0,
            "tds": 2000,
            "localmart": 100,
            "other_deduction": 50,
            "bank_name": "Test Bank",
            "bank_account": "9999888877776666",
            "ifsc_code": "TEST0001234"
        }
        
        # Create employee
        create_response = api_client.post(
            f"{BASE_URL}/api/employees",
            json=employee_data,
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert create_response.status_code == 200, f"Failed to create: {create_response.text}"
        created_emp = create_response.json()
        emp_id = created_emp["employee_id"]
        
        # Fetch the employee
        get_response = api_client.get(
            f"{BASE_URL}/api/employees/{emp_id}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        
        assert get_response.status_code == 200
        emp = get_response.json()
        
        # Check salary fields
        salary_fields = ['gross_salary', 'basic_salary', 'agp', 'da', 'hra', 'cla', 'other_allowance']
        for field in salary_fields:
            assert field in emp, f"Missing field: {field}"
            assert emp[field] == employee_data[field], f"Field {field} mismatch"
        
        # Check deduction fields
        deduction_fields = ['provident_fund', 'profession_tax', 'bus', 'accommodation', 'tds', 'localmart', 'other_deduction']
        for field in deduction_fields:
            assert field in emp, f"Missing field: {field}"
            assert emp[field] == employee_data[field], f"Field {field} mismatch"
        
        # Check bank fields
        assert emp["bank_name"] == "Test Bank"
        assert emp["bank_account"] == "9999888877776666"
        assert emp["ifsc_code"] == "TEST0001234"
        
        print(f"✓ All new fields correctly saved and retrieved for employee {emp_id}")
        print(f"  Salary: gross={emp['gross_salary']}, basic={emp['basic_salary']}, agp={emp['agp']}")
        print(f"  Deductions: pf={emp['provident_fund']}, tds={emp['tds']}")
        print(f"  Bank: {emp['bank_name']} - {emp['bank_account']}")
        
        # Cleanup - deactivate
        api_client.delete(
            f"{BASE_URL}/api/employees/{emp_id}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
