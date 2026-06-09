"""
Iter55 regression test — Auth resilience against transient backend errors.

Production users were being auto-logged-out and seeing empty recruitment data because
ProtectedRoute treated ANY non-OK response from /api/auth/me (including 502/503/network
blips from the ingress) as "not authenticated", wiping the token and redirecting to /login.

This test verifies the backend-side guarantee that:
1. /api/auth/me returns 200 with a valid token (happy path).
2. /api/auth/me returns 401 with an invalid/expired token (so the frontend correctly logs out
   only on a real auth failure).
3. The fix in /app/frontend/src/components/ProtectedRoute.js maps 401/403 → logout, everything
   else → keep session (we cannot simulate a 5xx from the backend in this test environment,
   but we document the expected behaviour for QA).

Run:  python -m pytest backend/tests/test_iter55_auth_resilience.py -v
"""
import os
import re
import pytest
import requests

API_BASE = os.environ.get("API_BASE") or os.environ.get("REACT_APP_BACKEND_URL")
if not API_BASE:
    try:
        with open("/app/frontend/.env") as f:
            for line in f:
                m = re.match(r"REACT_APP_BACKEND_URL=(.*)", line.strip())
                if m:
                    API_BASE = m.group(1).strip().strip('"').strip("'")
                    break
    except FileNotFoundError:
        pass

pytestmark = pytest.mark.skipif(not API_BASE, reason="No API base configured")


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(
        f"{API_BASE}/api/auth/login",
        json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def test_auth_me_returns_200_for_valid_token(admin_token):
    """Happy path — ProtectedRoute should keep the user logged in."""
    r = requests.get(
        f"{API_BASE}/api/auth/me",
        headers={"Authorization": f"Bearer {admin_token}"},
        timeout=30,
    )
    assert r.status_code == 200
    assert r.json().get("user_id")


def test_auth_me_returns_401_for_invalid_token():
    """A garbage token must return 401 (NOT 5xx). ProtectedRoute uses this signal to log out."""
    r = requests.get(
        f"{API_BASE}/api/auth/me",
        headers={"Authorization": "Bearer this.is.not.a.real.token"},
        timeout=30,
    )
    assert r.status_code in (401, 403), f"Expected 401/403 for bad token, got {r.status_code}"


def test_auth_me_returns_401_no_token():
    """Missing Authorization header → 401 (also a genuine signal to log out)."""
    r = requests.get(f"{API_BASE}/api/auth/me", timeout=30)
    assert r.status_code in (401, 403)


def test_token_long_lived():
    """Token expiry should be >= 1 hour so users aren't logged out from short JWT lifetimes.

    Decoding the JWT payload (not verifying the signature) is enough to assert this.
    """
    import base64, json, time
    r = requests.post(
        f"{API_BASE}/api/auth/login",
        json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"},
        timeout=30,
    )
    r.raise_for_status()
    token = r.json()["access_token"]
    payload_b64 = token.split(".")[1]
    # JWT base64 is url-safe and may lack padding
    payload_b64 += "=" * (-len(payload_b64) % 4)
    payload = json.loads(base64.urlsafe_b64decode(payload_b64))
    seconds_left = payload["exp"] - int(time.time())
    assert seconds_left > 3600, f"Token only valid for {seconds_left}s — should be much longer"
