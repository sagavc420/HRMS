"""
Test User Manual Feature - PDF Download Endpoints
Tests all 4 role-specific PDF downloads: employee, hr, admin, finance
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

class TestUserManualPDFDownload:
    """Test PDF download endpoints for all roles"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        """Setup: Login as super_admin to get auth token"""
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        
        # Login as super_admin
        login_response = self.session.post(f"{BASE_URL}/api/auth/login", json={
            "email": "admin@sgi.edu",
            "password": "admin123"
        })
        assert login_response.status_code == 200, f"Login failed: {login_response.text}"
        data = login_response.json()
        self.token = data.get("access_token") or data.get("token")
        assert self.token, f"No token received. Response: {data}"
        self.session.headers.update({"Authorization": f"Bearer {self.token}"})
    
    def test_download_employee_manual_pdf(self):
        """Test GET /api/user-manual/download?role=employee returns valid PDF"""
        response = self.session.get(f"{BASE_URL}/api/user-manual/download?role=employee")
        
        # Status code check
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        # Content-Type check
        content_type = response.headers.get('Content-Type', '')
        assert 'application/pdf' in content_type, f"Expected PDF content-type, got: {content_type}"
        
        # Content-Disposition check
        content_disp = response.headers.get('Content-Disposition', '')
        assert 'SGI_HRMS_Manual_employee.pdf' in content_disp, f"Expected employee filename, got: {content_disp}"
        
        # Non-zero size check
        content_length = len(response.content)
        assert content_length > 1000, f"PDF too small ({content_length} bytes), expected > 1000"
        print(f"Employee manual PDF: {content_length} bytes")
    
    def test_download_hr_manual_pdf(self):
        """Test GET /api/user-manual/download?role=hr returns valid PDF"""
        response = self.session.get(f"{BASE_URL}/api/user-manual/download?role=hr")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        content_type = response.headers.get('Content-Type', '')
        assert 'application/pdf' in content_type, f"Expected PDF content-type, got: {content_type}"
        
        content_disp = response.headers.get('Content-Disposition', '')
        assert 'SGI_HRMS_Manual_hr.pdf' in content_disp, f"Expected hr filename, got: {content_disp}"
        
        content_length = len(response.content)
        assert content_length > 1000, f"PDF too small ({content_length} bytes), expected > 1000"
        print(f"HR manual PDF: {content_length} bytes")
    
    def test_download_admin_manual_pdf(self):
        """Test GET /api/user-manual/download?role=admin returns valid PDF"""
        response = self.session.get(f"{BASE_URL}/api/user-manual/download?role=admin")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        content_type = response.headers.get('Content-Type', '')
        assert 'application/pdf' in content_type, f"Expected PDF content-type, got: {content_type}"
        
        content_disp = response.headers.get('Content-Disposition', '')
        assert 'SGI_HRMS_Manual_admin.pdf' in content_disp, f"Expected admin filename, got: {content_disp}"
        
        content_length = len(response.content)
        assert content_length > 1000, f"PDF too small ({content_length} bytes), expected > 1000"
        print(f"Admin manual PDF: {content_length} bytes")
    
    def test_download_finance_manual_pdf(self):
        """Test GET /api/user-manual/download?role=finance returns valid PDF"""
        response = self.session.get(f"{BASE_URL}/api/user-manual/download?role=finance")
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        
        content_type = response.headers.get('Content-Type', '')
        assert 'application/pdf' in content_type, f"Expected PDF content-type, got: {content_type}"
        
        content_disp = response.headers.get('Content-Disposition', '')
        assert 'SGI_HRMS_Manual_finance.pdf' in content_disp, f"Expected finance filename, got: {content_disp}"
        
        content_length = len(response.content)
        assert content_length > 1000, f"PDF too small ({content_length} bytes), expected > 1000"
        print(f"Finance manual PDF: {content_length} bytes")
    
    def test_invalid_role_returns_400(self):
        """Test GET /api/user-manual/download?role=invalid returns 400"""
        response = self.session.get(f"{BASE_URL}/api/user-manual/download?role=invalid_role")
        
        assert response.status_code == 400, f"Expected 400 for invalid role, got {response.status_code}"
        data = response.json()
        assert 'detail' in data, "Expected error detail in response"
        print(f"Invalid role error: {data.get('detail')}")
    
    def test_unauthenticated_request_fails(self):
        """Test that unauthenticated requests fail"""
        # Create new session without auth
        unauth_session = requests.Session()
        response = unauth_session.get(f"{BASE_URL}/api/user-manual/download?role=employee")
        
        # Should return 401 or 403
        assert response.status_code in [401, 403], f"Expected 401/403 for unauth, got {response.status_code}"
        print(f"Unauthenticated request correctly rejected with {response.status_code}")


class TestUserManualEmployeeAccess:
    """Test that employee role can access the manual endpoint"""
    
    def test_employee_can_download_manual(self):
        """Test employee user can download their manual"""
        session = requests.Session()
        session.headers.update({"Content-Type": "application/json"})
        
        # Login as employee
        login_response = session.post(f"{BASE_URL}/api/auth/login", json={
            "email": "kurhadeishwar123@gmail.com",
            "password": "ishwC0A4"
        })
        assert login_response.status_code == 200, f"Employee login failed: {login_response.text}"
        
        data = login_response.json()
        token = data.get("access_token") or data.get("token")
        assert token, f"No token received. Response: {data}"
        session.headers.update({"Authorization": f"Bearer {token}"})
        
        # Download employee manual
        response = session.get(f"{BASE_URL}/api/user-manual/download?role=employee")
        assert response.status_code == 200, f"Employee manual download failed: {response.status_code}"
        
        content_length = len(response.content)
        assert content_length > 1000, f"PDF too small ({content_length} bytes)"
        print(f"Employee user downloaded manual: {content_length} bytes")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
