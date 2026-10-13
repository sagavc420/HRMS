"""Backend tests for per-role module hiding (RBAC enforcement).

Covers:
- GET /api/roles (system roles include hidden_modules + default_permissions + is_customized)
- GET /api/role-modules (14 hideable modules)
- PUT /api/roles/builtin/hod with hidden_modules=['payroll'] persists
- Permission stripping: HOD login shows no payroll.* permissions after hide
- GET /api/payroll returns 403 for HOD after hide
- Super admin role is protected (PUT /api/roles/builtin/super_admin -> 400)
- POST /api/roles/builtin/hod/reset restores defaults
- After reset, HOD gets payroll.view back and /api/payroll works again
"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")

ADMIN_EMAIL = "sagar.chavan@sginstitute.in"
ADMIN_PASS = "admin123"
HOD_EMAIL = "hod.cs@sginstitute.in"
HOD_PASS = "hod123"


def _login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=20)
    assert r.status_code == 200, f"login failed for {email}: {r.status_code} {r.text}"
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def admin_token():
    return _login(ADMIN_EMAIL, ADMIN_PASS)


@pytest.fixture(scope="module")
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture(scope="module", autouse=True)
def _cleanup_hod_role():
    """Ensure HOD role is reset to defaults at module end regardless of failures."""
    yield
    try:
        tok = _login(ADMIN_EMAIL, ADMIN_PASS)
        requests.post(
            f"{BASE_URL}/api/roles/builtin/hod/reset",
            headers={"Authorization": f"Bearer {tok}"},
            timeout=15,
        )
    except Exception as e:
        print(f"cleanup error: {e}")


def test_role_modules_list(admin_headers):
    r = requests.get(f"{BASE_URL}/api/role-modules", headers=admin_headers, timeout=15)
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert len(data) == 14, f"expected 14 modules, got {len(data)}"
    keys = {m["key"] for m in data}
    assert "payroll" in keys
    assert "leaves" in keys


def test_get_roles_includes_system_fields(admin_headers):
    r = requests.get(f"{BASE_URL}/api/roles", headers=admin_headers, timeout=15)
    assert r.status_code == 200
    body = r.json()
    assert "system_roles" in body and "custom_roles" in body
    hod = next((x for x in body["system_roles"] if x["code"] == "hod"), None)
    assert hod is not None
    assert "hidden_modules" in hod
    assert "default_permissions" in hod
    assert "is_customized" in hod
    assert hod["is_system_role"] is True


def test_super_admin_role_protected(admin_headers):
    r = requests.put(
        f"{BASE_URL}/api/roles/builtin/super_admin",
        headers=admin_headers,
        json={"hidden_modules": ["payroll"]},
        timeout=15,
    )
    assert r.status_code == 400, f"expected 400, got {r.status_code}: {r.text}"


def test_hide_payroll_for_hod_and_enforce(admin_headers):
    # 1. Hide payroll for HOD
    r = requests.put(
        f"{BASE_URL}/api/roles/builtin/hod",
        headers=admin_headers,
        json={"hidden_modules": ["payroll"]},
        timeout=15,
    )
    assert r.status_code == 200, f"PUT hod failed: {r.status_code} {r.text}"

    # 2. Verify persistence via GET /api/roles
    r = requests.get(f"{BASE_URL}/api/roles", headers=admin_headers, timeout=15)
    hod = next(x for x in r.json()["system_roles"] if x["code"] == "hod")
    assert "payroll" in hod["hidden_modules"]
    assert hod["is_customized"] is True

    # 3. Login as HOD and verify payroll perms are stripped
    hod_tok = _login(HOD_EMAIL, HOD_PASS)
    me = requests.get(f"{BASE_URL}/api/auth/me", headers={"Authorization": f"Bearer {hod_tok}"}, timeout=15)
    assert me.status_code == 200
    perms = me.json().get("permissions", [])
    payroll_perms = [p for p in perms if p.startswith("payroll.")]
    assert payroll_perms == [], f"expected no payroll.* perms, got {payroll_perms}"
    hidden = me.json().get("hidden_modules", [])
    assert "payroll" in hidden

    # 4. GET /api/payroll returns 403
    r = requests.get(f"{BASE_URL}/api/payroll", headers={"Authorization": f"Bearer {hod_tok}"}, timeout=15)
    assert r.status_code == 403, f"expected 403 payroll, got {r.status_code}: {r.text[:200]}"

    # 5. Non-hidden endpoint still works (leaves)
    r = requests.get(f"{BASE_URL}/api/leaves", headers={"Authorization": f"Bearer {hod_tok}"}, timeout=15)
    assert r.status_code in (200, 201), f"leaves should still work, got {r.status_code}"


def test_reset_hod_role_restores_payroll(admin_headers):
    # Ensure it's hidden first (from previous test or set here)
    requests.put(
        f"{BASE_URL}/api/roles/builtin/hod",
        headers=admin_headers,
        json={"hidden_modules": ["payroll"]},
        timeout=15,
    )
    # Reset
    r = requests.post(f"{BASE_URL}/api/roles/builtin/hod/reset", headers=admin_headers, timeout=15)
    assert r.status_code == 200

    # Verify
    r = requests.get(f"{BASE_URL}/api/roles", headers=admin_headers, timeout=15)
    hod = next(x for x in r.json()["system_roles"] if x["code"] == "hod")
    assert hod["hidden_modules"] == []
    assert hod["is_customized"] is False

    # HOD login should have payroll.view back
    hod_tok = _login(HOD_EMAIL, HOD_PASS)
    me = requests.get(f"{BASE_URL}/api/auth/me", headers={"Authorization": f"Bearer {hod_tok}"}, timeout=15)
    perms = me.json().get("permissions", [])
    assert "payroll.view" in perms

    # /api/payroll should no longer 403
    r = requests.get(f"{BASE_URL}/api/payroll", headers={"Authorization": f"Bearer {hod_tok}"}, timeout=15)
    assert r.status_code != 403, f"payroll should work after reset, got {r.status_code}"


def test_invalid_module_rejected(admin_headers):
    r = requests.put(
        f"{BASE_URL}/api/roles/builtin/hod",
        headers=admin_headers,
        json={"hidden_modules": ["not_a_real_module"]},
        timeout=15,
    )
    assert r.status_code == 400
