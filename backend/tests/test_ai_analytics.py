"""
AI Analytics Report API Tests
Tests for GET /api/ai-reports/analytics endpoint
- HR user sees entity-scoped data
- Super Admin sees global data (or entity-scoped if entity_id provided)
- Employee role returns 403
- Response structure validation
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}


@pytest.fixture(scope="module")
def hr_token():
    """Get HR user token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
    assert response.status_code == 200, f"HR login failed: {response.text}"
    return response.json()["access_token"]


@pytest.fixture(scope="module")
def admin_token():
    """Get Super Admin token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
    assert response.status_code == 200, f"Admin login failed: {response.text}"
    return response.json()["access_token"]


@pytest.fixture(scope="module")
def employee_token():
    """Get Employee token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
    assert response.status_code == 200, f"Employee login failed: {response.text}"
    return response.json()["access_token"]


class TestAIAnalyticsAccess:
    """Test access control for AI Analytics endpoint"""

    def test_hr_can_access_analytics(self, hr_token):
        """HR user should be able to access AI analytics"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {hr_token}"}
        )
        assert response.status_code == 200, f"HR access failed: {response.text}"
        data = response.json()
        assert "kpis" in data
        assert "is_global" in data
        # HR should see entity-scoped data (not global)
        assert data["is_global"] == False

    def test_super_admin_can_access_global_analytics(self, admin_token):
        """Super Admin should see global analytics by default"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200, f"Admin access failed: {response.text}"
        data = response.json()
        assert "kpis" in data
        assert "is_global" in data
        # Super Admin without entity_id should see global data
        assert data["is_global"] == True

    def test_super_admin_can_filter_by_entity(self, admin_token):
        """Super Admin can filter by entity_id"""
        # First get entities
        entities_resp = requests.get(
            f"{BASE_URL}/api/entities",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert entities_resp.status_code == 200
        entities = entities_resp.json()
        
        if entities:
            entity_id = entities[0]["entity_id"]
            response = requests.get(
                f"{BASE_URL}/api/ai-reports/analytics?entity_id={entity_id}",
                headers={"Authorization": f"Bearer {admin_token}"}
            )
            assert response.status_code == 200
            data = response.json()
            # When entity_id is provided, is_global should be False
            assert data["is_global"] == False

    def test_employee_cannot_access_analytics(self, employee_token):
        """Employee role should get 403 Forbidden"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {employee_token}"}
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        assert "Access denied" in response.json().get("detail", "")


class TestAIAnalyticsResponseStructure:
    """Test response structure contains all required fields"""

    def test_response_contains_kpis(self, admin_token):
        """Response should contain KPI metrics"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        kpis = data.get("kpis", {})
        assert "avg_tenure" in kpis
        assert "avg_workload" in kpis
        assert "phd_holders_pct" in kpis
        assert "open_positions" in kpis
        assert "total_employees" in kpis
        
        # Validate types
        assert isinstance(kpis["avg_tenure"], (int, float))
        assert isinstance(kpis["avg_workload"], (int, float))
        assert isinstance(kpis["phd_holders_pct"], (int, float))
        assert isinstance(kpis["open_positions"], int)

    def test_response_contains_workforce_composition(self, admin_token):
        """Response should contain workforce composition data"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        workforce = data.get("workforce_composition", [])
        assert isinstance(workforce, list)
        assert len(workforce) > 0
        
        # Each item should have name and value
        for item in workforce:
            assert "name" in item
            assert "value" in item
            assert isinstance(item["value"], int)

    def test_response_contains_department_headcount(self, admin_token):
        """Response should contain department headcount data"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        dept_headcount = data.get("department_headcount", [])
        assert isinstance(dept_headcount, list)
        
        for item in dept_headcount:
            assert "department" in item
            assert "count" in item
            assert isinstance(item["count"], int)

    def test_response_contains_tenure_distribution(self, admin_token):
        """Response should contain tenure distribution data"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        tenure_dist = data.get("tenure_distribution", [])
        assert isinstance(tenure_dist, list)
        assert len(tenure_dist) == 5  # <1yr, 1-3yr, 3-5yr, 5-10yr, 10+yr
        
        for item in tenure_dist:
            assert "range" in item
            assert "count" in item

    def test_response_contains_attrition_trend(self, admin_token):
        """Response should contain attrition trend with actual and predicted"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        attrition_trend = data.get("attrition_trend", [])
        assert isinstance(attrition_trend, list)
        assert len(attrition_trend) == 12  # 12 months
        
        for item in attrition_trend:
            assert "month" in item
            assert "actual" in item
            assert "predicted" in item

    def test_response_contains_attrition_by_entity(self, admin_token):
        """Response should contain attrition by entity data"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        attrition_by_entity = data.get("attrition_by_entity", [])
        assert isinstance(attrition_by_entity, list)
        
        for item in attrition_by_entity:
            assert "entity_id" in item
            assert "entity_name" in item
            assert "rate" in item
            assert isinstance(item["rate"], (int, float))

    def test_response_contains_risk_profiles(self, admin_token):
        """Response should contain risk profiles with radar data"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        risk_profiles = data.get("risk_profiles", [])
        assert isinstance(risk_profiles, list)
        
        # If there are risk profiles, validate structure
        for profile in risk_profiles:
            assert "employee_id" in profile
            assert "name" in profile
            assert "risk_score" in profile
            assert "risk_factors" in profile
            assert "radar" in profile
            
            # Radar should have specific keys
            radar = profile.get("radar", {})
            assert "salary" in radar
            assert "growth" in radar
            assert "workload" in radar
            assert "satisfaction" in radar
            assert "tenure" in radar

    def test_response_contains_succession_plans(self, admin_token):
        """Response should contain succession plans with candidates"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        succession_plans = data.get("succession_plans", [])
        assert isinstance(succession_plans, list)
        
        # If there are succession plans, validate structure
        for plan in succession_plans:
            assert "role_title" in plan
            assert "current_holder" in plan
            assert "risk_level" in plan
            assert "candidates" in plan
            
            # Validate candidates structure
            for candidate in plan.get("candidates", []):
                assert "name" in candidate
                assert "readiness_pct" in candidate
                assert "strengths" in candidate
                assert "gaps" in candidate
                assert isinstance(candidate["readiness_pct"], (int, float))


class TestAIAnalyticsDataIntegrity:
    """Test data integrity and calculations"""

    def test_kpi_values_are_reasonable(self, admin_token):
        """KPI values should be within reasonable ranges"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        kpis = data.get("kpis", {})
        
        # Tenure should be positive
        assert kpis["avg_tenure"] >= 0
        
        # Workload should be 0-100%
        assert 0 <= kpis["avg_workload"] <= 100
        
        # PhD percentage should be 0-100%
        assert 0 <= kpis["phd_holders_pct"] <= 100
        
        # Open positions should be non-negative
        assert kpis["open_positions"] >= 0

    def test_risk_scores_are_capped(self, admin_token):
        """Risk scores should be capped at 95"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        for profile in data.get("risk_profiles", []):
            assert profile["risk_score"] <= 95

    def test_readiness_percentages_are_valid(self, admin_token):
        """Readiness percentages should be 0-100"""
        response = requests.get(
            f"{BASE_URL}/api/ai-reports/analytics",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        assert response.status_code == 200
        data = response.json()
        
        for plan in data.get("succession_plans", []):
            for candidate in plan.get("candidates", []):
                assert 0 <= candidate["readiness_pct"] <= 100


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
