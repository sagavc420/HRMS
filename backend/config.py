import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# JWT Configuration
JWT_SECRET = os.environ.get('JWT_SECRET', 'hrms-secret-key-change-in-production')
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = int(os.environ.get('JWT_EXPIRATION_HOURS', '720'))  # default 30 days

# Email Configuration (Resend)
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')

# All available permissions in the system
ALL_PERMISSIONS = [
    # Core
    "users.view", "users.add", "users.edit", "users.delete", "users.approve",
    "roles.view", "roles.add", "roles.edit", "roles.delete", "roles.assign",
    "entities.view", "entities.add", "entities.edit", "entities.delete",
    "employees.view", "employees.add", "employees.edit", "employees.delete",
    "employees.view_salary", "employees.edit_salary",
    "attendance.view", "attendance.mark", "attendance.edit", "attendance.bulk_mark",
    "leaves.view", "leaves.apply", "leaves.approve_l1", "leaves.approve_l2",
    "leaves.approve_l3", "leaves.reject", "leaves.view_all",
    "payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all",
    "payroll.edit", "payroll.delete", "payroll.bulk",
    "reports.view", "reports.export", "reports.compliance",
    "settings.view", "settings.edit", "settings.system",
    # Extended modules (sidebar features)
    "recruitment.view", "recruitment.add", "recruitment.edit", "recruitment.delete",
    "recruitment.score", "recruitment.approve", "recruitment.hire",
    "performance.view", "performance.add", "performance.edit", "performance.delete", "performance.review",
    "documents.view", "documents.add", "documents.edit", "documents.delete", "documents.view_all",
    "notices.view", "notices.add", "notices.edit", "notices.delete",
    "lnd.view", "lnd.add", "lnd.edit", "lnd.delete", "lnd.enroll",
    "audit.view", "audit.export",
    "data_integrity.view", "data_integrity.repair",
    "salary_revision.view", "salary_revision.add", "salary_revision.approve",
    "branches.view", "branches.manage",
    "leave_policy.view", "leave_policy.edit",
    "ai_report.view",
]

DEFAULT_ROLES = {
    "super_admin": {
        "name": "Super Administrator",
        "description": "Full system access - can manage entities and all settings",
        "is_system_role": True,
        "permissions": ALL_PERMISSIONS
    },
    "admin": {
        "name": "Administrator",
        "description": "Entity administrator - manages users and settings within entity",
        "is_system_role": True,
        "permissions": [
            "users.view", "users.add", "users.edit", "users.approve",
            "roles.view", "roles.assign",
            "employees.view", "employees.add", "employees.edit", "employees.delete",
            "employees.view_salary", "employees.edit_salary",
            "attendance.view", "attendance.mark", "attendance.edit", "attendance.bulk_mark",
            "leaves.view", "leaves.apply", "leaves.approve_l1", "leaves.approve_l2",
            "leaves.approve_l3", "leaves.reject", "leaves.view_all",
            "payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all",
            "reports.view", "reports.export", "reports.compliance",
            "settings.view", "settings.edit"
        ]
    },
    "hr": {
        "name": "HR Manager",
        "description": "Human Resources manager - handles employee lifecycle and final leave approvals",
        "is_system_role": True,
        "permissions": [
            "users.view", "users.add", "users.edit", "users.approve",
            "roles.view",
            "employees.view", "employees.add", "employees.edit",
            "employees.view_salary", "employees.edit_salary",
            "attendance.view", "attendance.mark", "attendance.edit", "attendance.bulk_mark",
            "leaves.view", "leaves.apply", "leaves.approve_l3", "leaves.reject", "leaves.view_all",
            "payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all",
            "payroll.edit", "payroll.delete", "payroll.bulk",
            "reports.view", "reports.export",
            "settings.view"
        ]
    },
    "principal": {
        "name": "Principal/Dean",
        "description": "Institution head - second level leave approval",
        "is_system_role": True,
        "permissions": [
            "users.view",
            "employees.view",
            "attendance.view",
            "leaves.view", "leaves.apply", "leaves.approve_l2", "leaves.approve_l3",
            "leaves.reject", "leaves.view_all",
            "payroll.view",
            "reports.view", "reports.compliance",
            "settings.view"
        ]
    },
    "hod": {
        "name": "Head of Department",
        "description": "Department head - first level leave approval for department",
        "is_system_role": True,
        "permissions": [
            "users.view",
            "employees.view",
            "attendance.view", "attendance.mark",
            "leaves.view", "leaves.apply", "leaves.approve_l1",
            "payroll.view",
            "reports.view",
            "settings.view"
        ]
    },
    "finance_head": {
        "name": "Finance Head",
        "description": "Finance Head - full control over payroll module (CRUD + bulk + delete) across all entities + read-only reports",
        "is_system_role": True,
        "permissions": [
            "employees.view", "employees.view_salary",
            "payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all",
            "payroll.edit", "payroll.delete", "payroll.bulk",
            "reports.view",
            "settings.view"
        ]
    },
    "finance": {
        "name": "Finance Manager",
        "description": "Finance department - payroll and financial reports",
        "is_system_role": True,
        "permissions": [
            "employees.view", "employees.view_salary",
            "attendance.view",
            "leaves.view",
            "payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all",
            "payroll.edit", "payroll.delete", "payroll.bulk",
            "reports.view", "reports.export",
            "settings.view"
        ]
    },
    "employee": {
        "name": "Employee",
        "description": "Regular staff member - basic self-service access",
        "is_system_role": True,
        "permissions": [
            "attendance.view",
            "leaves.view", "leaves.apply",
            "payroll.view",
            "settings.view"
        ]
    },
    "branch_admin": {
        "name": "Branch Admin",
        "description": "Branch / sub-institute admin - read/manage data scoped to assigned entity and its descendants",
        "is_system_role": True,
        "permissions": [
            "users.view", "users.add", "users.edit",
            "employees.view", "employees.add", "employees.edit", "employees.delete", "employees.view_salary",
            "attendance.view", "attendance.mark", "attendance.edit", "attendance.bulk_mark",
            "leaves.view", "leaves.apply", "leaves.approve_l1", "leaves.view_all",
            "payroll.view", "payroll.view_all",
            "reports.view", "reports.export",
            "settings.view"
        ]
    }
}

# Modules that can be hidden per-role from the Role Management screen. Hiding a module removes it
# from the sidebar, blocks its pages on the frontend, AND strips the listed permissions so the
# backend APIs reject access too (enforced via the existing require_permission checks).
HIDEABLE_MODULES = [
    {"key": "branches", "label": "Institute & Branches", "paths": ["/branches"],
     "permissions": ["branches.view", "branches.manage", "entities.view", "entities.add", "entities.edit", "entities.delete"]},
    {"key": "employees", "label": "Employees", "paths": ["/employees"],
     "permissions": ["employees.view", "employees.add", "employees.edit", "employees.delete", "employees.view_salary", "employees.edit_salary"]},
    {"key": "attendance", "label": "Attendance", "paths": ["/attendance"],
     "permissions": ["attendance.view", "attendance.mark", "attendance.edit", "attendance.bulk_mark"]},
    {"key": "leaves", "label": "Leaves", "paths": ["/leaves"],
     "permissions": ["leaves.view", "leaves.apply", "leaves.approve_l1", "leaves.approve_l2", "leaves.approve_l3", "leaves.reject", "leaves.view_all"]},
    {"key": "payroll", "label": "Payroll", "paths": ["/payroll"],
     "permissions": ["payroll.view", "payroll.generate", "payroll.approve", "payroll.view_all", "payroll.edit", "payroll.delete", "payroll.bulk"]},
    {"key": "performance", "label": "Performance", "paths": ["/performance"],
     "permissions": ["performance.view", "performance.add", "performance.edit", "performance.delete", "performance.review"]},
    {"key": "documents", "label": "Documents", "paths": ["/documents"],
     "permissions": ["documents.view", "documents.add", "documents.edit", "documents.delete", "documents.view_all"]},
    {"key": "notices", "label": "Notices", "paths": ["/notices"],
     "permissions": ["notices.view", "notices.add", "notices.edit", "notices.delete"]},
    {"key": "lnd", "label": "Learning & Development", "paths": ["/learning-development"],
     "permissions": ["lnd.view", "lnd.add", "lnd.edit", "lnd.delete", "lnd.enroll"]},
    {"key": "reports", "label": "Reports & AI", "paths": ["/reports", "/ai-report"],
     "permissions": ["reports.view", "reports.export", "reports.compliance", "ai_report.view"]},
    {"key": "recruitment", "label": "Recruitment", "paths": ["/recruitment"],
     "permissions": ["recruitment.view", "recruitment.add", "recruitment.edit", "recruitment.delete"]},
    {"key": "salary_revisions", "label": "Salary Revisions", "paths": ["/salary-revisions"],
     "permissions": ["salary_revision.view", "salary_revision.add", "salary_revision.approve"]},
    {"key": "leave_policy", "label": "Leave Policy", "paths": ["/leave-policy"],
     "permissions": ["leave_policy.view", "leave_policy.edit"]},
    {"key": "users", "label": "User Management", "paths": ["/users"],
     "permissions": ["users.view", "users.add", "users.edit", "users.delete", "users.approve", "roles.view", "roles.add", "roles.edit", "roles.delete", "roles.assign"]},
]

HIDEABLE_MODULE_KEYS = {m["key"] for m in HIDEABLE_MODULES}


def permissions_for_hidden_modules(hidden_keys) -> set:
    """All permissions belonging to the given hidden module keys (so they can be stripped)."""
    wanted = set(hidden_keys or [])
    out = set()
    for m in HIDEABLE_MODULES:
        if m["key"] in wanted:
            out.update(m["permissions"])
    return out



DEFAULT_LEAVE_APPROVAL_HIERARCHY = {
    "L1": ["hod"],
    "L2": ["hr", "admin"],
    "L3": ["principal", "dean", "director", "super_admin"]
}

LEAVE_APPROVAL_HIERARCHY = DEFAULT_LEAVE_APPROVAL_HIERARCHY

ENTITY_TYPES = ["International School", "JEE/NEET Coaching Academy", "University (UGC)", "Engineering/Polytechnic (AICTE)"]

EMPLOYEE_CATEGORIES = [
    "Professor", "Associate Professor", "Assistant Professor",
    "Lecturer", "Visiting Faculty", "School Teacher",
    "Coaching Faculty", "Lab Instructor", "Non-teaching Staff",
    "Contract/Adhoc Faculty", "Guest Faculty"
]

LEAVE_TYPES = [
    "Casual Leave", "Earned Leave", "Medical Leave", "Maternity Leave",
    "Paternity Leave", "Study Leave", "Academic Leave", "On-Duty", "Vacation Leave",
    "Half Day", "Compensatory Off"
]

# Leave types EVERY employee can always apply for, even with a zero balance. HR confirms
# eligibility at approval time (balance is not enforced at apply time for these).
ALWAYS_AVAILABLE_LEAVE_TYPES = ["Casual Leave", "Medical Leave", "On-Duty", "Compensatory Off"]

APPOINTMENT_TYPES = ["Permanent", "11-Month Contract", "Temporary", "Contractual", "Visiting", "Ad-hoc", "Probation"]

DOCUMENT_CATEGORIES = {
    "personal": {
        "name": "Personal Documents",
        "types": ["PAN Card", "Aadhar Card", "Voter ID", "Passport", "Driving License", "Other ID"]
    },
    "educational": {
        "name": "Educational Documents",
        "types": ["10th Marksheet", "10th Certificate", "12th Marksheet", "12th Certificate",
                 "Graduation Marksheet", "Graduation Degree", "Post-Graduation Marksheet",
                 "Post-Graduation Degree", "PhD Certificate", "Diploma", "Other Qualification"]
    },
    "professional": {
        "name": "Professional Documents",
        "types": ["Experience Letter", "Relieving Letter", "Offer Letter", "Appointment Letter",
                 "Salary Slip", "NOC", "Character Certificate", "Other Professional"]
    },
    "other": {
        "name": "Other Documents",
        "types": ["Resume/CV", "Photograph", "Address Proof", "Bank Details", "Other"]
    }
}

SCORING_TYPES = ["rating_5", "rating_10", "numeric_100", "yes_no", "text"]

ATS_PIPELINE_STAGES = ["Applied", "Screening", "Credential_Review", "Demo_Lecture", "Interview", "Offer", "Hired"]

RECRUITMENT_STATUSES = ["Draft", "HOD_Pending", "Principal_Pending", "Approved", "Onboarding_Sent", "Completed", "Rejected"]

SERVICE_BOOK_ENTRY_TYPES = ["promotion", "transfer", "disciplinary"]
DISCIPLINARY_ACTION_TYPES = ["Warning", "Show Cause", "Suspension", "Fine", "Demotion", "Termination", "Censure", "Other"]
