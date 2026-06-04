"""Iteration 43 — Recruitment meta endpoints + auto-route to HOD (no HR shortlist).

Covers:
- /api/recruitment/meta/departments returns curated list (no empties, no dupes)
- /api/recruitment/meta/hods returns scoped HODs with employee_id linkage
- HOD-queue: when a job is `assigned_hod_employee_id`-pinned to a specific HOD,
  that HOD sees the application regardless of any department string mismatch
- HOD-queue dept matcher is case-insensitive ("CSE" applicant visible to HOD with
  department "cse" or "Cse")
- 'submitted' applications continue to flow straight to the HOD (no HR action required)
"""
import os
import uuid
import pytest
import requests


def _env():
    env_path = "/app/frontend/.env"
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                if line.startswith("REACT_APP_BACKEND_URL="):
                    os.environ["REACT_APP_BACKEND_URL"] = line.split("=", 1)[1].strip().strip('"')
                    break


_env()
BASE = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")


@pytest.fixture(scope="session")
def super_token():
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}, timeout=15)
    assert r.status_code == 200
    return r.json()["access_token"]


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_meta_departments_returns_unique_sorted_list(super_token):
    r = requests.get(f"{BASE}/api/recruitment/meta/departments", headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    depts = r.json()["departments"]
    assert isinstance(depts, list)
    # No empty strings
    assert all(d.strip() for d in depts)
    # No case-insensitive duplicates
    lowered = [d.lower() for d in depts]
    assert len(lowered) == len(set(lowered))
    # Sorted asc (case-insensitive)
    assert lowered == sorted(lowered)


def test_meta_hods_returns_only_hod_users(super_token):
    r = requests.get(f"{BASE}/api/recruitment/meta/hods", headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    hods = r.json()["hods"]
    for h in hods:
        # name + email must be present, department may be empty
        assert h.get("email")
        assert h.get("name")


@pytest.fixture
def hod_with_typo_dept(super_token):
    """Create a HOD user whose department string CASING differs from the job's."""
    suffix = uuid.uuid4().hex[:5]
    email = f"hod_match_{suffix}@example.com"
    password = "TempPass@123"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email, "password": password, "name": "HOD CSE",
                            "role": "hod", "department": "CSE"},
                      headers=_h(super_token), timeout=10)
    assert r.status_code == 200, r.text
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": email, "password": password}, timeout=10)
    return {"email": email, "token": rl.json()["access_token"]}


def test_case_insensitive_dept_matching(super_token, hod_with_typo_dept):
    """HOD with department='CSE' must see applications where job.department='cse' (lowercase typo)."""
    suffix = uuid.uuid4().hex[:5]
    job = requests.post(f"{BASE}/api/recruitment/jobs",
                        json={"title": f"CaseMix {suffix}", "category": "Teaching",
                              "departments": ["cse"], "designation": "AP"},  # lowercase
                        headers=_h(super_token), timeout=10).json()
    try:
        bio = {"name": "Cand", "email": f"c_{suffix}@e.com", "phone1": "9999999999"}
        ra = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": bio, "selected_department": "cse"}, timeout=10)
        assert ra.status_code == 200
        app_id = ra.json()["application_id"]
        rq = requests.get(f"{BASE}/api/recruitment/queue/hod", headers=_h(hod_with_typo_dept["token"]), timeout=10)
        ids = [a["application_id"] for a in rq.json()]
        assert app_id in ids, "HOD with mixed-case dept must still see this candidate"
    finally:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_assigned_hod_overrides_dept_string(super_token):
    """A job pinned to a specific HOD by employee_id must reach that HOD even if dept strings don't match."""
    suffix = uuid.uuid4().hex[:5]
    # Create a HOD with a weird dept so dept-string would never match the job's dept
    email = f"pinhod_{suffix}@example.com"
    pwd = "TempPass@123"
    r = requests.post(f"{BASE}/api/admin/create-user",
                      json={"email": email, "password": pwd, "name": "Pinned HOD",
                            "role": "hod", "department": "ZZZUnrelated"},
                      headers=_h(super_token), timeout=10)
    assert r.status_code == 200
    # Discover the HOD's employee_id via meta endpoint
    hl = requests.get(f"{BASE}/api/recruitment/meta/hods", headers=_h(super_token), timeout=10).json()["hods"]
    me = next(h for h in hl if h["email"] == email)
    assert me["employee_id"], "Institute-admin flow should have auto-linked an employee record"
    pinned_emp_id = me["employee_id"]
    # Create a job in a TOTALLY DIFFERENT department but pin this HOD
    job = requests.post(f"{BASE}/api/recruitment/jobs",
                        json={"title": f"Pinned {suffix}", "category": "Teaching",
                              "departments": ["Mathematics"], "designation": "AP",
                              "assigned_hod_employee_id": pinned_emp_id},
                        headers=_h(super_token), timeout=10).json()
    try:
        bio = {"name": "X", "email": f"px_{suffix}@e.com", "phone1": "9999999999"}
        ra = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": bio, "selected_department": "Mathematics"}, timeout=10)
        assert ra.status_code == 200
        app_id = ra.json()["application_id"]
        # Log in as pinned HOD
        tok = requests.post(f"{BASE}/api/auth/login", json={"email": email, "password": pwd}, timeout=10).json()["access_token"]
        rq = requests.get(f"{BASE}/api/recruitment/queue/hod", headers=_h(tok), timeout=10)
        ids = [a["application_id"] for a in rq.json()]
        assert app_id in ids, "Pinned HOD must see the application even though dept strings differ"
    finally:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)


def test_hod_can_score_submitted_directly(super_token, hod_with_typo_dept):
    """HOD should be able to score a submitted application without HR-shortlist step."""
    suffix = uuid.uuid4().hex[:5]
    job = requests.post(f"{BASE}/api/recruitment/jobs",
                        json={"title": f"DirectScore {suffix}", "category": "Teaching",
                              "departments": ["CSE"], "designation": "AP"},
                        headers=_h(super_token), timeout=10).json()
    try:
        bio = {"name": "Y", "email": f"y_{suffix}@e.com", "phone1": "9999999999"}
        ra = requests.post(f"{BASE}/api/recruitment/public/jobs/{job['job_code']}/apply",
                           json={"biodata": bio, "selected_department": "CSE"}, timeout=10)
        app_id = ra.json()["application_id"]
        # Sanity: status is submitted
        st = requests.get(f"{BASE}/api/recruitment/applications/{app_id}", headers=_h(super_token), timeout=10).json()["status"]
        assert st == "submitted"
        # HOD scores directly from submitted -> hod_review
        rs = requests.put(f"{BASE}/api/recruitment/applications/{app_id}/hod-score",
                          json={"subject_knowledge": 8, "communication": 7, "board_work": 6,
                                "handling_queries": 7, "body_language": 8, "presentation": 7,
                                "remark": "OK"},
                          headers=_h(hod_with_typo_dept["token"]), timeout=10)
        assert rs.status_code == 200, rs.text
        new_status = rs.json().get("status")
        assert new_status == "hod_review"
    finally:
        requests.delete(f"{BASE}/api/recruitment/jobs/{job['job_id']}", headers=_h(super_token), timeout=10)
