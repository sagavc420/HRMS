"""Iter80 UI seed: give the test employee a live comp-off credit and a PENDING comp-off request."""
import os, sys
from datetime import datetime, timedelta, timezone
import requests
from dotenv import dotenv_values

BASE = (os.environ.get("REACT_APP_BACKEND_URL") or dotenv_values("/app/frontend/.env")["REACT_APP_BACKEND_URL"]).rstrip("/")
API = f"{BASE}/api"
EMP_ID = "EMPE294D70E"
TODAY = datetime.now(timezone.utc).date()


def login(email, pw):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": pw}, timeout=60)
    r.raise_for_status()
    t = r.json().get("access_token") or r.json().get("token")
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {t}", "Content-Type": "application/json"})
    return s


admin = login("sagar.chavan@sginstitute.in", "admin123")
emp = login("test_emp_bd_8d06f5@example.com", "empNew78!")

r = admin.put(f"{API}/employees/{EMP_ID}/leave-balance",
              params={"leave_type": "Compensatory Off", "add_days": 1,
                      "comp_off_date": (TODAY - timedelta(days=1)).isoformat(),
                      "reason": "TEST_iter80 UI credit"}, timeout=60)
print("credit:", r.status_code, r.text[:200])

lv = admin.get(f"{API}/leaves", params={"employee_id": EMP_ID}, timeout=60).json()
rows = lv if isinstance(lv, list) else lv.get("leaves", [])
taken = {(x.get("start_date") or "")[:10] for x in rows if x.get("employee_id") == EMP_ID and x.get("status") not in ("rejected", "cancelled")}
start = next((TODAY + timedelta(days=i)).isoformat() for i in range(100, 200)
             if (TODAY + timedelta(days=i)).isoformat() not in taken)
emp_doc = admin.get(f"{API}/employees/{EMP_ID}", timeout=60).json()
r = emp.post(f"{API}/leaves", json={"employee_id": EMP_ID, "entity_id": emp_doc.get("entity_id"),
                                    "leave_type": "Compensatory Off", "start_date": start,
                                    "end_date": start, "days": 1,
                                    "reason": "TEST_iter80 UI pending comp-off"}, timeout=60)
print("apply:", r.status_code, r.text[:300])
print("PENDING_DATE", start)
bal = admin.get(f"{API}/leaves/balance/{EMP_ID}", timeout=60).json()
print("balance:", [b for b in bal if "ompensatory" in b["leave_type"]])
