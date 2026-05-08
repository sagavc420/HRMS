"""
Test suite for Recruitment & Onboarding Module
Tests the full recruitment pipeline: HR creates → HOD approves → Principal approves → Onboarding
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
HOD_CREDS = {"email": "hod.cs@sgi.edu", "password": "hod123"}
PRINCIPAL_CREDS = {"email": "principal@sgi.edu", "password": "principal123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}

# Entity ID for SGIEC
ENTITY_ID = "entity_2f2fd8bf"


class TestRecruitmentAuth:
    """Test authentication and role-based access for recruitment endpoints"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
    
    def login(self, creds):
        """Helper to login and get token"""
        res = self.session.post(f"{BASE_URL}/api/auth/login", json=creds)
        if res.status_code == 200:
            token = res.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return token
        return None
    
    def test_hr_can_access_recruitments(self):
        """HR should be able to access recruitment list"""
        token = self.login(HR_CREDS)
        assert token is not None, "HR login failed"
        
        res = self.session.get(f"{BASE_URL}/api/recruitments")
        assert res.status_code == 200, f"HR cannot access recruitments: {res.text}"
        data = res.json()
        assert isinstance(data, list), "Response should be a list"
        print(f"✓ HR can access recruitments - found {len(data)} records")
    
    def test_hr_can_access_recruitment_stats(self):
        """HR should be able to access recruitment stats"""
        token = self.login(HR_CREDS)
        assert token is not None, "HR login failed"
        
        res = self.session.get(f"{BASE_URL}/api/recruitments/stats")
        assert res.status_code == 200, f"HR cannot access stats: {res.text}"
        data = res.json()
        assert "total" in data, "Stats should include total"
        print(f"✓ HR can access recruitment stats - total: {data.get('total')}")
    
    def test_hod_can_access_recruitments(self):
        """HOD should be able to access recruitment list (filtered by department)"""
        token = self.login(HOD_CREDS)
        assert token is not None, "HOD login failed"
        
        res = self.session.get(f"{BASE_URL}/api/recruitments")
        assert res.status_code == 200, f"HOD cannot access recruitments: {res.text}"
        print("✓ HOD can access recruitments")
    
    def test_principal_can_access_recruitments(self):
        """Principal should be able to access recruitment list"""
        token = self.login(PRINCIPAL_CREDS)
        assert token is not None, "Principal login failed"
        
        res = self.session.get(f"{BASE_URL}/api/recruitments")
        assert res.status_code == 200, f"Principal cannot access recruitments: {res.text}"
        print("✓ Principal can access recruitments")
    
    def test_employee_cannot_access_recruitments(self):
        """Employee should NOT be able to access recruitment list"""
        token = self.login(EMPLOYEE_CREDS)
        assert token is not None, "Employee login failed"
        
        res = self.session.get(f"{BASE_URL}/api/recruitments")
        assert res.status_code == 403, f"Employee should get 403, got {res.status_code}"
        print("✓ Employee correctly denied access to recruitments")


class TestRecruitmentCRUD:
    """Test CRUD operations for recruitment requests"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        self.created_recruitment_id = None
    
    def login(self, creds):
        res = self.session.post(f"{BASE_URL}/api/auth/login", json=creds)
        if res.status_code == 200:
            token = res.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return token
        return None
    
    def test_hr_create_recruitment(self):
        """HR can create a new recruitment request"""
        token = self.login(HR_CREDS)
        assert token is not None, "HR login failed"
        
        # Get departments first
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        assert dept_res.status_code == 200, "Failed to get departments"
        depts = dept_res.json()
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        # Create recruitment using query params (as per backend API)
        unique_name = f"TEST_Candidate_{uuid.uuid4().hex[:6]}"
        params = {
            "candidate_name": unique_name,
            "position": "Assistant Professor",
            "department": dept_name,
            "entity_id": ENTITY_ID,
            "email": f"test_{uuid.uuid4().hex[:6]}@example.com",
            "phone": "9876543210",
            "qualifications": "PhD in Computer Science",
            "experience_years": 5,
            "notes": "Test recruitment for automated testing"
        }
        
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        assert res.status_code == 200, f"Failed to create recruitment: {res.text}"
        
        data = res.json()
        assert "recruitment_id" in data, "Response should include recruitment_id"
        assert data["candidate_name"] == unique_name
        assert data["status"] == "Draft", "New recruitment should be in Draft status"
        
        self.created_recruitment_id = data["recruitment_id"]
        print(f"✓ HR created recruitment: {self.created_recruitment_id}")
        
        # Verify by GET
        get_res = self.session.get(f"{BASE_URL}/api/recruitments/{self.created_recruitment_id}")
        assert get_res.status_code == 200, "Failed to get created recruitment"
        fetched = get_res.json()
        assert fetched["candidate_name"] == unique_name
        print(f"✓ Verified recruitment persisted in database")
        
        return self.created_recruitment_id
    
    def test_hr_update_draft_recruitment(self):
        """HR can update a draft recruitment"""
        token = self.login(HR_CREDS)
        assert token is not None
        
        # First create a recruitment
        rec_id = self.test_hr_create_recruitment()
        
        # Update it
        update_params = {"notes": "Updated notes for testing"}
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}", params=update_params)
        assert res.status_code == 200, f"Failed to update recruitment: {res.text}"
        
        # Verify update
        get_res = self.session.get(f"{BASE_URL}/api/recruitments/{rec_id}")
        assert get_res.status_code == 200
        fetched = get_res.json()
        assert fetched["notes"] == "Updated notes for testing"
        print(f"✓ HR updated recruitment notes")
    
    def test_employee_cannot_create_recruitment(self):
        """Employee should NOT be able to create recruitment"""
        token = self.login(EMPLOYEE_CREDS)
        assert token is not None
        
        params = {
            "candidate_name": "Unauthorized Candidate",
            "position": "Test Position",
            "department": "Computer Science",
            "entity_id": ENTITY_ID
        }
        
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        assert res.status_code == 403, f"Employee should get 403, got {res.status_code}"
        print("✓ Employee correctly denied from creating recruitment")


class TestRecruitmentWorkflow:
    """Test the full recruitment approval workflow"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        self.recruitment_id = None
    
    def login(self, creds):
        res = self.session.post(f"{BASE_URL}/api/auth/login", json=creds)
        if res.status_code == 200:
            token = res.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return token
        return None
    
    def create_test_recruitment(self):
        """Helper to create a test recruitment"""
        self.login(HR_CREDS)
        
        # Get a department
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        depts = dept_res.json() if dept_res.status_code == 200 else []
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        unique_name = f"TEST_Workflow_{uuid.uuid4().hex[:6]}"
        params = {
            "candidate_name": unique_name,
            "position": "Lecturer",
            "department": dept_name,
            "entity_id": ENTITY_ID,
            "email": f"workflow_{uuid.uuid4().hex[:6]}@test.com",
            "phone": "9876543210"
        }
        
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        if res.status_code == 200:
            self.recruitment_id = res.json()["recruitment_id"]
            return self.recruitment_id
        return None
    
    def test_full_workflow_draft_to_hod_pending(self):
        """HR submits Draft recruitment for HOD review"""
        rec_id = self.create_test_recruitment()
        assert rec_id is not None, "Failed to create test recruitment"
        
        # Submit for HOD review
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/submit")
        assert res.status_code == 200, f"Failed to submit: {res.text}"
        
        data = res.json()
        assert data.get("status") == "HOD_Pending", f"Expected HOD_Pending, got {data.get('status')}"
        print(f"✓ Recruitment {rec_id} submitted for HOD review")
        
        # Verify status change
        get_res = self.session.get(f"{BASE_URL}/api/recruitments/{rec_id}")
        assert get_res.status_code == 200
        fetched = get_res.json()
        assert fetched["status"] == "HOD_Pending"
        assert len(fetched.get("approval_logs", [])) > 0, "Should have approval log entry"
        print("✓ Status change verified with approval log")
        
        return rec_id
    
    def test_hod_approve_recruitment(self):
        """HOD approves recruitment → moves to Principal_Pending"""
        # Create and submit recruitment
        rec_id = self.test_full_workflow_draft_to_hod_pending()
        
        # Login as HOD
        self.login(HOD_CREDS)
        
        # Approve
        params = {"action": "approve", "comment": "Approved by HOD for testing"}
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/hod-review", params=params)
        assert res.status_code == 200, f"HOD approval failed: {res.text}"
        
        data = res.json()
        assert data.get("status") == "Principal_Pending", f"Expected Principal_Pending, got {data.get('status')}"
        print(f"✓ HOD approved recruitment - now Principal_Pending")
        
        return rec_id
    
    def test_principal_approve_recruitment(self):
        """Principal approves recruitment → generates onboarding token"""
        # Get recruitment through HOD approval
        rec_id = self.test_hod_approve_recruitment()
        
        # Login as Principal
        self.login(PRINCIPAL_CREDS)
        
        # Approve
        params = {"action": "approve", "comment": "Final approval by Principal"}
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/principal-review", params=params)
        assert res.status_code == 200, f"Principal approval failed: {res.text}"
        
        data = res.json()
        assert data.get("status") == "Approved", f"Expected Approved, got {data.get('status')}"
        assert "onboarding_token" in data, "Should generate onboarding token on approval"
        print(f"✓ Principal approved recruitment - onboarding token generated")
        
        return rec_id, data.get("onboarding_token")
    
    def test_hr_send_onboarding_link(self):
        """HR sends onboarding link for approved recruitment"""
        rec_id, _ = self.test_principal_approve_recruitment()
        
        # Login as HR
        self.login(HR_CREDS)
        
        # Send onboarding link
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/send-onboarding")
        assert res.status_code == 200, f"Failed to send onboarding: {res.text}"
        
        data = res.json()
        assert "token" in data, "Should return onboarding token"
        assert "link" in data, "Should return onboarding link"
        print(f"✓ HR sent onboarding link: {data.get('link')}")
        
        # Verify status
        get_res = self.session.get(f"{BASE_URL}/api/recruitments/{rec_id}")
        assert get_res.status_code == 200
        fetched = get_res.json()
        assert fetched["status"] == "Onboarding_Sent"
        print("✓ Recruitment status updated to Onboarding_Sent")
        
        return rec_id, data.get("token")
    
    def test_hod_reject_recruitment(self):
        """HOD can reject a recruitment"""
        rec_id = self.test_full_workflow_draft_to_hod_pending()
        
        # Login as HOD
        self.login(HOD_CREDS)
        
        # Reject
        params = {"action": "reject", "comment": "Not suitable for position"}
        res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/hod-review", params=params)
        assert res.status_code == 200, f"HOD rejection failed: {res.text}"
        
        data = res.json()
        assert data.get("status") == "Rejected"
        print("✓ HOD rejected recruitment")


class TestOnboardingPublicEndpoints:
    """Test public onboarding endpoints (no auth required)"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
    
    def login(self, creds):
        res = self.session.post(f"{BASE_URL}/api/auth/login", json=creds)
        if res.status_code == 200:
            token = res.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return token
        return None
    
    def create_approved_recruitment_with_token(self):
        """Helper to create a fully approved recruitment with onboarding token"""
        # Create recruitment as HR
        self.login(HR_CREDS)
        
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        depts = dept_res.json() if dept_res.status_code == 200 else []
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        unique_name = f"TEST_Onboard_{uuid.uuid4().hex[:6]}"
        params = {
            "candidate_name": unique_name,
            "position": "Assistant Professor",
            "department": dept_name,
            "entity_id": ENTITY_ID,
            "email": f"onboard_{uuid.uuid4().hex[:6]}@test.com",
            "phone": "9876543210"
        }
        
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        if res.status_code != 200:
            return None, None
        rec_id = res.json()["recruitment_id"]
        
        # Submit
        self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/submit")
        
        # HOD approve
        self.login(HOD_CREDS)
        self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/hod-review", params={"action": "approve"})
        
        # Principal approve
        self.login(PRINCIPAL_CREDS)
        principal_res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/principal-review", params={"action": "approve"})
        if principal_res.status_code != 200:
            return rec_id, None
        
        token = principal_res.json().get("onboarding_token")
        
        # HR sends onboarding
        self.login(HR_CREDS)
        send_res = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/send-onboarding")
        if send_res.status_code == 200:
            token = send_res.json().get("token")
        
        return rec_id, token
    
    def test_get_onboarding_info_public(self):
        """Public endpoint should return candidate info without auth"""
        rec_id, token = self.create_approved_recruitment_with_token()
        assert token is not None, "Failed to create recruitment with token"
        
        # Clear auth header to test public access
        self.session.headers.pop("Authorization", None)
        
        res = self.session.get(f"{BASE_URL}/api/onboarding/{token}")
        assert res.status_code == 200, f"Public onboarding info failed: {res.text}"
        
        data = res.json()
        assert "candidate_name" in data
        assert "position" in data
        assert "department" in data
        assert data["status"] in ["Approved", "Onboarding_Sent"]
        print(f"✓ Public onboarding info retrieved for {data['candidate_name']}")
        
        return token
    
    def test_invalid_onboarding_token(self):
        """Invalid token should return 404"""
        res = self.session.get(f"{BASE_URL}/api/onboarding/invalid_token_12345")
        assert res.status_code == 404, f"Expected 404 for invalid token, got {res.status_code}"
        print("✓ Invalid onboarding token correctly returns 404")
    
    def test_submit_onboarding_form(self):
        """Candidate can submit onboarding form and employee account is created"""
        rec_id, token = self.create_approved_recruitment_with_token()
        assert token is not None, "Failed to create recruitment with token"
        
        # Clear auth header
        self.session.headers.pop("Authorization", None)
        
        # Submit onboarding form
        unique_email = f"newemployee_{uuid.uuid4().hex[:6]}@test.com"
        form_data = {
            "first_name": "Test",
            "last_name": "Employee",
            "email": unique_email,
            "phone": "9876543210",
            "date_of_birth": "1990-01-15",
            "gender": "Male",
            "address": "123 Test Street, Test City",
            "emergency_contact": "9876543211",
            "blood_group": "O+",
            "category": "Teaching",
            "appointment_type": "Permanent",
            "highest_qualification": "PhD",
            "experience_years": 5,
            "date_of_joining": "2026-04-01",
            "pan_number": "ABCDE1234F",
            "aadhar_number": "123456789012",
            "bank_account": "1234567890",
            "bank_name": "Test Bank",
            "ifsc_code": "TEST0001234",
            "basic_salary": 50000
        }
        
        res = self.session.post(f"{BASE_URL}/api/onboarding/{token}/submit", json=form_data)
        assert res.status_code == 200, f"Onboarding submission failed: {res.text}"
        
        data = res.json()
        assert "employee_id" in data, "Should return employee_id"
        assert "login_email" in data, "Should return login_email"
        assert "temp_password" in data, "Should return temp_password"
        assert data["login_email"] == unique_email
        print(f"✓ Onboarding completed - Employee ID: {data['employee_id']}")
        print(f"  Login: {data['login_email']} / {data['temp_password']}")
        
        # Verify recruitment status is Completed
        self.login(HR_CREDS)
        get_res = self.session.get(f"{BASE_URL}/api/recruitments/{rec_id}")
        assert get_res.status_code == 200
        fetched = get_res.json()
        assert fetched["status"] == "Completed", f"Expected Completed, got {fetched['status']}"
        print("✓ Recruitment status updated to Completed")
        
        return data
    
    def test_onboarding_missing_required_fields(self):
        """Onboarding submission should fail with missing required fields"""
        rec_id, token = self.create_approved_recruitment_with_token()
        assert token is not None
        
        # Clear auth
        self.session.headers.pop("Authorization", None)
        
        # Submit with missing fields
        incomplete_data = {
            "first_name": "Test",
            "last_name": "Employee"
            # Missing: email, phone, date_of_birth, gender, address
        }
        
        res = self.session.post(f"{BASE_URL}/api/onboarding/{token}/submit", json=incomplete_data)
        assert res.status_code == 400, f"Expected 400 for missing fields, got {res.status_code}"
        print("✓ Onboarding correctly rejects incomplete form")


class TestRecruitmentStateGates:
    """Test state gate validations in recruitment workflow"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
    
    def login(self, creds):
        res = self.session.post(f"{BASE_URL}/api/auth/login", json=creds)
        if res.status_code == 200:
            token = res.json().get("access_token")
            self.session.headers.update({"Authorization": f"Bearer {token}"})
            return token
        return None
    
    def test_cannot_submit_non_draft(self):
        """Cannot submit a recruitment that's not in Draft status"""
        self.login(HR_CREDS)
        
        # Create and submit
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        depts = dept_res.json() if dept_res.status_code == 200 else []
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        params = {
            "candidate_name": f"TEST_StateGate_{uuid.uuid4().hex[:6]}",
            "position": "Test",
            "department": dept_name,
            "entity_id": ENTITY_ID
        }
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        rec_id = res.json()["recruitment_id"]
        
        # Submit once
        self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/submit")
        
        # Try to submit again
        res2 = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/submit")
        assert res2.status_code == 400, f"Should not allow re-submit, got {res2.status_code}"
        print("✓ Cannot submit non-Draft recruitment")
    
    def test_principal_cannot_approve_without_hod(self):
        """Principal cannot approve if HOD hasn't approved first"""
        self.login(HR_CREDS)
        
        # Create recruitment
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        depts = dept_res.json() if dept_res.status_code == 200 else []
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        params = {
            "candidate_name": f"TEST_NoHOD_{uuid.uuid4().hex[:6]}",
            "position": "Test",
            "department": dept_name,
            "entity_id": ENTITY_ID
        }
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        rec_id = res.json()["recruitment_id"]
        
        # Submit
        self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/submit")
        
        # Try Principal approval directly (should fail - status is HOD_Pending)
        self.login(PRINCIPAL_CREDS)
        res2 = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/principal-review", params={"action": "approve"})
        assert res2.status_code == 400, f"Principal should not approve HOD_Pending, got {res2.status_code}"
        print("✓ Principal cannot approve without HOD approval")
    
    def test_cannot_send_onboarding_for_non_approved(self):
        """Cannot send onboarding link for non-Approved recruitment"""
        self.login(HR_CREDS)
        
        # Create recruitment
        dept_res = self.session.get(f"{BASE_URL}/api/departments?entity_id={ENTITY_ID}")
        depts = dept_res.json() if dept_res.status_code == 200 else []
        dept_name = depts[0]["name"] if depts else "Computer Science"
        
        params = {
            "candidate_name": f"TEST_NoOnboard_{uuid.uuid4().hex[:6]}",
            "position": "Test",
            "department": dept_name,
            "entity_id": ENTITY_ID
        }
        res = self.session.post(f"{BASE_URL}/api/recruitments", params=params)
        rec_id = res.json()["recruitment_id"]
        
        # Try to send onboarding for Draft
        res2 = self.session.put(f"{BASE_URL}/api/recruitments/{rec_id}/send-onboarding")
        assert res2.status_code == 400, f"Should not send onboarding for Draft, got {res2.status_code}"
        print("✓ Cannot send onboarding for non-Approved recruitment")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
