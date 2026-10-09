"""Backend tests for /api/salary-reports/* (iteration 91)."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://talent-pipeline-65.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"
ENTITY = "entity_a1b1dc51"
MONTH = "2026-08"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{API}/auth/login",
                      json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"})
    assert r.status_code == 200, r.text
    tok = r.json().get("access_token")
    assert tok
    return tok


@pytest.fixture(scope="module")
def auth(token):
    return {"Authorization": f"Bearer {token}"}


def _is_xlsx(r):
    return r.headers.get("content-type", "").startswith(XLSX) and r.content[:2] == b"PK"


class TestAvailable:
    def test_available_200(self, auth):
        r = requests.get(f"{API}/salary-reports/available",
                         params={"entity_id": ENTITY, "month": MONTH, "include_descendants": "true"},
                         headers=auth)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "groups" in data and "entities" in data
        teaching = [g for g in data["groups"] if g["key"] == "Teaching"]
        assert teaching and teaching[0]["count"] >= 1
        assert isinstance(data["entities"], list)

    def test_available_missing_month_400(self, auth):
        r = requests.get(f"{API}/salary-reports/available",
                         params={"entity_id": ENTITY}, headers=auth)
        assert r.status_code == 400


class TestSalaryStatement:
    def test_default_200_xlsx(self, auth):
        r = requests.get(f"{API}/salary-reports/salary-statement",
                         params={"entity_id": ENTITY, "month": MONTH}, headers=auth)
        assert r.status_code == 200, r.text
        assert _is_xlsx(r)

    def test_teaching_200(self, auth):
        r = requests.get(f"{API}/salary-reports/salary-statement",
                         params={"entity_id": ENTITY, "month": MONTH, "category": "Teaching"},
                         headers=auth)
        assert r.status_code == 200, r.text
        assert _is_xlsx(r)

    def test_contract_404_expected(self, auth):
        r = requests.get(f"{API}/salary-reports/salary-statement",
                         params={"entity_id": ENTITY, "month": MONTH, "category": "Contract"},
                         headers=auth)
        assert r.status_code == 404


class TestOthers:
    def test_summary_200(self, auth):
        r = requests.get(f"{API}/salary-reports/summary",
                         params={"entity_id": ENTITY, "month": MONTH, "include_descendants": "true"},
                         headers=auth)
        assert r.status_code == 200, r.text
        assert _is_xlsx(r)

    def test_summary_missing_month_400(self, auth):
        r = requests.get(f"{API}/salary-reports/summary",
                         params={"entity_id": ENTITY}, headers=auth)
        assert r.status_code == 400

    def test_netpay_200(self, auth):
        r = requests.get(f"{API}/salary-reports/net-pay",
                         params={"entity_id": ENTITY, "month": MONTH}, headers=auth)
        assert r.status_code == 200, r.text
        assert _is_xlsx(r)

    def test_pf_200_or_404(self, auth):
        r = requests.get(f"{API}/salary-reports/pf",
                         params={"entity_id": ENTITY, "month": MONTH}, headers=auth)
        assert r.status_code in (200, 404), r.text
        if r.status_code == 200:
            assert _is_xlsx(r)

    def test_pt_200_or_404(self, auth):
        r = requests.get(f"{API}/salary-reports/pt",
                         params={"entity_id": ENTITY, "month": MONTH}, headers=auth)
        assert r.status_code in (200, 404), r.text
        if r.status_code == 200:
            assert _is_xlsx(r)

    def test_workbook_200(self, auth):
        r = requests.get(f"{API}/salary-reports/workbook",
                         params={"entity_id": ENTITY, "month": MONTH, "include_descendants": "true"},
                         headers=auth)
        assert r.status_code == 200, r.text
        assert _is_xlsx(r)
        # Confirm it is a valid workbook with SUMMARY sheet
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(r.content), read_only=True)
        names_upper = [n.upper() for n in wb.sheetnames]
        assert "SUMMARY" in names_upper
        assert len(wb.sheetnames) >= 2


class TestAuthGuard:
    def test_no_auth_401_403(self):
        for ep in ["available", "salary-statement", "summary", "net-pay", "pf", "pt", "workbook"]:
            r = requests.get(f"{API}/salary-reports/{ep}",
                             params={"entity_id": ENTITY, "month": MONTH})
            assert r.status_code in (401, 403), f"{ep} -> {r.status_code}"
