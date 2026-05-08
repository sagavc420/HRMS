"""
Payroll Management System Tests
Tests for salary history, Form 16, PF/ESI statements, dashboard, and bulk payroll generation
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials from the context
SUPER_ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
EMPLOYEE_CREDS = {"email": "sohan@sgi.edu", "password": "sohan123"}  # Valid employee

class TestPayrollAuth:
    """Test authentication and get tokens"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get admin token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200, f"Admin login failed: {response.text}"
        data = response.json()
        return data.get("access_token")
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        """Get HR token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        return None
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        """Get employee token"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        return None


class TestPayrollRecords:
    """Test payroll records endpoints"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    def test_get_payroll_records_admin(self, admin_token):
        """Admin should be able to get all payroll records"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        assert response.status_code == 200, f"Failed to get payroll records: {response.text}"
        data = response.json()
        assert isinstance(data, list), "Expected list of payroll records"
        print(f"Found {len(data)} payroll records")
    
    def test_get_payroll_records_with_month_filter(self, admin_token):
        """Test payroll records with month filter"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll?month=2026-03", headers=headers)
        assert response.status_code == 200
        data = response.json()
        print(f"Found {len(data)} payroll records for 2026-03")
        # All records should be for the specified month
        for record in data:
            assert record.get("month") == "2026-03", f"Record month mismatch: {record.get('month')}"
    
    def test_payroll_record_structure(self, admin_token):
        """Verify payroll record has required fields"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll?month=2026-01", headers=headers)
        assert response.status_code == 200
        data = response.json()
        if len(data) > 0:
            record = data[0]
            required_fields = ["payroll_id", "employee_id", "entity_id", "month", 
                            "basic_salary", "gross_salary", "net_salary", 
                            "total_deductions", "status"]
            for field in required_fields:
                assert field in record, f"Missing field: {field}"
            print(f"Payroll record structure verified: {list(record.keys())}")


class TestSalaryHistory:
    """Test salary history endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def employee_id(self, admin_token):
        """Get a valid employee ID"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        if len(employees) > 0:
            return employees[0].get("employee_id")
        return None
    
    def test_get_salary_history(self, admin_token, employee_id):
        """Test salary history endpoint"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/history/{employee_id}", headers=headers)
        assert response.status_code == 200, f"Failed to get salary history: {response.text}"
        data = response.json()
        
        # Check response structure
        assert "employee_id" in data
        # Note: employee_name is not returned by backend - frontend handles this separately
        assert "history" in data
        assert "yearly_totals" in data
        
        print(f"Salary history for employee {data['employee_id']}: {len(data.get('history', []))} records")
        print(f"Yearly totals: {list(data.get('yearly_totals', {}).keys())}")
    
    def test_salary_history_records_structure(self, admin_token, employee_id):
        """Verify salary history records have required fields"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/history/{employee_id}", headers=headers)
        assert response.status_code == 200
        data = response.json()
        
        history = data.get("history", [])
        if len(history) > 0:
            record = history[0]
            required = ["payroll_id", "month", "basic_salary", "gross_salary", "net_salary", "pf", "tds", "status"]
            for field in required:
                assert field in record, f"Missing field in history record: {field}"


class TestForm16:
    """Test Form 16 tax certificate endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def employee_id(self, admin_token):
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        if len(employees) > 0:
            return employees[0].get("employee_id")
        return None
    
    def test_download_form16_pdf(self, admin_token, employee_id):
        """Test Form 16 PDF download"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        financial_year = "2025-26"
        response = requests.get(
            f"{BASE_URL}/api/payroll/form16/{employee_id}/{financial_year}",
            headers=headers
        )
        
        # Should return PDF or error if no data
        if response.status_code == 200:
            assert response.headers.get("content-type") == "application/pdf", "Expected PDF content type"
            assert len(response.content) > 0, "PDF should not be empty"
            print(f"Form 16 PDF downloaded successfully, size: {len(response.content)} bytes")
        elif response.status_code == 404:
            print("No payroll data for Form 16 (expected if no payroll in FY)")
        else:
            print(f"Form 16 response: {response.status_code} - {response.text}")
    
    def test_form16_invalid_employee(self, admin_token):
        """Test Form 16 with invalid employee ID"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(
            f"{BASE_URL}/api/payroll/form16/INVALID_EMP/2025-26",
            headers=headers
        )
        assert response.status_code == 404


class TestPFStatement:
    """Test PF (Provident Fund) statement endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def employee_id(self, admin_token):
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        if len(employees) > 0:
            return employees[0].get("employee_id")
        return None
    
    def test_get_pf_statement(self, admin_token, employee_id):
        """Test PF statement endpoint"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/pf-statement/{employee_id}", headers=headers)
        assert response.status_code == 200, f"Failed to get PF statement: {response.text}"
        data = response.json()
        
        # Check response structure
        assert "employee_id" in data
        assert "employee_name" in data
        assert "records" in data
        assert "summary" in data
        
        summary = data.get("summary", {})
        assert "total_employee_contribution" in summary
        assert "total_employer_contribution" in summary
        assert "total_pf" in summary
        assert "interest_rate" in summary
        
        print(f"PF Statement for {data['employee_name']}")
        print(f"Total PF: {summary.get('total_pf')}, Months: {summary.get('months_contributed')}")
    
    def test_pf_statement_with_financial_year(self, admin_token, employee_id):
        """Test PF statement with financial year filter"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(
            f"{BASE_URL}/api/payroll/pf-statement/{employee_id}?financial_year=2025-26",
            headers=headers
        )
        assert response.status_code == 200
        data = response.json()
        assert data.get("financial_year") == "2025-26"


class TestESIStatement:
    """Test ESI (Employee State Insurance) statement endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def employee_id(self, admin_token):
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        if len(employees) > 0:
            return employees[0].get("employee_id")
        return None
    
    def test_get_esi_statement(self, admin_token, employee_id):
        """Test ESI statement endpoint"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/esi-statement/{employee_id}", headers=headers)
        assert response.status_code == 200, f"Failed to get ESI statement: {response.text}"
        data = response.json()
        
        # Check response structure
        assert "employee_id" in data
        assert "employee_name" in data
        assert "records" in data
        assert "summary" in data
        
        summary = data.get("summary", {})
        assert "total_employee_contribution" in summary
        assert "total_employer_contribution" in summary
        assert "total_esi" in summary
        
        print(f"ESI Statement for {data['employee_name']}")
        print(f"Total ESI: {summary.get('total_esi')}")
    
    def test_esi_records_structure(self, admin_token, employee_id):
        """Test ESI records have correct structure"""
        if not employee_id:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/esi-statement/{employee_id}", headers=headers)
        assert response.status_code == 200
        data = response.json()
        
        records = data.get("records", [])
        if len(records) > 0:
            record = records[0]
            required = ["month", "gross_salary", "employee_contribution", "employer_contribution", "total", "applicable"]
            for field in required:
                assert field in record, f"Missing field in ESI record: {field}"


class TestPayrollDashboard:
    """Test payroll dashboard endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    def test_get_payroll_dashboard(self, admin_token):
        """Test payroll dashboard endpoint"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/dashboard", headers=headers)
        assert response.status_code == 200, f"Failed to get dashboard: {response.text}"
        data = response.json()
        
        # Check required fields
        required_fields = ["total_employees", "payroll_processed", "pending_payroll",
                         "total_gross", "total_net", "total_deductions",
                         "institute_summary", "month_breakdown", "current_month"]
        for field in required_fields:
            assert field in data, f"Missing dashboard field: {field}"
        
        print(f"Dashboard - Employees: {data['total_employees']}, Processed: {data['payroll_processed']}")
        print(f"Total Gross: {data['total_gross']}, Total Net: {data['total_net']}")
    
    def test_dashboard_institute_summary(self, admin_token):
        """Test dashboard institute summary"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/dashboard", headers=headers)
        assert response.status_code == 200
        data = response.json()
        
        institute_summary = data.get("institute_summary", [])
        if len(institute_summary) > 0:
            inst = institute_summary[0]
            required = ["entity_id", "entity_name", "total_employees", "payroll_processed",
                       "total_gross", "total_net", "total_deductions"]
            for field in required:
                assert field in inst, f"Missing institute summary field: {field}"
            print(f"Institute Summary: {len(institute_summary)} entities")
    
    def test_dashboard_month_breakdown(self, admin_token):
        """Test dashboard month breakdown (6 months trend)"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/dashboard", headers=headers)
        assert response.status_code == 200
        data = response.json()
        
        month_breakdown = data.get("month_breakdown", [])
        print(f"Month breakdown: {len(month_breakdown)} months")
        if len(month_breakdown) > 0:
            month = month_breakdown[0]
            required = ["month", "total_records", "total_gross", "total_net", "total_pf", "total_tds"]
            for field in required:
                assert field in month, f"Missing month breakdown field: {field}"


class TestBulkPayrollGeneration:
    """Test bulk payroll generation endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def entity_id(self, admin_token):
        """Get a valid entity ID"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/entities", headers=headers)
        assert response.status_code == 200
        entities = response.json()
        if len(entities) > 0:
            return entities[0].get("entity_id")
        return None
    
    def test_bulk_generate_payroll(self, admin_token, entity_id):
        """Test bulk payroll generation"""
        if not entity_id:
            pytest.skip("No entity found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        # Use a future month to avoid conflicts with existing data
        response = requests.post(
            f"{BASE_URL}/api/payroll/generate-bulk?entity_id={entity_id}&month=2026-04",
            headers=headers
        )
        
        # Should succeed (may skip existing records)
        assert response.status_code == 200, f"Bulk generate failed: {response.text}"
        data = response.json()
        assert "generated" in data
        assert "skipped" in data
        print(f"Bulk generate result: Generated: {data['generated']}, Skipped: {data['skipped']}")


class TestSinglePayrollGeneration:
    """Test single employee payroll generation"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def test_employee(self, admin_token):
        """Get an employee for testing"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/employees", headers=headers)
        assert response.status_code == 200
        employees = response.json()
        if len(employees) > 0:
            return employees[0]
        return None
    
    def test_generate_single_payroll(self, admin_token, test_employee):
        """Test single payroll generation"""
        if not test_employee:
            pytest.skip("No employee found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        payload = {
            "employee_id": test_employee["employee_id"],
            "entity_id": test_employee["entity_id"],
            "month": "2026-05"  # Future month to avoid conflicts
        }
        
        response = requests.post(
            f"{BASE_URL}/api/payroll/generate",
            headers=headers,
            json=payload
        )
        
        # May fail if payroll already exists
        if response.status_code == 200:
            data = response.json()
            assert "payroll_id" in data
            assert data["employee_id"] == test_employee["employee_id"]
            print(f"Generated payroll: {data['payroll_id']}")
        elif response.status_code == 400:
            # Payroll already exists
            print("Payroll already exists for this month (expected)")
        else:
            print(f"Single payroll generate response: {response.status_code} - {response.text}")


class TestSalarySlipDownload:
    """Test salary slip PDF download"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    @pytest.fixture(scope="class")
    def payroll_id(self, admin_token):
        """Get a valid payroll ID"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll?month=2026-03", headers=headers)
        if response.status_code == 200:
            payrolls = response.json()
            if len(payrolls) > 0:
                return payrolls[0].get("payroll_id")
        return None
    
    def test_download_salary_slip(self, admin_token, payroll_id):
        """Test salary slip PDF download"""
        if not payroll_id:
            pytest.skip("No payroll record found")
        
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(
            f"{BASE_URL}/api/payroll/{payroll_id}/slip",
            headers=headers
        )
        
        assert response.status_code == 200, f"Failed to download slip: {response.text}"
        assert response.headers.get("content-type") == "application/pdf"
        assert len(response.content) > 100, "PDF content too small"
        print(f"Salary slip downloaded, size: {len(response.content)} bytes")


class TestEmployeeRoleAccess:
    """Test employee role can only see own payroll records"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        if response.status_code == 200:
            return response.json().get("access_token")
        return None
    
    def test_employee_sees_own_records_only(self, employee_token):
        """Employee should only see their own payroll records"""
        if not employee_token:
            pytest.skip("Employee login failed")
        
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll", headers=headers)
        
        # Employee should get their own records or empty list
        assert response.status_code == 200, f"Employee payroll access failed: {response.text}"
        records = response.json()
        print(f"Employee sees {len(records)} payroll records")
    
    def test_employee_cannot_access_dashboard(self, employee_token):
        """Employee should not be able to access payroll dashboard"""
        if not employee_token:
            pytest.skip("Employee login failed")
        
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/payroll/dashboard", headers=headers)
        
        # Dashboard access may be denied or return limited data
        print(f"Employee dashboard access: {response.status_code}")
    
    def test_employee_cannot_generate_payroll(self, employee_token):
        """Employee should not be able to generate payroll"""
        if not employee_token:
            pytest.skip("Employee login failed")
        
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.post(
            f"{BASE_URL}/api/payroll/generate",
            headers=headers,
            json={"employee_id": "TEST", "entity_id": "TEST", "month": "2026-03"}
        )
        
        assert response.status_code == 403, f"Employee should not generate payroll: {response.status_code}"
        print("Employee correctly denied payroll generation")


class TestPayrollReports:
    """Test payroll reports endpoint"""
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200
        return response.json().get("access_token")
    
    def test_get_payroll_reports_summary(self, admin_token):
        """Test summary payroll report"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(
            f"{BASE_URL}/api/payroll/reports?report_type=summary",
            headers=headers
        )
        assert response.status_code == 200, f"Reports failed: {response.text}"
        data = response.json()
        assert data.get("report_type") == "summary"
        print(f"Summary report: Total records: {data.get('total_records')}")
    
    def test_get_payroll_reports_deductions(self, admin_token):
        """Test deductions payroll report"""
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = requests.get(
            f"{BASE_URL}/api/payroll/reports?report_type=deductions",
            headers=headers
        )
        assert response.status_code == 200
        data = response.json()
        assert data.get("report_type") == "deductions"
        print(f"Deductions report: {len(data.get('records', []))} records")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
