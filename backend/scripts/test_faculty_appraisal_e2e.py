"""End-to-end check of the SGI Faculty Appraisal workflow against the live API."""
import json, os, sys, urllib.request

API = os.environ.get("API_BASE")
if not API:
    for line in open('/app/frontend/.env'):
        if line.startswith('REACT_APP_BACKEND_URL='):
            API = line.split('=', 1)[1].strip()
API = API.rstrip('/')


def call(method, path, token=None, body=None, expect=200):
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=60) as r:
            out, code = json.loads(r.read() or b'null'), r.status
    except urllib.error.HTTPError as e:
        out, code = (e.read().decode()[:400]), e.code
    ok = code == expect
    print(f"{'PASS' if ok else 'FAIL'} {method} {path} -> {code}"
          + ("" if ok else f"  {out}"))
    if not ok:
        sys.exit(1)
    return out


def login(email, pwd):
    d = call("POST", "/api/auth/login", body={"email": email, "password": pwd})
    return d["access_token"]


sa = login("sagar.chavan@sginstitute.in", "admin123")
emp = login("test_emp_bd_8d06f5@example.com", "emp123")
hod = login("hod.cs@sginstitute.in", "hod123")

print("\n-- meta")
meta = call("GET", "/api/faculty-appraisal/meta", sa)
assert len(meta["params"]) == 24, len(meta["params"])
assert sum(p["factor"] for p in meta["params"]) * 5 == 700
print("   24 params, factors x5 = 700 OK")

print("\n-- HR creates cycle")
cyc = call("POST", "/api/faculty-appraisal/cycles", sa, {
    "academic_year": "2024-25", "name": "E2E Faculty Appraisal 2024-25",
    "entity_id": "entity_a1b1dc51", "joined_on_or_before": "2024-04-01",
    "min_service_months": 6, "as_on_date": "2025-03-31"})
cid = cyc["cycle_id"]

print("\n-- eligibility")
el = call("GET", f"/api/faculty-appraisal/cycles/{cid}/eligible-employees", sa)
rows = {e["employee_id"]: e for e in el["employees"]}
assert "EMPE294D70E" in rows and rows["EMPE294D70E"]["eligible"], rows.get("EMPE294D70E")
assert "emp_test_hodcs" in rows and rows["emp_test_hodcs"]["eligible"]
late = [e for e in el["employees"] if not e["eligible"]]
print(f"   {len(el['employees'])} staff, {len(late)} ineligible by DOJ rule")

print("\n-- assign")
call("POST", f"/api/faculty-appraisal/cycles/{cid}/assign", sa,
     {"employee_ids": ["EMPE294D70E", "emp_test_hodcs"]})

forms = call("GET", f"/api/faculty-appraisal/forms?cycle_id={cid}", sa)
staff_form = next(f for f in forms if f["employee_id"] == "EMPE294D70E")
hod_form = next(f for f in forms if f["employee_id"] == "emp_test_hodcs")
assert hod_form["is_hod"] is True, "HOD form must be flagged is_hod"
print(f"   staff form {staff_form['form_id']}, hod form {hod_form['form_id']} (is_hod)")

print("\n-- staff sees only own form")
mine = call("GET", "/api/faculty-appraisal/forms", emp)
assert all(f["employee_id"] == "EMPE294D70E" for f in mine) and mine, [f["employee_id"] for f in mine]

print("\n-- staff saves draft + submits")
part_a = {"name": "Test Employee", "institute": "SG Junior College", "designation": "Assistant Professor",
          "department": "Computer Science", "theory_courses": [{"course": "Data Structures", "result_pct": "92"}],
          "strengths": ["Punctual", "Good rapport", "Result oriented"], "weaknesses": ["Public speaking", "", ""]}
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/save", emp, {"part_a": part_a})
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/submit", emp,
     {"part_a": part_a, "part_b": {"hod_name": "Test HOD CS", "admissions": [{"description": "Engineering F. Y.", "provisional": "12", "actual": "10"}]}})

print("\n-- HOD cannot be evaluated by HOD (director only)")
call("PUT", f"/api/faculty-appraisal/forms/{hod_form['form_id']}/evaluate", hod, {"params": []}, expect=403)

print("\n-- HOD evaluates staff form")
scores = [{"key": p["key"], "score": 4, "remark": ""} for p in meta["params"]]
r = call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/evaluate", hod,
         {"params": scores, "overall_remark": "Consistent performer"})
assert r["total_points"] == 560, r
assert r["eligible"] is True
print("   4 x every factor = 560/700, eligible OK")

print("\n-- staff cannot edit after submit")
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/save", emp, {"part_a": part_a}, expect=400)

print("\n-- HOD cannot do director approval")
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/director-approve", hod,
     {"decision": "recommended"}, expect=403)

print("\n-- director approval requires reasons when differing")
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/director-approve", sa,
     {"decision": "recommended", "agreement": "differ", "reasons": ""}, expect=400)

print("\n-- director approves")
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/director-approve", sa,
     {"decision": "recommended", "agreement": "agree", "remarks": "Recommended for increment"})

print("\n-- HR records of absence")
call("PUT", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/hr-absence", sa,
     {"cl": "6", "ml": "2", "lwp": "0", "late_marks": "3"})

print("\n-- report")
rep = call("GET", f"/api/faculty-appraisal/forms/{staff_form['form_id']}/report", sa)
f = rep["form"]
assert f["status"] == "approved"
assert f["evaluation"]["total_points"] == 560
assert f["director"]["decision"] == "recommended"
assert f["hr_absence"]["cl"] == "6"
assert f["part_a"]["theory_courses"][0]["course"] == "Data Structures"
print("   report contains staff form + Part II + director approval + HR absence OK")

print("\n-- HOD's own form: submit -> director evaluates -> director approves")
call("PUT", f"/api/faculty-appraisal/forms/{hod_form['form_id']}/submit", hod,
     {"part_a": {"name": "Test HOD CS", "designation": "HOD"}, "part_b": {}})
r2 = call("PUT", f"/api/faculty-appraisal/forms/{hod_form['form_id']}/evaluate", sa,
          {"params": [{"key": p["key"], "score": 3} for p in meta["params"]], "overall_remark": "Good"})
assert r2["total_points"] == 420 and r2["eligible"] is True, r2
call("PUT", f"/api/faculty-appraisal/forms/{hod_form['form_id']}/director-approve", sa,
     {"decision": "not_recommended", "agreement": "agree"})
hod_rep = call("GET", f"/api/faculty-appraisal/forms/{hod_form['form_id']}/report", sa)
assert hod_rep["form"]["director"]["decision"] == "not_recommended"
assert hod_rep["form"]["evaluation"]["evaluator_role"] == "super_admin"
print("   HOD flow evaluated by director OK (420/700 exactly at cutoff = eligible)")

print("\n-- return flow")
el2 = call("GET", f"/api/faculty-appraisal/cycles/{cid}/eligible-employees", sa)
print("\nALL FACULTY APPRAISAL E2E CHECKS PASSED")
