"""Iteration 46 — Institute-admin login fix + scoped Branches view + Reset password.

Three changes verified here:
- /api/branches/tree is scoped to the caller's subtree for branch_admin
  (no leakage of other institutes' entity trees).
- /api/branches/consolidated-dashboard now permits branch_admin/principal/director
  and auto-scopes their dashboard to their own subtree.
- /api/branches/reset-institute-admin-password generates a fresh temp password
  (no `_` or `-`) and the admin can log in with it immediately.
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


@pytest.fixture
def fresh_institute(super_token):
    sfx = uuid.uuid4().hex[:5].upper()
    payload = {
        "institute": {"name": f"PI_{sfx}", "type": "University (UGC)", "code": f"PI{sfx}",
                      "city": "Atigre", "state": "Maharashtra"},
        "branches": [{"name": f"AtigreBr_{sfx}", "code": f"ATG{sfx}", "city": "Atigre"}],
        "admin": {"name": f"AtigreAdmin_{sfx}", "email": f"atigre_{sfx.lower()}@example.com"},
    }
    r = requests.post(f"{BASE}/api/branches/institute-with-branches",
                      json=payload, headers=_h(super_token), timeout=20)
    assert r.status_code == 200, r.text
    data = r.json()
    yield data
    # Cleanup
    for b in data["branches"]:
        requests.delete(f"{BASE}/api/entities/{b['entity_id']}", headers=_h(super_token), timeout=10)
    requests.delete(f"{BASE}/api/entities/{data['institute']['entity_id']}", headers=_h(super_token), timeout=10)


def test_wizard_password_avoids_confusable_chars(fresh_institute):
    pw = fresh_institute["admin"]["temp_password"]
    assert "_" not in pw, f"Password {pw!r} still contains underscore"
    assert "-" not in pw, f"Password {pw!r} still contains hyphen"
    assert pw.startswith("Inst@")


def test_institute_admin_can_login_with_temp_password(fresh_institute):
    creds = fresh_institute["admin"]
    r = requests.post(f"{BASE}/api/auth/login",
                      json={"email": creds["email"], "password": creds["temp_password"]}, timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["role"] == "branch_admin"


def test_admin_sees_only_own_subtree(fresh_institute):
    creds = fresh_institute["admin"]
    tok = requests.post(f"{BASE}/api/auth/login",
                       json={"email": creds["email"], "password": creds["temp_password"]},
                       timeout=10).json()["access_token"]
    r = requests.get(f"{BASE}/api/branches/tree", headers=_h(tok), timeout=10)
    assert r.status_code == 200
    roots = r.json()["roots"]
    # Should see ONLY their own institute as the single root
    assert len(roots) == 1
    assert roots[0]["entity_id"] == fresh_institute["institute"]["entity_id"]
    # ... with the branch as a child
    children = roots[0].get("children", [])
    assert len(children) == 1


def test_admin_consolidated_dashboard_scoped(fresh_institute):
    creds = fresh_institute["admin"]
    tok = requests.post(f"{BASE}/api/auth/login",
                       json={"email": creds["email"], "password": creds["temp_password"]},
                       timeout=10).json()["access_token"]
    r = requests.get(f"{BASE}/api/branches/consolidated-dashboard", headers=_h(tok), timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["scope_count"] == 2  # institute + 1 branch
    rows = data["breakdown"]
    eids = {b["entity_id"] for b in rows}
    assert fresh_institute["institute"]["entity_id"] in eids
    assert fresh_institute["branches"][0]["entity_id"] in eids


def test_reset_institute_admin_password_works(super_token, fresh_institute):
    inst_id = fresh_institute["institute"]["entity_id"]
    r = requests.post(f"{BASE}/api/branches/reset-institute-admin-password",
                      headers=_h(super_token), json={"entity_id": inst_id}, timeout=10)
    assert r.status_code == 200
    new_pw = r.json()["temp_password"]
    assert "_" not in new_pw and "-" not in new_pw
    # The admin can log in with the new password
    rl = requests.post(f"{BASE}/api/auth/login",
                       json={"email": fresh_institute["admin"]["email"], "password": new_pw}, timeout=10)
    assert rl.status_code == 200
    # And the OLD password no longer works
    rl2 = requests.post(f"{BASE}/api/auth/login",
                        json={"email": fresh_institute["admin"]["email"],
                              "password": fresh_institute["admin"]["temp_password"]}, timeout=10)
    assert rl2.status_code == 401


def test_reset_requires_super_admin(fresh_institute):
    creds = fresh_institute["admin"]
    tok = requests.post(f"{BASE}/api/auth/login",
                       json={"email": creds["email"], "password": creds["temp_password"]},
                       timeout=10).json()["access_token"]
    r = requests.post(f"{BASE}/api/branches/reset-institute-admin-password",
                      headers=_h(tok), json={"entity_id": fresh_institute["institute"]["entity_id"]},
                      timeout=10)
    assert r.status_code == 403
