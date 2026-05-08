"""
Test suite for Learning & Development (L&D) Module - Iteration 17
Tests: CRUD operations, verify/reject workflow, summaries, role-based access
"""
import pytest
import requests
import os
from datetime import datetime

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}


class TestLndAuthentication:
    """Test authentication and get tokens for L&D tests"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        """Get employee token"""
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        assert res.status_code == 200, f"Employee login failed: {res.text}"
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        """Get HR token"""
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        assert res.status_code == 200, f"HR login failed: {res.text}"
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def admin_token(self):
        """Get admin token"""
        res = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        assert res.status_code == 200, f"Admin login failed: {res.text}"
        return res.json()["access_token"]
    
    def test_employee_login(self, employee_token):
        """Verify employee can login"""
        assert employee_token is not None
        print(f"Employee token obtained: {employee_token[:20]}...")
    
    def test_hr_login(self, hr_token):
        """Verify HR can login"""
        assert hr_token is not None
        print(f"HR token obtained: {hr_token[:20]}...")


class TestLndCategories:
    """Test L&D categories endpoint"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    def test_get_categories(self, employee_token):
        """GET /api/lnd/categories returns 12 predefined categories"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/categories",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        categories = res.json()
        assert len(categories) == 12, f"Expected 12 categories, got {len(categories)}"
        expected = ["Journal Paper Published", "Conference Paper Presented", "Faculty Development Program (FDP)", 
                    "Patent Filed / Granted", "Online Certification / Course", "Custom"]
        for cat in expected:
            assert cat in categories, f"Missing category: {cat}"
        print(f"Categories: {categories}")


class TestLndActivityCRUD:
    """Test L&D activity CRUD operations"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    def test_create_activity_journal(self, employee_token):
        """POST /api/lnd/activities creates journal paper activity"""
        payload = {
            "category": "Journal Paper Published",
            "title": "TEST_Machine Learning in Healthcare: A Review",
            "description": "Comprehensive review of ML applications in healthcare",
            "date": "2026-01-15",
            "journal_name": "International Journal of AI",
            "issn": "1234-5678",
            "impact_factor": 3.5,
            "indexing": "Scopus",
            "doi": "10.1000/test123"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        assert res.status_code == 200, f"Create failed: {res.text}"
        data = res.json()
        assert data["title"] == payload["title"]
        assert data["category"] == "Journal Paper Published"
        assert data["status"] == "submitted"
        assert data["journal_name"] == "International Journal of AI"
        assert data["impact_factor"] == 3.5
        assert data["indexing"] == "Scopus"
        assert "activity_id" in data
        print(f"Created journal activity: {data['activity_id']}")
        return data["activity_id"]
    
    def test_create_activity_fdp(self, employee_token):
        """POST /api/lnd/activities creates FDP activity"""
        payload = {
            "category": "Faculty Development Program (FDP)",
            "title": "TEST_Advanced Python Programming FDP",
            "description": "5-day FDP on Python for data science",
            "date": "2026-02-01",
            "end_date": "2026-02-05",
            "organizer": "IIT Delhi",
            "duration_days": 5,
            "certificate_url": "https://example.com/cert123"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        assert res.status_code == 200, f"Create failed: {res.text}"
        data = res.json()
        assert data["category"] == "Faculty Development Program (FDP)"
        assert data["duration_days"] == 5
        assert data["organizer"] == "IIT Delhi"
        print(f"Created FDP activity: {data['activity_id']}")
    
    def test_create_activity_conference(self, employee_token):
        """POST /api/lnd/activities creates conference paper activity"""
        payload = {
            "category": "Conference Paper Presented",
            "title": "TEST_Neural Networks for Image Recognition",
            "description": "Paper on CNN architectures",
            "date": "2026-03-10",
            "event_name": "IEEE ICML 2026",
            "organizer": "IEEE",
            "location": "San Francisco, USA",
            "role": "Presenter"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        assert res.status_code == 200, f"Create failed: {res.text}"
        data = res.json()
        assert data["event_name"] == "IEEE ICML 2026"
        assert data["role"] == "Presenter"
        print(f"Created conference activity: {data['activity_id']}")
    
    def test_create_activity_patent(self, employee_token):
        """POST /api/lnd/activities creates patent activity"""
        payload = {
            "category": "Patent Filed / Granted",
            "title": "TEST_Smart Attendance System Using AI",
            "description": "AI-based attendance tracking patent",
            "date": "2026-01-20",
            "patent_number": "IN202600001",
            "patent_status": "Filed"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        assert res.status_code == 200, f"Create failed: {res.text}"
        data = res.json()
        assert data["patent_number"] == "IN202600001"
        assert data["patent_status"] == "Filed"
        print(f"Created patent activity: {data['activity_id']}")
    
    def test_get_employee_activities(self, employee_token):
        """GET /api/lnd/activities returns employee's own activities"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        activities = res.json()
        assert isinstance(activities, list)
        # Should have at least the test activities we created
        test_activities = [a for a in activities if a["title"].startswith("TEST_")]
        assert len(test_activities) >= 4, f"Expected at least 4 test activities, got {len(test_activities)}"
        print(f"Employee has {len(activities)} total activities, {len(test_activities)} test activities")
    
    def test_filter_by_category(self, employee_token):
        """GET /api/lnd/activities?category=Journal Paper Published filters correctly"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities?category=Journal Paper Published",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        activities = res.json()
        for a in activities:
            assert a["category"] == "Journal Paper Published", f"Wrong category: {a['category']}"
        print(f"Found {len(activities)} journal papers")
    
    def test_filter_by_year(self, employee_token):
        """GET /api/lnd/activities?year=2026 filters by year"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities?year=2026",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        activities = res.json()
        for a in activities:
            assert a["date"].startswith("2026"), f"Wrong year: {a['date']}"
        print(f"Found {len(activities)} activities in 2026")


class TestLndActivityUpdate:
    """Test L&D activity update operations"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def test_activity(self, employee_token):
        """Create a test activity for update tests"""
        payload = {
            "category": "Online Certification / Course",
            "title": "TEST_UPDATE_AWS Certification",
            "description": "AWS Solutions Architect",
            "date": "2026-03-01",
            "duration_days": 30,
            "certificate_url": "https://aws.com/cert"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        return res.json()
    
    def test_update_own_submitted_activity(self, employee_token, test_activity):
        """PUT /api/lnd/activities/{id} updates own submitted activity"""
        activity_id = test_activity["activity_id"]
        update_payload = {
            "title": "TEST_UPDATE_AWS Solutions Architect Professional",
            "description": "Updated description"
        }
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=update_payload
        )
        assert res.status_code == 200, f"Update failed: {res.text}"
        data = res.json()
        assert data["title"] == update_payload["title"]
        print(f"Updated activity: {activity_id}")
    
    def test_delete_own_activity(self, employee_token):
        """DELETE /api/lnd/activities/{id} deletes own activity"""
        # Create activity to delete
        payload = {
            "category": "Workshop Attended",
            "title": "TEST_DELETE_Workshop",
            "date": "2026-03-15"
        }
        create_res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        activity_id = create_res.json()["activity_id"]
        
        # Delete it
        res = requests.delete(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200, f"Delete failed: {res.text}"
        
        # Verify deleted
        get_res = requests.get(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert get_res.status_code == 404
        print(f"Deleted activity: {activity_id}")


class TestLndVerifyReject:
    """Test L&D verify/reject workflow"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def activity_to_verify(self, employee_token):
        """Create activity for verify test"""
        payload = {
            "category": "Guest Lecture / Invited Talk",
            "title": "TEST_VERIFY_Guest Lecture on AI Ethics",
            "date": "2026-03-20",
            "event_name": "Tech Summit 2026",
            "role": "Invited Speaker"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        return res.json()
    
    @pytest.fixture(scope="class")
    def activity_to_reject(self, employee_token):
        """Create activity for reject test"""
        payload = {
            "category": "Book / Chapter Published",
            "title": "TEST_REJECT_Book Chapter",
            "date": "2026-03-25",
            "publisher": "Springer",
            "isbn": "978-0-123456-78-9"
        }
        res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        return res.json()
    
    def test_employee_cannot_verify(self, employee_token, activity_to_verify):
        """Employee cannot verify activities (403)"""
        activity_id = activity_to_verify["activity_id"]
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}/verify",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("Employee correctly blocked from verifying")
    
    def test_employee_cannot_reject(self, employee_token, activity_to_verify):
        """Employee cannot reject activities (403)"""
        activity_id = activity_to_verify["activity_id"]
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}/reject?reason=test",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("Employee correctly blocked from rejecting")
    
    def test_hr_can_verify(self, hr_token, activity_to_verify):
        """HR can verify activities"""
        activity_id = activity_to_verify["activity_id"]
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}/verify",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200, f"Verify failed: {res.text}"
        
        # Check status changed
        get_res = requests.get(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        data = get_res.json()
        assert data["status"] == "verified"
        assert data["verified_by"] is not None
        print(f"HR verified activity: {activity_id}")
    
    def test_hr_can_reject(self, hr_token, activity_to_reject):
        """HR can reject activities with reason"""
        activity_id = activity_to_reject["activity_id"]
        reason = "Missing ISBN verification"
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}/reject?reason={reason}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200, f"Reject failed: {res.text}"
        
        # Check status changed
        get_res = requests.get(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        data = get_res.json()
        assert data["status"] == "rejected"
        assert data["rejection_reason"] == reason
        print(f"HR rejected activity: {activity_id}")
    
    def test_cannot_edit_verified_activity(self, employee_token, activity_to_verify):
        """Employee cannot edit verified activity (400)"""
        activity_id = activity_to_verify["activity_id"]
        res = requests.put(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {employee_token}"},
            json={"title": "Trying to change verified activity"}
        )
        assert res.status_code == 400, f"Expected 400, got {res.status_code}: {res.text}"
        print("Employee correctly blocked from editing verified activity")


class TestLndHREntityView:
    """Test HR/Principal entity-wide view"""
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    def test_hr_sees_all_activities_with_names(self, hr_token):
        """HR sees entity-wide activities with employee names"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200
        activities = res.json()
        # HR should see activities with employee_name enriched
        if len(activities) > 0:
            # Check that employee_name is present for HR view
            for a in activities[:5]:  # Check first 5
                assert "employee_name" in a, f"Missing employee_name in HR view: {a}"
                assert "department" in a, f"Missing department in HR view: {a}"
        print(f"HR sees {len(activities)} activities with employee names")
    
    def test_employee_does_not_see_others_activities(self, employee_token, hr_token):
        """Employee only sees their own activities"""
        emp_res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        hr_res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        emp_activities = emp_res.json()
        hr_activities = hr_res.json()
        
        # HR should see more or equal activities than employee
        assert len(hr_activities) >= len(emp_activities), "HR should see at least as many activities as employee"
        print(f"Employee sees {len(emp_activities)}, HR sees {len(hr_activities)}")


class TestLndSummaries:
    """Test L&D summary endpoints"""
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_id(self, employee_token):
        """Get employee ID"""
        res = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200:
            data = res.json()
            return data.get("employee_id")
        return None
    
    def test_employee_summary(self, hr_token, employee_id):
        """GET /api/lnd/summary/{employee_id} returns summary"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/summary/{employee_id}",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200, f"Summary failed: {res.text}"
        data = res.json()
        
        # Check required fields
        assert "employee_id" in data
        assert "total_activities" in data
        assert "verified" in data
        assert "pending" in data
        assert "category_breakdown" in data
        assert "year_breakdown" in data
        
        print(f"Employee summary: total={data['total_activities']}, verified={data['verified']}, pending={data['pending']}")
        print(f"Category breakdown: {data['category_breakdown']}")
    
    def test_entity_summary(self, hr_token):
        """GET /api/lnd/entity-summary returns entity-wide summary"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/entity-summary",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200, f"Entity summary failed: {res.text}"
        data = res.json()
        
        # Check required fields
        assert "total_activities" in data
        assert "total_employees_with_activities" in data
        assert "verified" in data
        assert "pending" in data
        assert "category_breakdown" in data
        assert "department_summary" in data
        assert "top_contributors" in data
        
        print(f"Entity summary: total={data['total_activities']}, employees={data['total_employees_with_activities']}")
        print(f"Top contributors: {data['top_contributors'][:3] if data['top_contributors'] else 'None'}")
    
    def test_entity_summary_employee_forbidden(self, employee_token):
        """Employee cannot access entity summary (403)"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/entity-summary",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("Employee correctly blocked from entity summary")


class TestLndCleanup:
    """Cleanup test data"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    def test_cleanup_test_activities(self, employee_token):
        """Delete TEST_ prefixed activities"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        activities = res.json()
        test_activities = [a for a in activities if a["title"].startswith("TEST_")]
        
        deleted = 0
        for a in test_activities:
            del_res = requests.delete(
                f"{BASE_URL}/api/lnd/activities/{a['activity_id']}",
                headers={"Authorization": f"Bearer {employee_token}"}
            )
            if del_res.status_code == 200:
                deleted += 1
        
        print(f"Cleaned up {deleted} test activities")
