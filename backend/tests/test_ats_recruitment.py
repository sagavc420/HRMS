"""
Academic ATS (Applicant Tracking System) and Recruitment/Onboarding Tests
Tests cover:
- ATS Position CRUD
- ATS Candidate CRUD
- ATS Pipeline (advance through stages)
- ATS Reject functionality
- ATS Evaluations (demo lecture scoring)
- Recruitment approval workflow (HR→HOD→Principal)
- Onboarding public endpoints
"""

import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials (verified from seed data)
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
HOD_CREDS = {"email": "hod.cs@sgi.edu", "password": "hod123"}  # HOD Computer Science
PRINCIPAL_CREDS = {"email": "principal@sgi.edu", "password": "principal123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}


class TestAuth:
    """Authentication tests for all user roles"""
    
    def test_hr_login(self):
        """HR user can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        assert response.status_code == 200, f"HR login failed: {response.text}"
        data = response.json()
        assert "access_token" in data, "Missing access_token in response"
        assert data.get("user", {}).get("role") == "hr", "User role should be hr"
        print(f"✓ HR login successful, role: {data['user']['role']}")
    
    def test_hod_login(self):
        """HOD user can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HOD_CREDS)
        assert response.status_code == 200, f"HOD login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") == "hod"
        print(f"✓ HOD login successful, role: {data['user']['role']}")
    
    def test_principal_login(self):
        """Principal user can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
        assert response.status_code == 200, f"Principal login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") == "principal"
        print(f"✓ Principal login successful, role: {data['user']['role']}")
    
    def test_admin_login(self):
        """Super Admin can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        assert response.status_code == 200, f"Admin login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        print(f"✓ Admin login successful, role: {data['user'].get('role')}")


@pytest.fixture
def hr_token():
    """Get HR auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("HR authentication failed")


@pytest.fixture
def hod_token():
    """Get HOD auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=HOD_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("HOD authentication failed")


@pytest.fixture
def principal_token():
    """Get Principal auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("Principal authentication failed")


@pytest.fixture
def admin_token():
    """Get Admin auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("Admin authentication failed")


def auth_headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


class TestATSPositions:
    """ATS Position CRUD tests"""
    
    def test_list_positions(self, hr_token):
        """GET /api/ats/positions - List all positions"""
        response = requests.get(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to list positions: {response.text}"
        positions = response.json()
        assert isinstance(positions, list), "Response should be a list"
        print(f"✓ Listed {len(positions)} positions")
        # Verify seeded positions exist
        if len(positions) > 0:
            pos = positions[0]
            assert "position_id" in pos
            assert "title" in pos
            assert "candidates_count" in pos
            print(f"  First position: {pos.get('title')}, candidates: {pos.get('candidates_count')}")
    
    def test_create_position(self, hr_token):
        """POST /api/ats/positions - Create new position"""
        unique_id = uuid.uuid4().hex[:6]
        payload = {
            "title": f"TEST_Professor_{unique_id}",
            "department": "Computer Science",
            "vacancies": 2,
            "deadline": "2026-06-30",
            "min_experience": 3,
            "description": "Test position for automated testing",
            "requirements": ["UGC NET", "PhD Required"]
        }
        response = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), json=payload)
        assert response.status_code == 200, f"Failed to create position: {response.text}"
        data = response.json()
        assert "position_id" in data, "Missing position_id in response"
        assert data["title"] == payload["title"]
        assert data["vacancies"] == 2
        assert data["status"] == "Open"
        assert "UGC NET" in data.get("requirements", [])
        print(f"✓ Created position: {data['position_id']}")
        return data["position_id"]
    
    def test_update_position(self, hr_token):
        """PUT /api/ats/positions/{id} - Update position"""
        # First create a position
        unique_id = uuid.uuid4().hex[:6]
        create_payload = {"title": f"TEST_Update_{unique_id}", "department": "Physics", "vacancies": 1}
        create_res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), json=create_payload)
        assert create_res.status_code == 200
        position_id = create_res.json()["position_id"]
        
        # Update the position
        update_payload = {"title": f"TEST_Updated_{unique_id}", "vacancies": 3, "status": "Closed"}
        update_res = requests.put(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token), json=update_payload)
        assert update_res.status_code == 200, f"Failed to update: {update_res.text}"
        updated = update_res.json()
        assert updated["title"] == update_payload["title"]
        assert updated["vacancies"] == 3
        assert updated["status"] == "Closed"
        print(f"✓ Updated position: {position_id}")
        
        # Cleanup
        requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
    
    def test_delete_position(self, hr_token):
        """DELETE /api/ats/positions/{id} - Delete position"""
        # Create a position to delete
        unique_id = uuid.uuid4().hex[:6]
        create_res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), 
                                   json={"title": f"TEST_Delete_{unique_id}", "department": "Chemistry", "vacancies": 1})
        assert create_res.status_code == 200
        position_id = create_res.json()["position_id"]
        
        # Delete it
        delete_res = requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
        assert delete_res.status_code == 200, f"Failed to delete: {delete_res.text}"
        
        # Verify it's gone
        get_res = requests.get(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token))
        positions = get_res.json()
        assert not any(p["position_id"] == position_id for p in positions), "Position should be deleted"
        print(f"✓ Deleted position: {position_id}")


class TestATSCandidates:
    """ATS Candidate CRUD tests"""
    
    @pytest.fixture
    def test_position(self, hr_token):
        """Create a test position for candidate tests"""
        unique_id = uuid.uuid4().hex[:6]
        payload = {"title": f"TEST_CandPos_{unique_id}", "department": "Mathematics", "vacancies": 1}
        res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), json=payload)
        assert res.status_code == 200
        position_id = res.json()["position_id"]
        yield position_id
        # Cleanup
        requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
    
    def test_add_candidate(self, hr_token, test_position):
        """POST /api/ats/candidates - Add candidate to position"""
        unique_id = uuid.uuid4().hex[:6]
        payload = {
            "position_id": test_position,
            "name": f"TEST_Candidate_{unique_id}",
            "email": f"test.cand.{unique_id}@example.com",
            "phone": "9876543210",
            "academic_credentials": {
                "highest_qualification": "PhD",
                "phd_status": "Completed",
                "experience_years": 5,
                "publications": 12,
                "certifications": ["UGC NET", "AICTE Approved"],
                "specializations": ["Machine Learning", "NLP"]
            }
        }
        response = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json=payload)
        assert response.status_code == 200, f"Failed to add candidate: {response.text}"
        data = response.json()
        assert "candidate_id" in data
        assert data["name"] == payload["name"]
        assert data["pipeline_stage"] == "Applied"
        assert data["rejected"] == False
        assert data["academic_credentials"]["phd_status"] == "Completed"
        assert "UGC NET" in data["academic_credentials"]["certifications"]
        print(f"✓ Added candidate: {data['candidate_id']}")
        return data["candidate_id"]
    
    def test_list_position_candidates(self, hr_token, test_position):
        """GET /api/ats/positions/{position_id}/candidates - List candidates for position"""
        # Add a candidate first
        unique_id = uuid.uuid4().hex[:6]
        add_res = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json={
            "position_id": test_position,
            "name": f"TEST_ListCand_{unique_id}",
            "email": f"list.cand.{unique_id}@example.com"
        })
        assert add_res.status_code == 200
        
        # List candidates
        response = requests.get(f"{BASE_URL}/api/ats/positions/{test_position}/candidates", headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to list candidates: {response.text}"
        candidates = response.json()
        assert isinstance(candidates, list)
        assert len(candidates) >= 1
        print(f"✓ Listed {len(candidates)} candidates for position")
    
    def test_get_candidate_detail(self, hr_token, test_position):
        """GET /api/ats/candidates/{candidate_id} - Get candidate details"""
        # Add a candidate
        unique_id = uuid.uuid4().hex[:6]
        add_res = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json={
            "position_id": test_position,
            "name": f"TEST_DetailCand_{unique_id}",
            "email": f"detail.cand.{unique_id}@example.com",
            "academic_credentials": {"highest_qualification": "M.Tech", "experience_years": 3}
        })
        assert add_res.status_code == 200
        candidate_id = add_res.json()["candidate_id"]
        
        # Get details
        response = requests.get(f"{BASE_URL}/api/ats/candidates/{candidate_id}", headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to get candidate: {response.text}"
        data = response.json()
        assert data["candidate_id"] == candidate_id
        assert "evaluations" in data  # Should include evaluations array
        assert "stage_history" in data
        print(f"✓ Got candidate detail: {candidate_id}")


class TestATSPipeline:
    """ATS Pipeline advancement tests"""
    
    @pytest.fixture
    def test_candidate(self, hr_token):
        """Create a test position and candidate"""
        unique_id = uuid.uuid4().hex[:6]
        # Create position
        pos_res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), 
                                json={"title": f"TEST_Pipeline_{unique_id}", "department": "Electronics", "vacancies": 1})
        assert pos_res.status_code == 200
        position_id = pos_res.json()["position_id"]
        
        # Create candidate
        cand_res = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json={
            "position_id": position_id,
            "name": f"TEST_PipelineCand_{unique_id}",
            "email": f"pipeline.{unique_id}@example.com"
        })
        assert cand_res.status_code == 200
        candidate_id = cand_res.json()["candidate_id"]
        
        yield {"position_id": position_id, "candidate_id": candidate_id}
        
        # Cleanup
        requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
    
    def test_advance_candidate_through_stages(self, hr_token, test_candidate):
        """PUT /api/ats/candidates/{id}/advance - Advance through all stages"""
        candidate_id = test_candidate["candidate_id"]
        stages = ["Applied", "Screening", "Credential_Review", "Demo_Lecture", "Interview", "Offer", "Hired"]
        
        # Verify initial stage
        get_res = requests.get(f"{BASE_URL}/api/ats/candidates/{candidate_id}", headers=auth_headers(hr_token))
        assert get_res.json()["pipeline_stage"] == "Applied"
        
        # Advance through each stage
        for i in range(len(stages) - 1):
            current_stage = stages[i]
            next_stage = stages[i + 1]
            
            response = requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/advance", headers=auth_headers(hr_token))
            assert response.status_code == 200, f"Failed to advance from {current_stage}: {response.text}"
            data = response.json()
            assert data["new_stage"] == next_stage, f"Expected {next_stage}, got {data['new_stage']}"
            print(f"  ✓ Advanced: {current_stage} → {next_stage}")
        
        # Verify final stage
        final_res = requests.get(f"{BASE_URL}/api/ats/candidates/{candidate_id}", headers=auth_headers(hr_token))
        assert final_res.json()["pipeline_stage"] == "Hired"
        print(f"✓ Candidate advanced through all 7 stages to Hired")
    
    def test_cannot_advance_past_hired(self, hr_token, test_candidate):
        """Cannot advance candidate past Hired stage"""
        candidate_id = test_candidate["candidate_id"]
        
        # Advance to Hired
        for _ in range(6):  # Applied → Hired is 6 advances
            requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/advance", headers=auth_headers(hr_token))
        
        # Try to advance past Hired
        response = requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/advance", headers=auth_headers(hr_token))
        assert response.status_code == 400, "Should not be able to advance past Hired"
        assert "final stage" in response.json().get("detail", "").lower()
        print("✓ Cannot advance past Hired stage")


class TestATSReject:
    """ATS Reject functionality tests"""
    
    @pytest.fixture
    def test_candidate_for_reject(self, hr_token):
        """Create a test candidate for rejection tests"""
        unique_id = uuid.uuid4().hex[:6]
        pos_res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), 
                                json={"title": f"TEST_Reject_{unique_id}", "department": "Civil", "vacancies": 1})
        position_id = pos_res.json()["position_id"]
        
        cand_res = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json={
            "position_id": position_id,
            "name": f"TEST_RejectCand_{unique_id}",
            "email": f"reject.{unique_id}@example.com"
        })
        candidate_id = cand_res.json()["candidate_id"]
        
        yield {"position_id": position_id, "candidate_id": candidate_id}
        
        requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
    
    def test_reject_candidate_with_reason(self, hr_token, test_candidate_for_reject):
        """PUT /api/ats/candidates/{id}/reject - Reject with reason"""
        candidate_id = test_candidate_for_reject["candidate_id"]
        reason = "Does not meet minimum qualifications"
        
        response = requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/reject?reason={reason}", 
                               headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to reject: {response.text}"
        
        # Verify rejection
        get_res = requests.get(f"{BASE_URL}/api/ats/candidates/{candidate_id}", headers=auth_headers(hr_token))
        data = get_res.json()
        assert data["rejected"] == True
        assert data["reject_reason"] == reason
        # Check stage history includes rejection
        assert any(h.get("stage") == "Rejected" for h in data.get("stage_history", []))
        print(f"✓ Rejected candidate with reason: {reason}")
    
    def test_cannot_advance_rejected_candidate(self, hr_token, test_candidate_for_reject):
        """Cannot advance a rejected candidate"""
        candidate_id = test_candidate_for_reject["candidate_id"]
        
        # Reject first
        requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/reject?reason=Test", headers=auth_headers(hr_token))
        
        # Try to advance
        response = requests.put(f"{BASE_URL}/api/ats/candidates/{candidate_id}/advance", headers=auth_headers(hr_token))
        assert response.status_code == 400, "Should not be able to advance rejected candidate"
        assert "rejected" in response.json().get("detail", "").lower()
        print("✓ Cannot advance rejected candidate")


class TestATSEvaluations:
    """ATS Demo Lecture Evaluation tests"""
    
    @pytest.fixture
    def test_candidate_for_eval(self, hr_token):
        """Create a test candidate for evaluation tests"""
        unique_id = uuid.uuid4().hex[:6]
        pos_res = requests.post(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token), 
                                json={"title": f"TEST_Eval_{unique_id}", "department": "Mechanical", "vacancies": 1})
        position_id = pos_res.json()["position_id"]
        
        cand_res = requests.post(f"{BASE_URL}/api/ats/candidates", headers=auth_headers(hr_token), json={
            "position_id": position_id,
            "name": f"TEST_EvalCand_{unique_id}",
            "email": f"eval.{unique_id}@example.com"
        })
        candidate_id = cand_res.json()["candidate_id"]
        
        yield {"position_id": position_id, "candidate_id": candidate_id}
        
        requests.delete(f"{BASE_URL}/api/ats/positions/{position_id}", headers=auth_headers(hr_token))
    
    def test_add_evaluation(self, hr_token, test_candidate_for_eval):
        """POST /api/ats/evaluations - Add demo lecture evaluation"""
        candidate_id = test_candidate_for_eval["candidate_id"]
        payload = {
            "candidate_id": candidate_id,
            "scores": {
                "topic_knowledge": 4,
                "presentation": 5,
                "interaction": 3,
                "pedagogy": 4,
                "overall": 4
            },
            "comments": "Excellent presentation skills, needs improvement in student interaction"
        }
        
        response = requests.post(f"{BASE_URL}/api/ats/evaluations", headers=auth_headers(hr_token), json=payload)
        assert response.status_code == 200, f"Failed to add evaluation: {response.text}"
        data = response.json()
        assert "evaluation_id" in data
        assert data["scores"]["topic_knowledge"] == 4
        assert data["scores"]["overall"] == 4
        assert data["comments"] == payload["comments"]
        print(f"✓ Added evaluation: {data['evaluation_id']}")
        return data["evaluation_id"]
    
    def test_get_evaluations(self, hr_token, test_candidate_for_eval):
        """GET /api/ats/evaluations/{candidate_id} - Get evaluations"""
        candidate_id = test_candidate_for_eval["candidate_id"]
        
        # Add an evaluation first
        requests.post(f"{BASE_URL}/api/ats/evaluations", headers=auth_headers(hr_token), json={
            "candidate_id": candidate_id,
            "scores": {"topic_knowledge": 3, "presentation": 3, "interaction": 3, "pedagogy": 3, "overall": 3},
            "comments": "Test evaluation"
        })
        
        # Get evaluations
        response = requests.get(f"{BASE_URL}/api/ats/evaluations/{candidate_id}", headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to get evaluations: {response.text}"
        evals = response.json()
        assert isinstance(evals, list)
        assert len(evals) >= 1
        assert "scores" in evals[0]
        assert "evaluator_name" in evals[0]
        print(f"✓ Got {len(evals)} evaluations for candidate")


class TestRecruitmentApprovalFlow:
    """Recruitment approval workflow tests (HR→HOD→Principal)"""
    
    @pytest.fixture
    def test_recruitment(self, hr_token):
        """Create a test recruitment request"""
        unique_id = uuid.uuid4().hex[:6]
        # Get entity_id from HR user
        me_res = requests.get(f"{BASE_URL}/api/auth/me", headers=auth_headers(hr_token))
        entity_id = me_res.json().get("entity_id", "")
        
        params = {
            "candidate_name": f"TEST_Recruit_{unique_id}",
            "position": "Assistant Professor",
            "department": "Computer Science",
            "entity_id": entity_id,
            "email": f"recruit.{unique_id}@example.com",
            "phone": "9876543210",
            "qualifications": "PhD in Computer Science",
            "experience_years": 5,
            "notes": "Test recruitment for automated testing"
        }
        
        response = requests.post(f"{BASE_URL}/api/recruitments", headers=auth_headers(hr_token), params=params)
        assert response.status_code == 200, f"Failed to create recruitment: {response.text}"
        recruitment_id = response.json()["recruitment_id"]
        
        yield recruitment_id
        
        # No cleanup needed - recruitment records persist
    
    def test_create_recruitment_draft(self, hr_token):
        """POST /api/recruitments - Create draft recruitment"""
        unique_id = uuid.uuid4().hex[:6]
        me_res = requests.get(f"{BASE_URL}/api/auth/me", headers=auth_headers(hr_token))
        entity_id = me_res.json().get("entity_id", "")
        
        params = {
            "candidate_name": f"TEST_Draft_{unique_id}",
            "position": "Lab Technician",
            "department": "Physics",
            "entity_id": entity_id
        }
        
        response = requests.post(f"{BASE_URL}/api/recruitments", headers=auth_headers(hr_token), params=params)
        assert response.status_code == 200, f"Failed: {response.text}"
        data = response.json()
        assert data["status"] == "Draft"
        assert "recruitment_id" in data
        print(f"✓ Created draft recruitment: {data['recruitment_id']}")
    
    def test_submit_recruitment_to_hod(self, hr_token, test_recruitment):
        """PUT /api/recruitments/{id}/submit - Submit to HOD"""
        response = requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/submit", headers=auth_headers(hr_token))
        assert response.status_code == 200, f"Failed to submit: {response.text}"
        data = response.json()
        assert data["status"] == "HOD_Pending"
        print(f"✓ Submitted recruitment to HOD: {test_recruitment}")
    
    def test_hod_approve_recruitment(self, hr_token, hod_token, test_recruitment):
        """PUT /api/recruitments/{id}/hod-review - HOD approves"""
        # First submit to HOD
        requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/submit", headers=auth_headers(hr_token))
        
        # HOD approves
        response = requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/hod-review?action=approve&comment=Approved by HOD", 
                               headers=auth_headers(hod_token))
        assert response.status_code == 200, f"HOD approval failed: {response.text}"
        data = response.json()
        assert data["status"] == "Principal_Pending"
        print(f"✓ HOD approved, status: Principal_Pending")
    
    def test_principal_approve_generates_token(self, hr_token, hod_token, principal_token, test_recruitment):
        """PUT /api/recruitments/{id}/principal-review - Principal approves and generates onboarding token"""
        # Submit to HOD
        requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/submit", headers=auth_headers(hr_token))
        
        # HOD approves
        requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/hod-review?action=approve", headers=auth_headers(hod_token))
        
        # Principal approves
        response = requests.put(f"{BASE_URL}/api/recruitments/{test_recruitment}/principal-review?action=approve&comment=Final approval", 
                               headers=auth_headers(principal_token))
        assert response.status_code == 200, f"Principal approval failed: {response.text}"
        data = response.json()
        assert data["status"] == "Approved"
        assert "onboarding_token" in data, "Should generate onboarding token"
        print(f"✓ Principal approved, onboarding_token generated: {data['onboarding_token'][:10]}...")
        return data["onboarding_token"]
    
    def test_hod_reject_recruitment(self, hr_token, hod_token):
        """HOD can reject recruitment"""
        unique_id = uuid.uuid4().hex[:6]
        me_res = requests.get(f"{BASE_URL}/api/auth/me", headers=auth_headers(hr_token))
        entity_id = me_res.json().get("entity_id", "")
        
        # Create and submit
        create_res = requests.post(f"{BASE_URL}/api/recruitments", headers=auth_headers(hr_token), params={
            "candidate_name": f"TEST_Reject_{unique_id}",
            "position": "Clerk",
            "department": "Computer Science",
            "entity_id": entity_id
        })
        recruitment_id = create_res.json()["recruitment_id"]
        requests.put(f"{BASE_URL}/api/recruitments/{recruitment_id}/submit", headers=auth_headers(hr_token))
        
        # HOD rejects
        response = requests.put(f"{BASE_URL}/api/recruitments/{recruitment_id}/hod-review?action=reject&comment=Not suitable", 
                               headers=auth_headers(hod_token))
        assert response.status_code == 200
        assert response.json()["status"] == "Rejected"
        print("✓ HOD rejected recruitment")


class TestOnboarding:
    """Onboarding public endpoint tests"""
    
    @pytest.fixture
    def approved_recruitment_with_token(self, hr_token, hod_token, principal_token):
        """Create a fully approved recruitment with onboarding token"""
        unique_id = uuid.uuid4().hex[:6]
        me_res = requests.get(f"{BASE_URL}/api/auth/me", headers=auth_headers(hr_token))
        entity_id = me_res.json().get("entity_id", "")
        
        # Create recruitment
        create_res = requests.post(f"{BASE_URL}/api/recruitments", headers=auth_headers(hr_token), params={
            "candidate_name": f"TEST_Onboard_{unique_id}",
            "position": "Assistant Professor",
            "department": "Computer Science",
            "entity_id": entity_id,
            "email": f"onboard.{unique_id}@example.com"
        })
        recruitment_id = create_res.json()["recruitment_id"]
        
        # Submit → HOD approve → Principal approve
        requests.put(f"{BASE_URL}/api/recruitments/{recruitment_id}/submit", headers=auth_headers(hr_token))
        requests.put(f"{BASE_URL}/api/recruitments/{recruitment_id}/hod-review?action=approve", headers=auth_headers(hod_token))
        principal_res = requests.put(f"{BASE_URL}/api/recruitments/{recruitment_id}/principal-review?action=approve", 
                                     headers=auth_headers(principal_token))
        
        token = principal_res.json().get("onboarding_token")
        yield {"recruitment_id": recruitment_id, "token": token, "unique_id": unique_id}
    
    def test_get_onboarding_info(self, approved_recruitment_with_token):
        """GET /api/onboarding/{token} - Get recruitment info (public)"""
        token = approved_recruitment_with_token["token"]
        
        # No auth required for this endpoint
        response = requests.get(f"{BASE_URL}/api/onboarding/{token}")
        assert response.status_code == 200, f"Failed to get onboarding info: {response.text}"
        data = response.json()
        assert "candidate_name" in data
        assert "position" in data
        assert "department" in data
        assert data["status"] in ["Approved", "Onboarding_Sent"]
        print(f"✓ Got onboarding info for: {data['candidate_name']}")
    
    def test_invalid_onboarding_token(self):
        """GET /api/onboarding/{token} - Invalid token returns 404"""
        response = requests.get(f"{BASE_URL}/api/onboarding/invalid_token_12345")
        assert response.status_code == 404
        print("✓ Invalid token returns 404")
    
    def test_submit_onboarding_form(self, approved_recruitment_with_token):
        """POST /api/onboarding/{token}/submit - Submit form creates employee"""
        token = approved_recruitment_with_token["token"]
        unique_id = approved_recruitment_with_token["unique_id"]
        
        payload = {
            "first_name": "Test",
            "last_name": f"Employee_{unique_id}",
            "email": f"new.employee.{unique_id}@example.com",
            "phone": "9876543210",
            "date_of_birth": "1990-05-15",
            "gender": "Male",
            "address": "123 Test Street, Test City",
            "date_of_joining": "2026-02-01",
            "highest_qualification": "PhD",
            "experience_years": 5,
            "category": "Teaching",
            "appointment_type": "Permanent",
            "basic_salary": 75000,
            "emergency_contact": "9876543211",
            "blood_group": "O+",
            "pan_number": "ABCDE1234F",
            "aadhar_number": "123456789012",
            "bank_account": "1234567890",
            "bank_name": "Test Bank",
            "ifsc_code": "TEST0001234"
        }
        
        response = requests.post(f"{BASE_URL}/api/onboarding/{token}/submit", json=payload)
        assert response.status_code == 200, f"Failed to submit onboarding: {response.text}"
        data = response.json()
        assert "employee_id" in data, "Should create employee record"
        assert "login_email" in data
        assert "temp_password" in data
        print(f"✓ Onboarding complete, employee created: {data['employee_id']}")
        print(f"  Login: {data['login_email']}, Temp password: {data['temp_password']}")
    
    def test_onboarding_missing_fields(self, approved_recruitment_with_token):
        """POST /api/onboarding/{token}/submit - Missing fields returns 400"""
        token = approved_recruitment_with_token["token"]
        
        # Missing required fields
        payload = {"first_name": "Test"}
        response = requests.post(f"{BASE_URL}/api/onboarding/{token}/submit", json=payload)
        assert response.status_code == 400
        assert "Missing fields" in response.json().get("detail", "")
        print("✓ Missing fields returns 400 with field list")


class TestSeededData:
    """Verify seeded ATS data exists"""
    
    def test_seeded_positions_exist(self, hr_token):
        """Verify seeded positions are present"""
        response = requests.get(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token))
        assert response.status_code == 200
        positions = response.json()
        
        # Check for expected seeded positions
        titles = [p["title"] for p in positions]
        print(f"Found {len(positions)} positions: {titles[:5]}...")
        
        # At least some positions should exist
        assert len(positions) >= 1, "Should have at least 1 seeded position"
        print(f"✓ Found {len(positions)} seeded positions")
    
    def test_seeded_candidates_exist(self, hr_token):
        """Verify seeded candidates exist for positions"""
        # Get positions
        pos_res = requests.get(f"{BASE_URL}/api/ats/positions", headers=auth_headers(hr_token))
        positions = pos_res.json()
        
        # Find position with candidates
        for pos in positions:
            if pos.get("candidates_count", 0) > 0:
                cand_res = requests.get(f"{BASE_URL}/api/ats/positions/{pos['position_id']}/candidates", 
                                       headers=auth_headers(hr_token))
                candidates = cand_res.json()
                print(f"✓ Position '{pos['title']}' has {len(candidates)} candidates")
                assert len(candidates) > 0
                return
        
        print("Note: No positions with seeded candidates found")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
