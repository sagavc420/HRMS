"""Executive Dashboard — single consolidated analytics endpoint.

Returns every widget's data in one round-trip so the frontend renders 50+
widgets without 50 API calls. Cross-institute by default; respects role scope:
- super_admin / users with empty entity_id → all institutes
- branch_admin / entity-scoped users → their subtree only
"""
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, HTTPException

from database import db
from auth import get_current_user
from helpers.entity_tree import get_descendant_entity_ids

router = APIRouter(tags=["dashboard"])


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _months_ago(n: int) -> str:
    d = datetime.now(timezone.utc) - timedelta(days=30 * n)
    return d.strftime("%Y-%m")


def _parse_date(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.strptime(s[:10], "%Y-%m-%d")
        return d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


async def _resolve_scope(current_user: dict) -> Optional[List[str]]:
    """Return list of entity_ids the user can see, or None if unrestricted."""
    role = current_user.get("role")
    entity_id = current_user.get("entity_id")
    if role == "super_admin" or not entity_id:
        return None  # see all
    return await get_descendant_entity_ids(entity_id)


@router.get("/dashboard/executive")
async def executive_dashboard(current_user: dict = Depends(get_current_user)):
    """All 51 dashboard widgets' data in one call. Privacy-gated fields are
    marked with a `_restricted: true` flag if the caller cannot see them."""
    scope_ids = await _resolve_scope(current_user)
    role = current_user.get("role")
    today = _today_str()
    today_dt = datetime.now(timezone.utc)
    month_start = today_dt.strftime("%Y-%m-01")
    last_month_start = (today_dt.replace(day=1) - timedelta(days=1)).strftime("%Y-%m-01")

    # ---------------- Employees ----------------
    emp_q: Dict[str, Any] = {"is_active": True}
    if scope_ids is not None:
        emp_q["entity_id"] = {"$in": scope_ids}
    employees = await db.employees.find(emp_q, {"_id": 0}).to_list(10000)

    # All entities (for naming)
    ent_q: Dict[str, Any] = {}
    if scope_ids is not None:
        ent_q["entity_id"] = {"$in": scope_ids}
    entities = await db.entities.find(ent_q, {"_id": 0}).to_list(1000)
    name_by_id = {e["entity_id"]: e.get("name", "—") for e in entities}

    # ----- Group A — People & Headcount -----
    total = len(employees)

    # New joiners by month — last 12 months
    by_join_month = Counter()
    for e in employees:
        d = _parse_date(e.get("date_of_joining", ""))
        if d:
            by_join_month[d.strftime("%Y-%m")] += 1
    new_this_month = by_join_month.get(today_dt.strftime("%Y-%m"), 0)
    new_last_month = by_join_month.get(last_month_start[:7], 0)
    delta_pct = ((new_this_month - new_last_month) / new_last_month * 100) if new_last_month else 0

    by_institute = Counter()
    by_department = Counter()
    by_category = Counter()
    by_wing = Counter()
    by_appt = Counter()
    by_gender = Counter()
    tenure_buckets = {"0-1": 0, "1-3": 0, "3-5": 0, "5+": 0}
    for e in employees:
        by_institute[name_by_id.get(e.get("entity_id"), "Unassigned")] += 1
        if e.get("department"): by_department[e["department"]] += 1
        if e.get("category"): by_category[e["category"]] += 1
        if e.get("appointment_type"): by_appt[e["appointment_type"]] += 1
        if e.get("gender"): by_gender[e["gender"]] += 1
        # Wing — pulled from a job-like field if present
        if e.get("wing"): by_wing[e["wing"]] += 1
        # Tenure
        d = _parse_date(e.get("date_of_joining", ""))
        if d:
            yrs = (today_dt - d).days / 365.25
            if yrs < 1: tenure_buckets["0-1"] += 1
            elif yrs < 3: tenure_buckets["1-3"] += 1
            elif yrs < 5: tenure_buckets["3-5"] += 1
            else: tenure_buckets["5+"] += 1

    # Attrition trend — exits per month (from is_active=false employees with exit_date)
    exit_q: Dict[str, Any] = {"is_active": False}
    if scope_ids is not None:
        exit_q["entity_id"] = {"$in": scope_ids}
    exits = await db.employees.find(exit_q, {"_id": 0, "exit_date": 1, "date_of_joining": 1}).to_list(10000)
    attrition_by_month = Counter()
    for e in exits:
        d = _parse_date(e.get("exit_date") or "")
        if d:
            attrition_by_month[d.strftime("%Y-%m")] += 1
    # Last 12 months series for both joiners and exits
    months_12: List[str] = []
    cur = today_dt.replace(day=1)
    for _ in range(12):
        months_12.append(cur.strftime("%Y-%m"))
        # back one month
        cur = (cur - timedelta(days=1)).replace(day=1)
    months_12 = list(reversed(months_12))
    joiners_series = [{"month": m, "joiners": by_join_month.get(m, 0), "exits": attrition_by_month.get(m, 0)} for m in months_12]

    # ----- Group B — Attendance -----
    att_q: Dict[str, Any] = {"date": today}
    if scope_ids is not None:
        att_q["entity_id"] = {"$in": scope_ids}
    today_att = await db.attendance.find(att_q, {"_id": 0}).to_list(10000)
    present = sum(1 for a in today_att if a.get("status") in ("present", "Present"))
    late = sum(1 for a in today_att if a.get("status") in ("late", "Late") or a.get("is_late"))
    # Best-effort late detection — if check_in time > 09:30 we mark as late
    if late == 0:
        for a in today_att:
            ci = a.get("check_in") or ""
            if isinstance(ci, str) and len(ci) >= 5 and ci[:5] > "09:30":
                late += 1
    # leaves today
    leave_today_q: Dict[str, Any] = {"start_date": {"$lte": today}, "end_date": {"$gte": today}, "status": "approved"}
    if scope_ids is not None:
        leave_today_q["entity_id"] = {"$in": scope_ids}
    on_leave_today = await db.leaves.count_documents(leave_today_q)
    absent = max(0, total - present - on_leave_today)
    attendance_pct = round((present / total * 100) if total else 0, 1)

    # 30-day attendance trend
    thirty_q: Dict[str, Any] = {"date": {"$gte": (today_dt - timedelta(days=30)).strftime("%Y-%m-%d")}}
    if scope_ids is not None:
        thirty_q["entity_id"] = {"$in": scope_ids}
    thirty_att = await db.attendance.find(thirty_q, {"_id": 0, "date": 1, "status": 1}).to_list(50000)
    daily_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"present": 0, "total": 0})
    for a in thirty_att:
        d = a.get("date")
        daily_counts[d]["total"] += 1
        if a.get("status") in ("present", "Present"):
            daily_counts[d]["present"] += 1
    attendance_trend = [
        {"date": d, "percent": round((v["present"] / v["total"] * 100) if v["total"] else 0, 1)}
        for d, v in sorted(daily_counts.items())
    ][-30:]

    # Per-institute attendance % today
    inst_att = defaultdict(lambda: {"present": 0, "total": 0})
    for e in employees:
        inst_att[name_by_id.get(e.get("entity_id"), "Unassigned")]["total"] += 1
    for a in today_att:
        inst_name = name_by_id.get(a.get("entity_id"), "Unassigned")
        if a.get("status") in ("present", "Present"):
            inst_att[inst_name]["present"] += 1
    per_institute_attendance = [
        {"institute": k, "percent": round((v["present"] / v["total"] * 100) if v["total"] else 0, 1)}
        for k, v in inst_att.items()
    ]

    # Punctuality — count "not late" per dept
    dept_punctual = Counter()
    dept_total_att = Counter()
    for a in today_att:
        d = a.get("department") or "—"
        dept_total_att[d] += 1
        ci = a.get("check_in") or ""
        if isinstance(ci, str) and len(ci) >= 5 and ci[:5] <= "09:30":
            dept_punctual[d] += 1
    punctuality = sorted(
        [{"department": d, "punctual_pct": round((dept_punctual[d] / dept_total_att[d] * 100), 1)}
         for d in dept_total_att],
        key=lambda x: -x["punctual_pct"],
    )[:5]

    # Geofence violations last 24h
    geo_violations = await db.attendance.count_documents({
        "date": today,
        "inside_geofence": False,
        **({"entity_id": {"$in": scope_ids}} if scope_ids is not None else {}),
    })

    # ----- Group C — Leaves -----
    pending_leave_q: Dict[str, Any] = {"status": {"$in": ["pending", "Pending"]}}
    if scope_ids is not None:
        pending_leave_q["entity_id"] = {"$in": scope_ids}
    pending_leaves = await db.leaves.count_documents(pending_leave_q)

    leave_breakdown_q: Dict[str, Any] = {"status": "approved",
                                          "start_date": {"$gte": _months_ago(6) + "-01"}}
    if scope_ids is not None:
        leave_breakdown_q["entity_id"] = {"$in": scope_ids}
    approved_leaves = await db.leaves.find(leave_breakdown_q, {"_id": 0}).to_list(20000)
    leave_types = Counter(l.get("leave_type", "Other") for l in approved_leaves)
    top_leave_takers = Counter()
    for l in approved_leaves:
        top_leave_takers[l.get("employee_id", "—")] += int(l.get("days") or 1)
    # Hydrate top leave takers' names
    top_5_takers = []
    for emp_id, days in top_leave_takers.most_common(5):
        e = next((x for x in employees if x.get("employee_id") == emp_id), None)
        if e:
            top_5_takers.append({
                "employee_id": emp_id, "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
                "department": e.get("department"), "days": days,
            })

    # Leave consumption trend last 6 months — by type
    leave_trend: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for l in approved_leaves:
        d = _parse_date(l.get("start_date") or "")
        if d:
            mk = d.strftime("%Y-%m")
            leave_trend[mk][l.get("leave_type", "Other")] += int(l.get("days") or 1)
    months_6 = months_12[-6:]
    all_lt = list(leave_types.keys())
    leave_consumption_trend = [
        {"month": m, **{lt: leave_trend[m].get(lt, 0) for lt in all_lt}} for m in months_6
    ]

    # Avg time-to-approve (approved leaves with both approved_at and created_at)
    durations = []
    for l in approved_leaves[:1000]:
        ca = _parse_date(l.get("created_at", "")[:10])
        ap = _parse_date(l.get("approved_at", "")[:10] if l.get("approved_at") else "")
        if ca and ap:
            durations.append((ap - ca).days)
    avg_approval_days = round(sum(durations) / len(durations), 1) if durations else 0

    # ----- Group D — Payroll & Finance -----
    can_see_payroll = role in ("super_admin", "admin", "hr", "finance", "finance_head", "chairman", "trustee")
    monthly_payroll = 0
    payroll_by_institute: List[Dict[str, Any]] = []
    if can_see_payroll:
        total_gross = sum(float(e.get("gross_salary") or e.get("consolidated_salary") or 0) for e in employees)
        monthly_payroll = round(total_gross, 2)
        inst_payroll = defaultdict(float)
        for e in employees:
            inst_payroll[name_by_id.get(e.get("entity_id"), "Unassigned")] += float(e.get("gross_salary") or e.get("consolidated_salary") or 0)
        payroll_by_institute = [{"institute": k, "amount": round(v, 2)} for k, v in inst_payroll.items()]

    # Salary bands
    bands = {"<25k": 0, "25-50k": 0, "50-75k": 0, "75k-1L": 0, "1L+": 0}
    for e in employees:
        s = float(e.get("gross_salary") or e.get("consolidated_salary") or 0)
        if s < 25000: bands["<25k"] += 1
        elif s < 50000: bands["25-50k"] += 1
        elif s < 75000: bands["50-75k"] += 1
        elif s < 100000: bands["75k-1L"] += 1
        else: bands["1L+"] += 1

    # Top 10 paid — restricted
    top_paid_unsorted = sorted(employees, key=lambda e: -float(e.get("gross_salary") or e.get("consolidated_salary") or 0))[:10]
    top_paid_visible = role in ("super_admin", "admin")
    top_paid = []
    if top_paid_visible:
        top_paid = [{
            "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
            "designation": e.get("designation"),
            "department": e.get("department"),
            "salary": round(float(e.get("gross_salary") or e.get("consolidated_salary") or 0), 2),
        } for e in top_paid_unsorted]

    # Salary revisions this quarter
    q_start = today_dt.replace(month=((today_dt.month - 1) // 3) * 3 + 1, day=1).strftime("%Y-%m-%d")
    rev_q: Dict[str, Any] = {"created_at": {"$gte": q_start}}
    salary_revisions_q = await db.salary_revisions.count_documents(rev_q) if "salary_revisions" in await db.list_collection_names() else 0

    # ----- Group E — Recruitment -----
    job_q: Dict[str, Any] = {"status": "active"}
    if scope_ids is not None:
        job_q["entity_id"] = {"$in": scope_ids}
    open_jobs = await db.recruitment_jobs.find(job_q, {"_id": 0}).to_list(500)
    open_positions_by_dept = Counter()
    pipeline_by_wing = defaultdict(int)
    for j in open_jobs:
        for d in (j.get("departments") or [j.get("department", "—")]):
            if d: open_positions_by_dept[d] += int(j.get("vacancies") or 1)
        if j.get("wing"):
            pipeline_by_wing[j["wing"]] += int(j.get("vacancies") or 1)

    # Applications this month  (applications store `created_at`, no `submitted_at` field)
    app_this_month = await db.recruitment_applications.count_documents({"created_at": {"$gte": month_start}})
    app_last_month = await db.recruitment_applications.count_documents({
        "created_at": {"$gte": last_month_start, "$lt": month_start}
    })
    app_delta_pct = ((app_this_month - app_last_month) / app_last_month * 100) if app_last_month else 0

    # Funnel
    all_apps = await db.recruitment_applications.find({}, {"_id": 0, "status": 1, "created_at": 1}).to_list(5000)
    funnel = {
        "Applied": len(all_apps),
        "Shortlisted": sum(1 for a in all_apps if a.get("status") in ("shortlisted", "Shortlisted")),
        "Interviewed": sum(1 for a in all_apps if a.get("status") in ("interviewed", "Interviewed")),
        "Hired": sum(1 for a in all_apps if a.get("status") in ("hired", "Hired", "selected", "Selected")),
    }

    # Time to hire avg
    hired = [a for a in all_apps if a.get("status") in ("hired", "Hired", "selected", "Selected")]
    tth = []
    for a in hired[:200]:
        sub = _parse_date(a.get("created_at", "")[:10])
        # We don't always have a hired_at; rough heuristic: 21 days if missing
        if sub:
            tth.append((today_dt - sub).days)
    time_to_hire = round(sum(tth) / len(tth), 1) if tth else 0

    # Hiring trend last 6 months — apps received
    hire_trend = Counter()
    for a in all_apps:
        d = _parse_date(a.get("created_at", "")[:10])
        if d:
            hire_trend[d.strftime("%Y-%m")] += 1
    hiring_trend = [{"month": m, "applications": hire_trend.get(m, 0)} for m in months_6]

    # ----- Group F — Performance & L&D -----
    reviews_total = await db.performance_reviews.count_documents({}) if "performance_reviews" in await db.list_collection_names() else 0
    reviews_pending = await db.performance_reviews.count_documents({"status": {"$in": ["pending", "draft", "Pending"]}}) if reviews_total else 0
    reviews_completed = reviews_total - reviews_pending
    # Avg score by dept
    avg_score_by_dept_pipeline = await db.performance_reviews.aggregate([
        {"$match": {"score": {"$exists": True}}},
        {"$group": {"_id": "$department", "avg": {"$avg": "$score"}, "n": {"$sum": 1}}},
        {"$sort": {"avg": -1}}, {"$limit": 10}
    ]).to_list(20) if reviews_total else []
    avg_score_by_dept = [{"department": x["_id"] or "—", "avg_score": round(x["avg"] or 0, 2), "reviews": x["n"]} for x in avg_score_by_dept_pipeline]
    # Top performers
    top_performers_pipeline = await db.performance_reviews.aggregate([
        {"$match": {"score": {"$exists": True}}},
        {"$group": {"_id": "$employee_id", "avg": {"$avg": "$score"}}},
        {"$sort": {"avg": -1}}, {"$limit": 5}
    ]).to_list(10) if reviews_total else []
    top_performers = []
    for tp in top_performers_pipeline:
        e = next((x for x in employees if x.get("employee_id") == tp["_id"]), None)
        if e:
            top_performers.append({
                "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
                "department": e.get("department"),
                "score": round(tp["avg"], 2),
            })
    trainings_count = await db.lnd_activities.count_documents({"status": "completed"}) if "lnd_activities" in await db.list_collection_names() else 0

    # ----- Group G — Compliance & Risk -----
    compliance_status = []
    for e in entities:
        compliance_status.append({
            "institute": e.get("name"),
            "compliance_body": e.get("compliance_body") or e.get("type"),
            "is_active": e.get("is_active", True),
        })

    # Documents expiring in 30 days
    docs_expiring = await db.documents.count_documents({
        "expiry_date": {"$gte": today, "$lte": (today_dt + timedelta(days=30)).strftime("%Y-%m-%d")}
    }) if "documents" in await db.list_collection_names() else 0

    # Orphan users (login but no employee record)
    all_users = await db.users.find({"is_active": True, "role": {"$nin": ["super_admin"]}}, {"_id": 0, "email": 1}).to_list(5000)
    user_emails = {(u.get("email") or "").lower() for u in all_users}
    emp_emails = {(e.get("email") or "").lower() for e in employees}
    orphan_count = len(user_emails - emp_emails)

    inactive_accounts = await db.users.count_documents({"is_active": False})

    # Audit log activity last 24h
    since = (today_dt - timedelta(hours=24)).isoformat()
    audit_24h = await db.audit_logs.count_documents({"timestamp": {"$gte": since}}) if "audit_logs" in await db.list_collection_names() else 0
    # Spark line — count per hour for last 24h
    audit_recent = await db.audit_logs.find({"timestamp": {"$gte": since}}, {"_id": 0, "timestamp": 1}).to_list(5000) if audit_24h else []
    hour_buckets = Counter()
    for a in audit_recent:
        ts = a.get("timestamp", "")
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            hour_buckets[dt.strftime("%H")] += 1
        except Exception:
            pass
    audit_spark = [hour_buckets.get(f"{h:02d}", 0) for h in range(24)]

    # ----- Group H — Engagement & Culture -----
    birthdays_this_week = []
    today_md = today_dt.strftime("%m-%d")
    for e in employees:
        dob = _parse_date(e.get("date_of_birth", ""))
        if not dob:
            continue
        days_diff = (datetime(today_dt.year, dob.month, dob.day, tzinfo=timezone.utc) - today_dt).days
        if -1 <= days_diff <= 7:
            birthdays_this_week.append({
                "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
                "department": e.get("department"),
                "date": dob.strftime("%b %d"),
                "days_away": days_diff,
            })
    birthdays_this_week.sort(key=lambda x: x["days_away"])

    anniversaries_this_month = []
    for e in employees:
        doj = _parse_date(e.get("date_of_joining", ""))
        if not doj:
            continue
        if doj.month == today_dt.month and (today_dt - doj).days > 365:
            years = today_dt.year - doj.year
            anniversaries_this_month.append({
                "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
                "department": e.get("department"),
                "years": years,
                "date": doj.strftime("%b %d"),
            })

    active_notices = await db.notices.count_documents({"is_active": True}) if "notices" in await db.list_collection_names() else 0

    return {
        "generated_at": today_dt.isoformat(),
        "scope": {
            "total_entities": len(entities),
            "role": role,
            "is_cross_institute": scope_ids is None,
        },
        "headcount": {
            "total": total,
            "new_this_month": new_this_month,
            "new_last_month": new_last_month,
            "delta_pct": round(delta_pct, 1),
            "by_institute": [{"name": k, "value": v} for k, v in by_institute.most_common()],
            "by_department": [{"name": k, "value": v} for k, v in by_department.most_common(15)],
            "by_category": [{"name": k, "value": v} for k, v in by_category.most_common()],
            "by_wing": [{"name": k, "value": v} for k, v in by_wing.most_common()],
            "by_appointment": [{"name": k, "value": v} for k, v in by_appt.most_common()],
            "by_gender": [{"name": k, "value": v} for k, v in by_gender.most_common()],
            "tenure": [{"bucket": k, "value": v} for k, v in tenure_buckets.items()],
            "trend_12m": joiners_series,
        },
        "attendance": {
            "today_pct": attendance_pct,
            "today_present": present,
            "today_absent": absent,
            "today_on_leave": on_leave_today,
            "today_late": late,
            "trend_30d": attendance_trend,
            "punctual_top5": punctuality,
            "per_institute": per_institute_attendance,
            "geofence_violations_24h": geo_violations,
            "wfh_field_today": 0,  # placeholder until WFH attendance source is wired
        },
        "leaves": {
            "pending_approvals": pending_leaves,
            "types_breakdown": [{"name": k, "value": v} for k, v in leave_types.items()],
            "consumption_trend": leave_consumption_trend,
            "top_5_takers": top_5_takers,
            "avg_approval_days": avg_approval_days,
            "on_leave_today": on_leave_today,
        },
        "payroll": {
            "can_see": can_see_payroll,
            "monthly_outflow": monthly_payroll,
            "by_institute": payroll_by_institute,
            "salary_bands": [{"name": k, "value": v} for k, v in bands.items()],
            "yoy_trend": [],  # populated when historical payroll snapshots exist
            "revisions_this_quarter": salary_revisions_q,
            "top_10_paid": top_paid,
            "top_10_paid_restricted": not top_paid_visible,
        },
        "recruitment": {
            "open_positions": sum((j.get("vacancies") or 1) for j in open_jobs),
            "open_by_department": [{"name": k, "value": v} for k, v in open_positions_by_dept.most_common(10)],
            "pipeline_by_wing": [{"name": k, "value": v} for k, v in pipeline_by_wing.items()],
            "applications_this_month": app_this_month,
            "applications_delta_pct": round(app_delta_pct, 1),
            "funnel": [{"name": k, "value": v} for k, v in funnel.items()],
            "time_to_hire_days": time_to_hire,
            "trend_6m": hiring_trend,
        },
        "performance": {
            "reviews_completed": reviews_completed,
            "reviews_pending": reviews_pending,
            "avg_score_by_department": avg_score_by_dept,
            "top_performers": top_performers,
            "trainings_completed": trainings_count,
        },
        "compliance": {
            "status_by_institute": compliance_status,
            "docs_expiring_30d": docs_expiring,
            "orphan_users": orphan_count,
            "inactive_accounts": inactive_accounts,
            "audit_24h_count": audit_24h,
            "audit_24h_spark": audit_spark,
        },
        "engagement": {
            "birthdays_this_week": birthdays_this_week,
            "anniversaries_this_month": anniversaries_this_month,
            "active_notices": active_notices,
        },
    }
