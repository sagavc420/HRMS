"""Quick check: XLSX generation for the UI-created template (TEST_UI Guru)."""
import io, requests
from dotenv import dotenv_values
from openpyxl import load_workbook
B = dotenv_values("/app/frontend/.env")["REACT_APP_BACKEND_URL"].rstrip("/")
s = requests.Session()
t = s.post(f"{B}/api/auth/login", json={"email": "sagar.chavan@sginstitute.in", "password": "admin123"}).json()["access_token"]
s.headers["Authorization"] = f"Bearer {t}"
r = s.get(f"{B}/api/salary-reports/salary-statement",
          params={"entity_id": "entity_a1b1dc51", "month": "2026-12", "employee_ids": "TESTST99A,TESTST99B"})
print(r.status_code, r.headers.get("content-type"))
wb = load_workbook(io.BytesIO(r.content))
print(wb.sheetnames)
for ws in wb:
    for row in ws.iter_rows(values_only=True):
        vals = [c for c in row if c not in (None, "")]
        if vals:
            print(ws.title, "|", vals)
