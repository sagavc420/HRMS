"""
Test suite for UGC API Score Tracking Module - Iteration 22
Tests: UGC score calculation, category caps, sub-caps, AICTE regression
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
PRINCIPAL_CREDS = {"email": "principal@sgi.edu", "password": "principal123"}


class TestUGCScoreEndpoint:
    """Test UGC API Score endpoint"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        assert res.status_code == 200, f"Employee login failed: {res.text}"
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        assert res.status_code == 200, f"HR login failed: {res.text}"
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def principal_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
        assert res.status_code == 200, f"Principal login failed: {res.text}"
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_id(self, employee_token):
        """Get employee ID from attendance status"""
        res = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200:
            return res.json().get("employee_id")
        # Fallback: get from activities
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200 and len(res.json()) > 0:
            return res.json()[0].get("employee_id")
        return None
    
    def test_ugc_score_endpoint_exists(self, employee_token, employee_id):
        """GET /api/lnd/ugc-score/{employee_id} returns UGC score"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200, f"UGC score endpoint failed: {res.text}"
        data = res.json()
        
        # Check required fields
        assert "total_ugc_score" in data, "Missing total_ugc_score"
        assert "category_1_teaching" in data, "Missing category_1_teaching"
        assert "category_2_professional" in data, "Missing category_2_professional"
        assert "category_3_research" in data, "Missing category_3_research"
        assert "category_3_breakdown" in data, "Missing category_3_breakdown"
        
        # Check Cat III sub-breakdown
        cat3_breakdown = data["category_3_breakdown"]
        assert "publications" in cat3_breakdown, "Missing publications in Cat III breakdown"
        assert "projects" in cat3_breakdown, "Missing projects in Cat III breakdown"
        assert "guidance" in cat3_breakdown, "Missing guidance in Cat III breakdown"
        assert "training_patents" in cat3_breakdown, "Missing training_patents in Cat III breakdown"
        
        print(f"UGC Score: {data['total_ugc_score']}")
        print(f"  Cat I Teaching: {data['category_1_teaching']}")
        print(f"  Cat II Professional: {data['category_2_professional']}")
        print(f"  Cat III Research: {data['category_3_research']}")
        print(f"  Cat III Breakdown: {cat3_breakdown}")
    
    def test_ugc_score_has_caps_info(self, employee_token, employee_id):
        """UGC score response includes caps information"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        data = res.json()
        
        # Check caps_applied field
        assert "caps_applied" in data, "Missing caps_applied field"
        caps = data["caps_applied"]
        assert caps.get("cat1_cap") == 120, f"Cat I cap should be 120, got {caps.get('cat1_cap')}"
        assert caps.get("cat2_cap") == 50, f"Cat II cap should be 50, got {caps.get('cat2_cap')}"
        assert "cat3_subcaps" in caps, "Missing cat3_subcaps"
        
        subcaps = caps["cat3_subcaps"]
        assert subcaps.get("publications") == 0.55, f"Publications subcap should be 0.55"
        assert subcaps.get("projects") == 0.20, f"Projects subcap should be 0.20"
        assert subcaps.get("guidance") == 0.10, f"Guidance subcap should be 0.10"
        assert subcaps.get("training") == 0.15, f"Training subcap should be 0.15"
        
        print(f"Caps verified: Cat I={caps['cat1_cap']}, Cat II={caps['cat2_cap']}")
        print(f"Cat III subcaps: {subcaps}")
    
    def test_ugc_score_includes_employee_info(self, employee_token, employee_id):
        """UGC score includes employee name and activity counts"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        data = res.json()
        
        assert "employee_name" in data, "Missing employee_name"
        assert "total_activities" in data, "Missing total_activities"
        assert "verified_activities" in data, "Missing verified_activities"
        
        print(f"Employee: {data['employee_name']}")
        print(f"Activities: {data['total_activities']} total, {data['verified_activities']} verified")
    
    def test_ugc_score_zero_for_no_activities(self, hr_token):
        """UGC score returns 0 for employee with no verified activities"""
        # Use a non-existent employee ID to test zero case
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/EMP_NONEXISTENT_TEST",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        # Should return 200 with zero scores (not 404)
        assert res.status_code == 200, f"Expected 200, got {res.status_code}: {res.text}"
        data = res.json()
        
        assert data["total_ugc_score"] == 0, f"Expected 0 score, got {data['total_ugc_score']}"
        assert data["category_1_teaching"] == 0
        assert data["category_2_professional"] == 0
        assert data["category_3_research"] == 0
        
        print("Zero score correctly returned for employee with no activities")


class TestAICTEScoreRegression:
    """Test AICTE score endpoint still works (no regression)"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_id(self, employee_token):
        res = requests.get(
            f"{BASE_URL}/api/attendance/my-status",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200:
            return res.json().get("employee_id")
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200 and len(res.json()) > 0:
            return res.json()[0].get("employee_id")
        return None
    
    def test_aicte_score_endpoint_still_works(self, employee_token, employee_id):
        """GET /api/lnd/api-score/{employee_id} still returns AICTE score"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/api-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200, f"AICTE score endpoint failed: {res.text}"
        data = res.json()
        
        # Check AICTE-specific fields
        assert "total_api_score" in data, "Missing total_api_score"
        assert "category_1_research" in data, "Missing category_1_research"
        assert "category_2_teaching" in data, "Missing category_2_teaching"
        assert "category_3_service" in data, "Missing category_3_service"
        assert "breakdown" in data, "Missing breakdown"
        
        print(f"AICTE Score: {data['total_api_score']}")
        print(f"  Cat I Research: {data['category_1_research']}")
        print(f"  Cat II Teaching: {data['category_2_teaching']}")
        print(f"  Cat III Service: {data['category_3_service']}")


class TestUGCScoreCalculation:
    """Test UGC score calculation logic"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_id(self, employee_token):
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200 and len(res.json()) > 0:
            return res.json()[0].get("employee_id")
        return None
    
    def test_ugc_score_only_counts_verified(self, employee_token, hr_token, employee_id):
        """UGC score only counts verified activities"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        # Get current UGC score
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        initial_score = res.json()["total_ugc_score"]
        verified_count = res.json()["verified_activities"]
        
        # Create a new unverified activity
        payload = {
            "category": "Faculty Development Program (FDP)",
            "title": "TEST_UGC_Unverified FDP",
            "date": "2026-04-01",
            "duration_days": 5
        }
        create_res = requests.post(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"},
            json=payload
        )
        assert create_res.status_code == 200
        activity_id = create_res.json()["activity_id"]
        
        # Check score hasn't changed (unverified shouldn't count)
        res2 = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res2.json()["total_ugc_score"] == initial_score, "Unverified activity should not affect score"
        
        # Cleanup
        requests.delete(
            f"{BASE_URL}/api/lnd/activities/{activity_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        print(f"Verified: Unverified activities don't affect UGC score (score={initial_score})")
    
    def test_ugc_cat1_cap_120(self, employee_token, employee_id):
        """Category I Teaching is capped at 120"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        data = res.json()
        
        # Cat I should never exceed 120
        assert data["category_1_teaching"] <= 120, f"Cat I exceeds cap: {data['category_1_teaching']}"
        print(f"Cat I Teaching: {data['category_1_teaching']} (cap: 120)")
    
    def test_ugc_cat2_cap_50(self, employee_token, employee_id):
        """Category II Professional is capped at 50"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert res.status_code == 200
        data = res.json()
        
        # Cat II should never exceed 50
        assert data["category_2_professional"] <= 50, f"Cat II exceeds cap: {data['category_2_professional']}"
        print(f"Cat II Professional: {data['category_2_professional']} (cap: 50)")


class TestUGCScoreHRAccess:
    """Test HR/Principal can access UGC scores for all employees"""
    
    @pytest.fixture(scope="class")
    def hr_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def principal_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=PRINCIPAL_CREDS)
        return res.json()["access_token"]
    
    def test_hr_can_access_ugc_scores(self, hr_token):
        """HR can access UGC scores for any employee"""
        # Get top contributors from entity summary
        res = requests.get(
            f"{BASE_URL}/api/lnd/entity-summary",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert res.status_code == 200
        summary = res.json()
        
        if summary.get("top_contributors"):
            emp_id = summary["top_contributors"][0]["employee_id"]
            
            # HR should be able to get UGC score
            ugc_res = requests.get(
                f"{BASE_URL}/api/lnd/ugc-score/{emp_id}",
                headers={"Authorization": f"Bearer {hr_token}"}
            )
            assert ugc_res.status_code == 200, f"HR cannot access UGC score: {ugc_res.text}"
            print(f"HR accessed UGC score for {emp_id}: {ugc_res.json()['total_ugc_score']}")
        else:
            pytest.skip("No top contributors available")
    
    def test_principal_can_access_ugc_scores(self, principal_token):
        """Principal can access UGC scores for any employee"""
        # Get top contributors from entity summary
        res = requests.get(
            f"{BASE_URL}/api/lnd/entity-summary",
            headers={"Authorization": f"Bearer {principal_token}"}
        )
        assert res.status_code == 200
        summary = res.json()
        
        if summary.get("top_contributors"):
            emp_id = summary["top_contributors"][0]["employee_id"]
            
            # Principal should be able to get UGC score
            ugc_res = requests.get(
                f"{BASE_URL}/api/lnd/ugc-score/{emp_id}",
                headers={"Authorization": f"Bearer {principal_token}"}
            )
            assert ugc_res.status_code == 200, f"Principal cannot access UGC score: {ugc_res.text}"
            print(f"Principal accessed UGC score for {emp_id}: {ugc_res.json()['total_ugc_score']}")
        else:
            pytest.skip("No top contributors available")


class TestBothScoresComparison:
    """Test both AICTE and UGC scores for same employee"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    @pytest.fixture(scope="class")
    def employee_id(self, employee_token):
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        if res.status_code == 200 and len(res.json()) > 0:
            return res.json()[0].get("employee_id")
        return None
    
    def test_both_scores_available(self, employee_token, employee_id):
        """Both AICTE and UGC scores are available for same employee"""
        if not employee_id:
            pytest.skip("No employee ID available")
        
        # Get AICTE score
        aicte_res = requests.get(
            f"{BASE_URL}/api/lnd/api-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert aicte_res.status_code == 200
        aicte = aicte_res.json()
        
        # Get UGC score
        ugc_res = requests.get(
            f"{BASE_URL}/api/lnd/ugc-score/{employee_id}",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert ugc_res.status_code == 200
        ugc = ugc_res.json()
        
        print(f"\n=== Score Comparison for {employee_id} ===")
        print(f"AICTE Total: {aicte['total_api_score']}")
        print(f"  Research: {aicte['category_1_research']}, Teaching: {aicte['category_2_teaching']}, Service: {aicte['category_3_service']}")
        print(f"UGC Total: {ugc['total_ugc_score']}")
        print(f"  Teaching: {ugc['category_1_teaching']}, Professional: {ugc['category_2_professional']}, Research: {ugc['category_3_research']}")
        print(f"  Cat III Breakdown: {ugc['category_3_breakdown']}")
        
        # Both should have same verified activities count
        assert aicte["verified_activities"] == ugc["verified_activities"], "Verified activity count mismatch"
        print(f"Both based on {aicte['verified_activities']} verified activities")


class TestCleanup:
    """Cleanup test data"""
    
    @pytest.fixture(scope="class")
    def employee_token(self):
        res = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        return res.json()["access_token"]
    
    def test_cleanup_test_activities(self, employee_token):
        """Delete TEST_UGC_ prefixed activities"""
        res = requests.get(
            f"{BASE_URL}/api/lnd/activities",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        activities = res.json()
        test_activities = [a for a in activities if a["title"].startswith("TEST_UGC_")]
        
        deleted = 0
        for a in test_activities:
            del_res = requests.delete(
                f"{BASE_URL}/api/lnd/activities/{a['activity_id']}",
                headers={"Authorization": f"Bearer {employee_token}"}
            )
            if del_res.status_code == 200:
                deleted += 1
        
        print(f"Cleaned up {deleted} test activities")
