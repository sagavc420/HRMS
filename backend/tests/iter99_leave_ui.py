"""Create a 1-day CL pending leave for TESTST99A (CL total 5) and print leave_id + balance; or show balance."""
import sys, requests
from dotenv import dotenv_values
B = dotenv_values("/app/frontend/.env")["REACT_APP_BACKEND_URL"].rstrip("/")
s = requests.Session()
t = s.post(f"{B}/api/auth/login", json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}).json()["access_token"]
s.headers["Authorization"] = f"Bearer {t}"
EMP = sys.argv[2] if len(sys.argv) > 2 else "TESTST99A"
if sys.argv[1] == "create":
    s.put(f"{B}/api/employees/{EMP}/leave-balances", json={
        "balances": [{"leave_type": "Casual Leave", "total": 5, "employee_visible": True}], "reason": "iter99"})
    r = s.post(f"{B}/api/leaves", json={"employee_id": EMP, "leave_type": "Casual Leave",
               "start_date": "2026-12-09", "end_date": "2026-12-09", "total_days": 1, "days": 1,
               "entity_id": "entity_a1b1dc51", "reason": "iter99 UI partial"})
    print("LEAVE", r.status_code, r.json().get("leave_id"))
bal = s.get(f"{B}/api/leaves/balance/{EMP}").json()
print("CL", [(x.get("used"), x.get("balance")) for x in bal if x.get("leave_type") == "Casual Leave"])
lv = [x for x in s.get(f"{B}/api/leaves").json() if x.get("employee_id") == EMP]
for x in lv:
    print({k: x.get(k) for k in ("leave_id", "status", "paid_days", "unpaid_days", "lwp", "partial_approval")})
