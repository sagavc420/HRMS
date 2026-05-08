"""
Test suite for Attendance Analytics feature (Iteration 16)
Tests:
- GET /api/attendance/analytics - Entity-wide analytics with department summary, top performers, chronic absentees
- GET /api/attendance/analytics/employee/{id} - Single employee analytics with heatmap
- GET /api/attendance/analytics/appraisal/{id} - Attendance metrics for appraisal integration
- GET /api/appraisals/{id} - Verify attendance_metrics auto-populated
"""

import pytest
import requests
import os
from datetime import datetime, timedelta

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials from previous iterations
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}
EMPLOYEE_CREDS = {"email": "employee.user@sgi.edu", "password": "employee123"}

# Entity ID from context
ENTITY_ID = "entity_2f2fd8bf"


class TestAttendanceAnalytics:
    """Test attendance analytics endpoints"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        """Setup test session with authentication"""
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        
        # Login as HR
        response = self.session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        if response.status_code == 200:
            data = response.json()
            token = data.get("access_token")
            if token:
                self.session.headers.update({"Authorization": f"Bearer {token}"})
                self.hr_token = token
        
        # Get employees for testing
        emp_response = self.session.get(f"{BASE_URL}/api/employees?entity_id={ENTITY_ID}")
        if emp_response.status_code == 200:
            self.employees = emp_response.json()
        else:
            self.employees = []
        
        yield
        self.session.close()
    
    # ==================== Entity-wide Analytics ====================
    
    def test_get_entity_analytics_success(self):
        """Test GET /api/attendance/analytics returns entity-wide analytics"""
        current_month = datetime.now().strftime("%Y-%m")
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": current_month}
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        data = response.json()
        
        # Verify response structure
        assert "employees" in data, "Response should contain 'employees' array"
        assert "department_summary" in data, "Response should contain 'department_summary'"
        assert "top_performers" in data, "Response should contain 'top_performers'"
        assert "chronic_absentees" in data, "Response should contain 'chronic_absentees'"
        
        print(f"✓ Entity analytics returned: {len(data['employees'])} employees, {len(data['department_summary'])} departments")
    
    def test_entity_analytics_employee_structure(self):
        """Test that each employee in analytics has required fields"""
        current_month = datetime.now().strftime("%Y-%m")
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": current_month}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        if len(data["employees"]) > 0:
            emp = data["employees"][0]
            required_fields = [
                "employee_id", "employee_name", "department", "punctuality_score",
                "attendance_percentage", "late_count", "present", "absent", "heatmap"
            ]
            for field in required_fields:
                assert field in emp, f"Employee analytics should contain '{field}'"
            
            # Verify heatmap is a dict
            assert isinstance(emp["heatmap"], dict), "Heatmap should be a dictionary"
            
            print(f"✓ Employee analytics structure verified: {emp['employee_name']} - Punctuality: {emp['punctuality_score']}%, Attendance: {emp['attendance_percentage']}%")
        else:
            print("⚠ No employees found in analytics")
    
    def test_entity_analytics_department_summary(self):
        """Test department summary contains required aggregations"""
        current_month = datetime.now().strftime("%Y-%m")
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": current_month}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        if len(data["department_summary"]) > 0:
            dept = data["department_summary"][0]
            required_fields = ["department", "employee_count", "avg_attendance_pct", "avg_punctuality", "total_late_marks"]
            for field in required_fields:
                assert field in dept, f"Department summary should contain '{field}'"
            
            print(f"✓ Department summary verified: {len(data['department_summary'])} departments")
            for d in data["department_summary"]:
                print(f"  - {d['department']}: {d['employee_count']} staff, {d['avg_attendance_pct']}% attendance, {d['avg_punctuality']}% punctuality")
        else:
            print("⚠ No department summary data")
    
    def test_entity_analytics_top_performers(self):
        """Test top performers list structure"""
        current_month = datetime.now().strftime("%Y-%m")
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": current_month}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # Top performers should be max 5
        assert len(data["top_performers"]) <= 5, "Top performers should be max 5"
        
        if len(data["top_performers"]) > 0:
            tp = data["top_performers"][0]
            required_fields = ["employee_id", "employee_name", "department", "punctuality_score", "attendance_percentage"]
            for field in required_fields:
                assert field in tp, f"Top performer should contain '{field}'"
            
            print(f"✓ Top performers: {len(data['top_performers'])} employees")
            for p in data["top_performers"][:3]:
                print(f"  - {p['employee_name']}: {p['punctuality_score']}% punctuality")
    
    def test_entity_analytics_chronic_absentees(self):
        """Test chronic absentees list structure"""
        current_month = datetime.now().strftime("%Y-%m")
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": current_month}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # Chronic absentees should be max 5
        assert len(data["chronic_absentees"]) <= 5, "Chronic absentees should be max 5"
        
        if len(data["chronic_absentees"]) > 0:
            ca = data["chronic_absentees"][0]
            required_fields = ["employee_id", "employee_name", "department", "attendance_percentage", "late_count", "absent"]
            for field in required_fields:
                assert field in ca, f"Chronic absentee should contain '{field}'"
            
            print(f"✓ Chronic absentees: {len(data['chronic_absentees'])} employees")
    
    def test_entity_analytics_different_month(self):
        """Test analytics for a different month (April 2026)"""
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID, "month": "2026-04"}
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}"
        data = response.json()
        
        # Should still return valid structure even if no data
        assert "employees" in data
        assert "department_summary" in data
        
        print(f"✓ Analytics for 2026-04: {len(data['employees'])} employees")
    
    # ==================== Single Employee Analytics ====================
    
    def test_get_employee_analytics_success(self):
        """Test GET /api/attendance/analytics/employee/{id} returns single employee analytics"""
        if not self.employees:
            pytest.skip("No employees available for testing")
        
        emp_id = self.employees[0]["employee_id"]
        current_month = datetime.now().strftime("%Y-%m")
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/{emp_id}",
            params={"month": current_month}
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        data = response.json()
        
        # Verify response structure
        required_fields = [
            "employee_id", "employee_name", "department", "designation",
            "punctuality_score", "attendance_percentage", "late_count",
            "present", "absent", "half_day", "on_leave",
            "geo_checkins", "biometric_checkins", "avg_work_hours", "heatmap"
        ]
        for field in required_fields:
            assert field in data, f"Employee analytics should contain '{field}'"
        
        # Verify heatmap structure
        assert isinstance(data["heatmap"], dict), "Heatmap should be a dictionary"
        
        print(f"✓ Employee analytics for {data['employee_name']}: Punctuality {data['punctuality_score']}%, Attendance {data['attendance_percentage']}%")
        print(f"  - Present: {data['present']}, Absent: {data['absent']}, Late: {data['late_count']}")
        print(f"  - Geo check-ins: {data['geo_checkins']}, Biometric: {data['biometric_checkins']}")
    
    def test_employee_analytics_heatmap_structure(self):
        """Test that heatmap entries have correct structure"""
        if not self.employees:
            pytest.skip("No employees available for testing")
        
        emp_id = self.employees[0]["employee_id"]
        current_month = datetime.now().strftime("%Y-%m")
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/{emp_id}",
            params={"month": current_month}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        heatmap = data["heatmap"]
        if len(heatmap) > 0:
            # Get first entry
            date_key = list(heatmap.keys())[0]
            entry = heatmap[date_key]
            
            required_fields = ["status", "late", "type", "work_hours"]
            for field in required_fields:
                assert field in entry, f"Heatmap entry should contain '{field}'"
            
            print(f"✓ Heatmap entry structure verified: {date_key} -> {entry}")
        else:
            print("⚠ No heatmap data for this employee/month")
    
    def test_employee_analytics_not_found(self):
        """Test analytics for non-existent employee returns 404"""
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/nonexistent_emp_123"
        )
        
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("✓ Non-existent employee returns 404")
    
    def test_employee_analytics_no_records(self):
        """Test analytics for employee with no attendance records"""
        if not self.employees:
            pytest.skip("No employees available for testing")
        
        # Use a month far in the future where no records exist
        emp_id = self.employees[0]["employee_id"]
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/{emp_id}",
            params={"month": "2030-12"}
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # Should return 0% scores and empty heatmap
        assert data["punctuality_score"] == 0, "Punctuality should be 0 with no records"
        assert data["attendance_percentage"] == 0, "Attendance should be 0 with no records"
        assert len(data["heatmap"]) == 0, "Heatmap should be empty"
        
        print(f"✓ Employee with no records: punctuality={data['punctuality_score']}%, attendance={data['attendance_percentage']}%")
    
    # ==================== Appraisal Integration ====================
    
    def test_get_appraisal_attendance_metrics(self):
        """Test GET /api/attendance/analytics/appraisal/{id} returns formatted metrics"""
        if not self.employees:
            pytest.skip("No employees available for testing")
        
        emp_id = self.employees[0]["employee_id"]
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/appraisal/{emp_id}"
        )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        data = response.json()
        
        # Verify response structure for appraisal integration
        required_fields = [
            "punctuality_score", "attendance_percentage", "late_count",
            "present_days", "absent_days", "avg_work_hours", "period"
        ]
        for field in required_fields:
            assert field in data, f"Appraisal metrics should contain '{field}'"
        
        # Verify period structure
        assert "start" in data["period"], "Period should contain 'start'"
        assert "end" in data["period"], "Period should contain 'end'"
        
        print(f"✓ Appraisal metrics for {emp_id}:")
        print(f"  - Punctuality: {data['punctuality_score']}%")
        print(f"  - Attendance: {data['attendance_percentage']}%")
        print(f"  - Late count: {data['late_count']}")
        print(f"  - Present days: {data['present_days']}")
        print(f"  - Avg work hours: {data['avg_work_hours']}")
    
    def test_appraisal_detail_includes_attendance_metrics(self):
        """Test GET /api/appraisals/{id} includes attendance_metrics field"""
        # First get list of appraisals
        response = self.session.get(f"{BASE_URL}/api/appraisals")
        
        if response.status_code != 200:
            pytest.skip("Could not fetch appraisals list")
        
        appraisals = response.json()
        if not appraisals:
            pytest.skip("No appraisals available for testing")
        
        # Get detail of first appraisal
        appraisal_id = appraisals[0]["appraisal_id"]
        detail_response = self.session.get(f"{BASE_URL}/api/appraisals/{appraisal_id}")
        
        assert detail_response.status_code == 200, f"Expected 200, got {detail_response.status_code}"
        data = detail_response.json()
        
        # Verify attendance_metrics is auto-populated
        assert "attendance_metrics" in data, "Appraisal detail should include 'attendance_metrics'"
        
        metrics = data["attendance_metrics"]
        required_fields = ["punctuality_score", "attendance_percentage", "late_count", "avg_work_hours"]
        for field in required_fields:
            assert field in metrics, f"Attendance metrics should contain '{field}'"
        
        print(f"✓ Appraisal {appraisal_id} includes attendance_metrics:")
        print(f"  - Punctuality: {metrics['punctuality_score']}%")
        print(f"  - Attendance: {metrics['attendance_percentage']}%")
        print(f"  - Late count: {metrics['late_count']}")
    
    # ==================== Role-based Access ====================
    
    def test_analytics_accessible_by_hr(self):
        """Test that HR can access analytics"""
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID}
        )
        
        assert response.status_code == 200, "HR should be able to access analytics"
        print("✓ HR can access analytics")
    
    def test_analytics_accessible_by_admin(self):
        """Test that Admin can access analytics"""
        # Login as admin
        admin_session = requests.Session()
        admin_session.headers.update({"Content-Type": "application/json"})
        
        login_response = admin_session.post(f"{BASE_URL}/api/auth/login", json=ADMIN_CREDS)
        if login_response.status_code != 200:
            pytest.skip("Could not login as admin")
        
        token = login_response.json().get("access_token")
        admin_session.headers.update({"Authorization": f"Bearer {token}"})
        
        response = admin_session.get(
            f"{BASE_URL}/api/attendance/analytics",
            params={"entity_id": ENTITY_ID}
        )
        
        assert response.status_code == 200, "Admin should be able to access analytics"
        print("✓ Admin can access analytics")
        admin_session.close()


class TestAnalyticsCalculations:
    """Test analytics calculation logic"""
    
    @pytest.fixture(autouse=True)
    def setup(self):
        """Setup test session"""
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})
        
        # Login as HR
        response = self.session.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        if response.status_code == 200:
            token = response.json().get("access_token")
            if token:
                self.session.headers.update({"Authorization": f"Bearer {token}"})
        
        yield
        self.session.close()
    
    def test_punctuality_calculation(self):
        """Test punctuality score = (on_time / present * 100)"""
        # Get employees
        emp_response = self.session.get(f"{BASE_URL}/api/employees?entity_id={ENTITY_ID}")
        if emp_response.status_code != 200 or not emp_response.json():
            pytest.skip("No employees available")
        
        emp_id = emp_response.json()[0]["employee_id"]
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/{emp_id}"
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # Verify calculation: punctuality = (present - late) / present * 100
        present = data["present"]
        late = data["late_count"]
        
        if present > 0:
            expected_punctuality = round(((present - late) / present * 100), 1)
            assert data["punctuality_score"] == expected_punctuality, \
                f"Punctuality should be {expected_punctuality}, got {data['punctuality_score']}"
            print(f"✓ Punctuality calculation verified: ({present} - {late}) / {present} * 100 = {expected_punctuality}%")
        else:
            assert data["punctuality_score"] == 0, "Punctuality should be 0 when no present days"
            print("✓ Punctuality is 0 when no present days")
    
    def test_attendance_percentage_calculation(self):
        """Test attendance percentage = (present / total * 100)"""
        emp_response = self.session.get(f"{BASE_URL}/api/employees?entity_id={ENTITY_ID}")
        if emp_response.status_code != 200 or not emp_response.json():
            pytest.skip("No employees available")
        
        emp_id = emp_response.json()[0]["employee_id"]
        
        response = self.session.get(
            f"{BASE_URL}/api/attendance/analytics/employee/{emp_id}"
        )
        
        assert response.status_code == 200
        data = response.json()
        
        present = data["present"]
        total = data["total_days"]
        
        if total > 0:
            expected_attendance = round((present / total * 100), 1)
            assert data["attendance_percentage"] == expected_attendance, \
                f"Attendance should be {expected_attendance}, got {data['attendance_percentage']}"
            print(f"✓ Attendance calculation verified: {present} / {total} * 100 = {expected_attendance}%")
        else:
            assert data["attendance_percentage"] == 0, "Attendance should be 0 when no records"
            print("✓ Attendance is 0 when no records")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
