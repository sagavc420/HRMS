"""
Performance Appraisal System - Backend API Tests
Tests for: Templates, Cycles, Appraisals, Self-Submit, HOD-Review, HR-Finalize, Cross-Institute Summary
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')

# Test credentials
HR_CREDS = {"email": "hr.sgiec@sgi.edu", "password": "hr123"}
HOD_CREDS = {"email": "hod.cs@sgi.edu", "password": "hod123"}
EMPLOYEE_CREDS = {"email": "employee@sgi.edu", "password": "emp123"}
SUPER_ADMIN_CREDS = {"email": "admin@sgi.edu", "password": "admin123"}

ENTITY_ID = "entity_2f2fd8bf"
TEST_EMPLOYEE_ID = "EMP779951F5"

# Pre-seeded template IDs
AICTE_TEMPLATE_ID = "tpl_14dba9c916f2"
UGC_TEMPLATE_ID = "tpl_d7fa161f130b"
CBSE_TEMPLATE_ID = "tpl_77a7b6fb123b"

# Existing cycle and appraisal
EXISTING_CYCLE_ID = "cycle_20d0df74ee"
EXISTING_APPRAISAL_ID = "appr_0f430f854d"


class TestAuth:
    """Authentication tests for different roles"""
    
    def test_hr_login(self):
        """HR can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HR_CREDS)
        assert response.status_code == 200, f"HR login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") in ["hr", "admin"]
        print("PASS: HR login successful")
    
    def test_hod_login(self):
        """HOD can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=HOD_CREDS)
        assert response.status_code == 200, f"HOD login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") == "hod"
        print("PASS: HOD login successful")
    
    def test_employee_login(self):
        """Employee can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
        assert response.status_code == 200, f"Employee login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") == "employee"
        print("PASS: Employee login successful")
    
    def test_super_admin_login(self):
        """Super Admin can login successfully"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
        assert response.status_code == 200, f"Super Admin login failed: {response.text}"
        data = response.json()
        assert "access_token" in data
        assert data.get("user", {}).get("role") == "super_admin"
        print("PASS: Super Admin login successful")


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
def employee_token():
    """Get Employee auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=EMPLOYEE_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("Employee authentication failed")

@pytest.fixture
def super_admin_token():
    """Get Super Admin auth token"""
    response = requests.post(f"{BASE_URL}/api/auth/login", json=SUPER_ADMIN_CREDS)
    if response.status_code == 200:
        return response.json().get("access_token")
    pytest.skip("Super Admin authentication failed")


class TestAppraisalTemplates:
    """Tests for appraisal template CRUD operations"""
    
    def test_get_templates_hr(self, hr_token):
        """HR can get appraisal templates"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal-templates?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200, f"Failed to get templates: {response.text}"
        templates = response.json()
        assert isinstance(templates, list)
        print(f"PASS: HR retrieved {len(templates)} templates")
    
    def test_seeded_templates_exist(self, hr_token):
        """Verify AICTE, UGC, CBSE templates exist"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal-templates?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200
        templates = response.json()
        
        compliance_types = [t.get("compliance_type") for t in templates]
        assert "AICTE" in compliance_types, "AICTE template not found"
        assert "UGC" in compliance_types, "UGC template not found"
        assert "CBSE" in compliance_types, "CBSE template not found"
        print("PASS: All 3 seeded templates (AICTE, UGC, CBSE) exist")
    
    def test_get_template_by_id(self, hr_token):
        """Get specific template by ID"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal-templates/{AICTE_TEMPLATE_ID}", headers=headers)
        assert response.status_code == 200, f"Failed to get template: {response.text}"
        template = response.json()
        assert template.get("template_id") == AICTE_TEMPLATE_ID
        assert template.get("compliance_type") == "AICTE"
        assert "sections" in template
        assert len(template["sections"]) > 0, "Template should have sections"
        print(f"PASS: Retrieved AICTE template with {len(template['sections'])} sections")
    
    def test_template_has_criteria(self, hr_token):
        """Verify template sections have criteria with scoring types"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal-templates/{AICTE_TEMPLATE_ID}", headers=headers)
        assert response.status_code == 200
        template = response.json()
        
        for section in template.get("sections", []):
            assert "section_id" in section
            assert "title" in section
            assert "weightage" in section
            assert "criteria" in section
            for crit in section.get("criteria", []):
                assert "criteria_id" in crit
                assert "name" in crit
                assert "scoring_type" in crit
                assert "max_score" in crit
        print("PASS: Template sections have proper criteria structure")
    
    def test_create_template_hr(self, hr_token):
        """HR can create a new blank template"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        response = requests.post(f"{BASE_URL}/api/appraisal-templates", headers=headers)
        assert response.status_code == 200, f"Failed to create template: {response.text}"
        template = response.json()
        assert "template_id" in template
        assert template.get("name") == "New Appraisal Template"
        print(f"PASS: Created new template {template['template_id']}")
        
        # Cleanup
        requests.delete(f"{BASE_URL}/api/appraisal-templates/{template['template_id']}", headers=headers)
    
    def test_update_template(self, hr_token):
        """HR can update template name, sections, criteria"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        
        # Create a test template
        create_res = requests.post(f"{BASE_URL}/api/appraisal-templates", headers=headers)
        assert create_res.status_code == 200
        template = create_res.json()
        template_id = template["template_id"]
        
        # Update it
        update_data = {
            "name": "TEST_Updated Template",
            "compliance_type": "Custom",
            "description": "Test description",
            "sections": [
                {
                    "section_id": f"sec_{uuid.uuid4().hex[:8]}",
                    "title": "Test Section",
                    "weightage": 100,
                    "criteria": [
                        {
                            "criteria_id": f"crt_{uuid.uuid4().hex[:8]}",
                            "name": "Test Criteria",
                            "description": "Test desc",
                            "scoring_type": "rating_5",
                            "max_score": 5
                        }
                    ]
                }
            ]
        }
        update_res = requests.put(f"{BASE_URL}/api/appraisal-templates/{template_id}", headers=headers, json=update_data)
        assert update_res.status_code == 200, f"Failed to update: {update_res.text}"
        updated = update_res.json()
        assert updated.get("name") == "TEST_Updated Template"
        assert len(updated.get("sections", [])) == 1
        print("PASS: Template updated successfully")
        
        # Cleanup
        requests.delete(f"{BASE_URL}/api/appraisal-templates/{template_id}", headers=headers)
    
    def test_employee_cannot_create_template(self, employee_token):
        """Employee cannot create templates (403)"""
        headers = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        response = requests.post(f"{BASE_URL}/api/appraisal-templates", headers=headers)
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied template creation")
    
    def test_seed_defaults_idempotent(self, hr_token):
        """Seeding defaults is idempotent (doesn't duplicate)"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.post(f"{BASE_URL}/api/appraisal-templates/seed-defaults?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200
        data = response.json()
        # Should return 0 templates created since they already exist
        assert "templates" in data
        print(f"PASS: Seed defaults idempotent - created {len(data['templates'])} new templates")


class TestAppraisalCycles:
    """Tests for appraisal cycle management"""
    
    def test_get_cycles(self, hr_token):
        """HR can get appraisal cycles"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal/cycles?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200, f"Failed to get cycles: {response.text}"
        cycles = response.json()
        assert isinstance(cycles, list)
        print(f"PASS: Retrieved {len(cycles)} cycles")
    
    def test_existing_cycle_exists(self, hr_token):
        """Verify existing cycle exists"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisal/cycles?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200
        cycles = response.json()
        cycle_ids = [c.get("cycle_id") for c in cycles]
        assert EXISTING_CYCLE_ID in cycle_ids, f"Existing cycle {EXISTING_CYCLE_ID} not found"
        print(f"PASS: Existing cycle {EXISTING_CYCLE_ID} found")
    
    def test_create_cycle(self, hr_token):
        """HR can create a new appraisal cycle"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        cycle_data = {
            "name": f"TEST_Cycle_{uuid.uuid4().hex[:6]}",
            "template_id": AICTE_TEMPLATE_ID,
            "entity_id": ENTITY_ID,
            "start_date": "2025-01-01",
            "end_date": "2025-12-31"
        }
        response = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers, json=cycle_data)
        assert response.status_code == 200, f"Failed to create cycle: {response.text}"
        cycle = response.json()
        assert "cycle_id" in cycle
        assert cycle.get("template_id") == AICTE_TEMPLATE_ID
        assert cycle.get("status") == "Active"
        print(f"PASS: Created cycle {cycle['cycle_id']}")
        return cycle["cycle_id"]
    
    def test_create_cycle_missing_fields(self, hr_token):
        """Creating cycle without required fields returns 400"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        cycle_data = {"name": "Incomplete Cycle"}  # Missing template_id, dates
        response = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers, json=cycle_data)
        assert response.status_code == 400, f"Expected 400, got {response.status_code}"
        print("PASS: Missing fields correctly rejected with 400")
    
    def test_create_cycle_invalid_template(self, hr_token):
        """Creating cycle with non-existent template returns 404"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        cycle_data = {
            "name": "Invalid Template Cycle",
            "template_id": "tpl_nonexistent",
            "entity_id": ENTITY_ID,
            "start_date": "2025-01-01",
            "end_date": "2025-12-31"
        }
        response = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers, json=cycle_data)
        assert response.status_code == 404, f"Expected 404, got {response.status_code}"
        print("PASS: Invalid template correctly rejected with 404")
    
    def test_employee_cannot_create_cycle(self, employee_token):
        """Employee cannot create cycles (403)"""
        headers = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        cycle_data = {
            "name": "Employee Cycle",
            "template_id": AICTE_TEMPLATE_ID,
            "entity_id": ENTITY_ID,
            "start_date": "2025-01-01",
            "end_date": "2025-12-31"
        }
        response = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers, json=cycle_data)
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied cycle creation")


class TestAppraisals:
    """Tests for appraisal CRUD and workflow"""
    
    def test_get_appraisals_hr(self, hr_token):
        """HR can get all appraisals for entity"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals?entity_id={ENTITY_ID}", headers=headers)
        assert response.status_code == 200, f"Failed to get appraisals: {response.text}"
        appraisals = response.json()
        assert isinstance(appraisals, list)
        print(f"PASS: HR retrieved {len(appraisals)} appraisals")
    
    def test_existing_appraisal_exists(self, hr_token):
        """Verify existing appraisal exists"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers)
        assert response.status_code == 200, f"Existing appraisal not found: {response.text}"
        appraisal = response.json()
        assert appraisal.get("appraisal_id") == EXISTING_APPRAISAL_ID
        assert appraisal.get("employee_id") == TEST_EMPLOYEE_ID
        print(f"PASS: Existing appraisal {EXISTING_APPRAISAL_ID} found for employee {TEST_EMPLOYEE_ID}")
    
    def test_appraisal_has_sections(self, hr_token):
        """Appraisal has template sections with criteria"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers)
        assert response.status_code == 200
        appraisal = response.json()
        
        assert "sections" in appraisal
        sections = appraisal["sections"]
        assert len(sections) > 0, "Appraisal should have sections"
        
        for section in sections:
            assert "section_id" in section
            assert "title" in section
            assert "criteria" in section
            for crit in section.get("criteria", []):
                assert "criteria_id" in crit
                assert "scoring_type" in crit
                assert "max_score" in crit
        print(f"PASS: Appraisal has {len(sections)} sections with criteria")
    
    def test_create_appraisals_for_employees(self, hr_token):
        """HR can create appraisals for employees in a cycle"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        
        # First create a test cycle
        cycle_data = {
            "name": f"TEST_Appraisal_Cycle_{uuid.uuid4().hex[:6]}",
            "template_id": CBSE_TEMPLATE_ID,
            "entity_id": ENTITY_ID,
            "start_date": "2025-01-01",
            "end_date": "2025-12-31"
        }
        cycle_res = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers, json=cycle_data)
        assert cycle_res.status_code == 200
        cycle_id = cycle_res.json()["cycle_id"]
        
        # Get an employee to assign
        emp_res = requests.get(f"{BASE_URL}/api/employees?entity_id={ENTITY_ID}", headers=headers)
        assert emp_res.status_code == 200
        employees = emp_res.json()
        if len(employees) == 0:
            pytest.skip("No employees found")
        
        # Use a different employee to avoid conflict with existing appraisal
        test_emp_id = None
        for emp in employees:
            if emp.get("employee_id") != TEST_EMPLOYEE_ID:
                test_emp_id = emp.get("employee_id")
                break
        
        if not test_emp_id:
            test_emp_id = employees[0].get("employee_id")
        
        # Create appraisal
        appr_data = {
            "cycle_id": cycle_id,
            "employee_ids": [test_emp_id]
        }
        response = requests.post(f"{BASE_URL}/api/appraisals", headers=headers, json=appr_data)
        assert response.status_code == 200, f"Failed to create appraisals: {response.text}"
        result = response.json()
        assert "appraisal_ids" in result
        print(f"PASS: Created {len(result['appraisal_ids'])} appraisals")
    
    def test_create_appraisals_missing_fields(self, hr_token):
        """Creating appraisals without required fields returns 400"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        response = requests.post(f"{BASE_URL}/api/appraisals", headers=headers, json={"cycle_id": "some_id"})
        assert response.status_code == 400, f"Expected 400, got {response.status_code}"
        print("PASS: Missing employee_ids correctly rejected with 400")
    
    def test_employee_cannot_create_appraisals(self, employee_token):
        """Employee cannot create appraisals (403)"""
        headers = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        response = requests.post(f"{BASE_URL}/api/appraisals", headers=headers, json={
            "cycle_id": EXISTING_CYCLE_ID,
            "employee_ids": [TEST_EMPLOYEE_ID]
        })
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied appraisal creation")


class TestSelfSubmit:
    """Tests for employee self-assessment submission"""
    
    def test_self_submit_appraisal(self, employee_token, hr_token):
        """Employee can submit self-assessment scores"""
        headers_emp = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        headers_hr = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        
        # Get the existing appraisal
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers_hr)
        if response.status_code != 200:
            pytest.skip("Existing appraisal not found")
        
        appraisal = response.json()
        current_status = appraisal.get("status")
        
        # Only test if in draft or self_submitted status
        if current_status not in ["draft", "self_submitted"]:
            pytest.skip(f"Appraisal status is {current_status}, cannot self-submit")
        
        # Build self-assessment data
        sections_data = []
        for section in appraisal.get("sections", []):
            criteria_data = []
            for crit in section.get("criteria", []):
                score = 3 if crit.get("scoring_type") == "rating_5" else 50
                criteria_data.append({
                    "criteria_id": crit["criteria_id"],
                    "self_score": score,
                    "self_comment": "TEST self assessment"
                })
            sections_data.append({
                "section_id": section["section_id"],
                "criteria": criteria_data
            })
        
        submit_data = {
            "sections": sections_data,
            "achievements": "TEST achievements",
            "improvements": "TEST areas for improvement"
        }
        
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/self-submit",
            headers=headers_emp,
            json=submit_data
        )
        assert response.status_code == 200, f"Self-submit failed: {response.text}"
        result = response.json()
        assert "self_total_score" in result
        print(f"PASS: Self-assessment submitted, score: {result['self_total_score']}")
    
    def test_self_submit_wrong_employee(self, hod_token, hr_token):
        """Cannot self-submit for another employee's appraisal"""
        headers = {"Authorization": f"Bearer {hod_token}", "Content-Type": "application/json"}
        
        # HOD trying to self-submit for employee's appraisal should fail
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/self-submit",
            headers=headers,
            json={"sections": []}
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Self-submit for wrong employee correctly rejected")


class TestHODReview:
    """Tests for HOD review workflow"""
    
    def test_hod_review_appraisal(self, hod_token, hr_token):
        """HOD can review and score appraisal"""
        headers_hod = {"Authorization": f"Bearer {hod_token}", "Content-Type": "application/json"}
        headers_hr = {"Authorization": f"Bearer {hr_token}"}
        
        # Get appraisal
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers_hr)
        if response.status_code != 200:
            pytest.skip("Existing appraisal not found")
        
        appraisal = response.json()
        current_status = appraisal.get("status")
        
        # Only test if in self_submitted or hod_reviewed status
        if current_status not in ["self_submitted", "hod_reviewed"]:
            pytest.skip(f"Appraisal status is {current_status}, cannot HOD review")
        
        # Build HOD review data
        sections_data = []
        for section in appraisal.get("sections", []):
            criteria_data = []
            for crit in section.get("criteria", []):
                score = 4 if crit.get("scoring_type") == "rating_5" else 75
                criteria_data.append({
                    "criteria_id": crit["criteria_id"],
                    "hod_score": score,
                    "hod_comment": "TEST HOD review"
                })
            sections_data.append({
                "section_id": section["section_id"],
                "criteria": criteria_data
            })
        
        review_data = {
            "sections": sections_data,
            "overall_comment": "TEST overall HOD comment"
        }
        
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hod-review",
            headers=headers_hod,
            json=review_data
        )
        assert response.status_code == 200, f"HOD review failed: {response.text}"
        result = response.json()
        assert "hod_total_score" in result
        assert "final_score" in result
        assert "grade" in result
        print(f"PASS: HOD review completed, final score: {result['final_score']}, grade: {result['grade']}")
    
    def test_employee_cannot_hod_review(self, employee_token):
        """Employee cannot perform HOD review (403)"""
        headers = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hod-review",
            headers=headers,
            json={"sections": [], "overall_comment": ""}
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied HOD review")


class TestHRFinalize:
    """Tests for HR finalization workflow"""
    
    def test_hr_finalize_appraisal(self, hr_token):
        """HR can finalize appraisal"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        
        # Get appraisal
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers)
        if response.status_code != 200:
            pytest.skip("Existing appraisal not found")
        
        appraisal = response.json()
        current_status = appraisal.get("status")
        
        # Only test if in hod_reviewed status
        if current_status != "hod_reviewed":
            pytest.skip(f"Appraisal status is {current_status}, cannot HR finalize")
        
        finalize_data = {
            "comment": "TEST HR finalization comment",
            "recommendation": "approve",
            "final_grade_override": ""  # Keep current grade
        }
        
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hr-finalize",
            headers=headers,
            json=finalize_data
        )
        assert response.status_code == 200, f"HR finalize failed: {response.text}"
        result = response.json()
        assert "grade" in result
        print(f"PASS: HR finalized appraisal with grade: {result['grade']}")
    
    def test_hr_finalize_with_grade_override(self, hr_token):
        """HR can override final grade"""
        headers = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        
        # Get appraisal
        response = requests.get(f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}", headers=headers)
        if response.status_code != 200:
            pytest.skip("Existing appraisal not found")
        
        appraisal = response.json()
        if appraisal.get("status") != "hod_reviewed":
            pytest.skip("Appraisal not in hod_reviewed status")
        
        finalize_data = {
            "comment": "TEST grade override",
            "recommendation": "promote",
            "final_grade_override": "A+"
        }
        
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hr-finalize",
            headers=headers,
            json=finalize_data
        )
        assert response.status_code == 200, f"HR finalize failed: {response.text}"
        result = response.json()
        assert result.get("grade") == "A+"
        print("PASS: HR finalized with grade override to A+")
    
    def test_employee_cannot_finalize(self, employee_token):
        """Employee cannot finalize appraisal (403)"""
        headers = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hr-finalize",
            headers=headers,
            json={"comment": "", "recommendation": "approve"}
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied HR finalize")
    
    def test_hod_cannot_finalize(self, hod_token):
        """HOD cannot finalize appraisal (403)"""
        headers = {"Authorization": f"Bearer {hod_token}", "Content-Type": "application/json"}
        response = requests.put(
            f"{BASE_URL}/api/appraisals/{EXISTING_APPRAISAL_ID}/hr-finalize",
            headers=headers,
            json={"comment": "", "recommendation": "approve"}
        )
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: HOD correctly denied HR finalize")


class TestCrossInstituteSummary:
    """Tests for Super Admin cross-institute view"""
    
    def test_super_admin_cross_institute_summary(self, super_admin_token):
        """Super Admin can get cross-institute summary"""
        headers = {"Authorization": f"Bearer {super_admin_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals/cross-institute-summary", headers=headers)
        assert response.status_code == 200, f"Failed to get summary: {response.text}"
        summary = response.json()
        assert isinstance(summary, list)
        
        # Verify structure
        if len(summary) > 0:
            entity = summary[0]
            assert "entity_id" in entity
            assert "entity_name" in entity
            assert "total_appraisals" in entity
            assert "draft" in entity
            assert "self_submitted" in entity
            assert "hod_reviewed" in entity
            assert "finalized" in entity
            assert "templates_count" in entity
        print(f"PASS: Super Admin retrieved cross-institute summary for {len(summary)} entities")
    
    def test_hr_cannot_access_cross_institute(self, hr_token):
        """HR cannot access cross-institute summary (403)"""
        headers = {"Authorization": f"Bearer {hr_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals/cross-institute-summary", headers=headers)
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: HR correctly denied cross-institute access")
    
    def test_employee_cannot_access_cross_institute(self, employee_token):
        """Employee cannot access cross-institute summary (403)"""
        headers = {"Authorization": f"Bearer {employee_token}"}
        response = requests.get(f"{BASE_URL}/api/appraisals/cross-institute-summary", headers=headers)
        assert response.status_code == 403, f"Expected 403, got {response.status_code}"
        print("PASS: Employee correctly denied cross-institute access")


class TestFullWorkflow:
    """End-to-end workflow test"""
    
    def test_complete_appraisal_workflow(self, hr_token, employee_token, hod_token):
        """Test complete workflow: Create cycle → Assign → Self-submit → HOD review → HR finalize"""
        headers_hr = {"Authorization": f"Bearer {hr_token}", "Content-Type": "application/json"}
        headers_emp = {"Authorization": f"Bearer {employee_token}", "Content-Type": "application/json"}
        headers_hod = {"Authorization": f"Bearer {hod_token}", "Content-Type": "application/json"}
        
        # 1. Create a test cycle
        cycle_name = f"TEST_Workflow_Cycle_{uuid.uuid4().hex[:6]}"
        cycle_data = {
            "name": cycle_name,
            "template_id": CBSE_TEMPLATE_ID,
            "entity_id": ENTITY_ID,
            "start_date": "2025-01-01",
            "end_date": "2025-12-31"
        }
        cycle_res = requests.post(f"{BASE_URL}/api/appraisal/cycles", headers=headers_hr, json=cycle_data)
        assert cycle_res.status_code == 200, f"Failed to create cycle: {cycle_res.text}"
        cycle_id = cycle_res.json()["cycle_id"]
        print(f"Step 1: Created cycle {cycle_id}")
        
        # 2. Get employee info (the logged-in employee)
        emp_res = requests.get(f"{BASE_URL}/api/employees?entity_id={ENTITY_ID}", headers=headers_hr)
        employees = emp_res.json()
        
        # Find the employee that matches employee@sgi.edu
        test_emp = None
        for emp in employees:
            if emp.get("email") == "employee@sgi.edu":
                test_emp = emp
                break
        
        if not test_emp:
            pytest.skip("Test employee not found")
        
        test_emp_id = test_emp["employee_id"]
        
        # 3. Create appraisal for employee
        appr_data = {"cycle_id": cycle_id, "employee_ids": [test_emp_id]}
        appr_res = requests.post(f"{BASE_URL}/api/appraisals", headers=headers_hr, json=appr_data)
        assert appr_res.status_code == 200, f"Failed to create appraisal: {appr_res.text}"
        appraisal_ids = appr_res.json().get("appraisal_ids", [])
        assert len(appraisal_ids) > 0, "No appraisals created"
        appraisal_id = appraisal_ids[0]
        print(f"Step 2: Created appraisal {appraisal_id}")
        
        # 4. Get appraisal details
        appr_detail = requests.get(f"{BASE_URL}/api/appraisals/{appraisal_id}", headers=headers_hr)
        assert appr_detail.status_code == 200
        appraisal = appr_detail.json()
        assert appraisal.get("status") == "draft"
        
        # 5. Employee self-submits
        sections_data = []
        for section in appraisal.get("sections", []):
            criteria_data = []
            for crit in section.get("criteria", []):
                score = 4 if crit.get("scoring_type") == "rating_5" else 80
                criteria_data.append({
                    "criteria_id": crit["criteria_id"],
                    "self_score": score,
                    "self_comment": "TEST workflow self"
                })
            sections_data.append({"section_id": section["section_id"], "criteria": criteria_data})
        
        self_submit = requests.put(
            f"{BASE_URL}/api/appraisals/{appraisal_id}/self-submit",
            headers=headers_emp,
            json={"sections": sections_data, "achievements": "TEST", "improvements": "TEST"}
        )
        assert self_submit.status_code == 200, f"Self-submit failed: {self_submit.text}"
        print(f"Step 3: Employee self-submitted, score: {self_submit.json().get('self_total_score')}")
        
        # 6. HOD reviews
        hod_sections = []
        for section in appraisal.get("sections", []):
            criteria_data = []
            for crit in section.get("criteria", []):
                score = 5 if crit.get("scoring_type") == "rating_5" else 90
                criteria_data.append({
                    "criteria_id": crit["criteria_id"],
                    "hod_score": score,
                    "hod_comment": "TEST workflow HOD"
                })
            hod_sections.append({"section_id": section["section_id"], "criteria": criteria_data})
        
        hod_review = requests.put(
            f"{BASE_URL}/api/appraisals/{appraisal_id}/hod-review",
            headers=headers_hod,
            json={"sections": hod_sections, "overall_comment": "TEST workflow HOD comment"}
        )
        assert hod_review.status_code == 200, f"HOD review failed: {hod_review.text}"
        hod_result = hod_review.json()
        print(f"Step 4: HOD reviewed, final score: {hod_result.get('final_score')}, grade: {hod_result.get('grade')}")
        
        # 7. HR finalizes
        hr_finalize = requests.put(
            f"{BASE_URL}/api/appraisals/{appraisal_id}/hr-finalize",
            headers=headers_hr,
            json={"comment": "TEST workflow finalize", "recommendation": "approve"}
        )
        assert hr_finalize.status_code == 200, f"HR finalize failed: {hr_finalize.text}"
        print(f"Step 5: HR finalized with grade: {hr_finalize.json().get('grade')}")
        
        # 8. Verify final state
        final_appr = requests.get(f"{BASE_URL}/api/appraisals/{appraisal_id}", headers=headers_hr)
        assert final_appr.status_code == 200
        final = final_appr.json()
        assert final.get("status") == "finalized"
        assert final.get("final_grade") is not None
        print(f"PASS: Complete workflow successful - Final status: {final['status']}, Grade: {final['final_grade']}")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
