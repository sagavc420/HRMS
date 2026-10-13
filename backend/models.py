from pydantic import BaseModel, Field, ConfigDict, EmailStr, model_validator
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import uuid


# ==================== APPROVAL HIERARCHY MODELS ====================

class ApprovalLevel(BaseModel):
    level_id: str
    level_name: str
    roles: List[str]
    order: int
    is_required: bool = True
    description: Optional[str] = None

class ApprovalHierarchy(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hierarchy_id: str = Field(default_factory=lambda: f"hierarchy_{uuid.uuid4().hex[:8]}")
    entity_id: str
    name: str
    description: Optional[str] = None
    levels: List[ApprovalLevel] = []
    is_default: bool = False
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ApprovalHierarchyCreate(BaseModel):
    entity_id: str
    name: str
    description: Optional[str] = None
    levels: List[dict]
    is_default: bool = False

class ApprovalHierarchyUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    levels: Optional[List[dict]] = None
    is_default: Optional[bool] = None
    is_active: Optional[bool] = None


# ==================== PERMISSION & ROLE MODELS ====================

class Permission(BaseModel):
    code: str
    name: str
    category: str
    description: str

class Role(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role_id: str = Field(default_factory=lambda: f"role_{uuid.uuid4().hex[:8]}")
    name: str
    code: str
    description: Optional[str] = None
    entity_id: Optional[str] = None
    permissions: List[str] = []
    hidden_modules: List[str] = []
    is_system_role: bool = False
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class RoleCreate(BaseModel):
    name: str
    code: str
    description: Optional[str] = None
    entity_id: Optional[str] = None
    permissions: List[str] = []
    hidden_modules: List[str] = []

class RoleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    permissions: Optional[List[str]] = None
    hidden_modules: Optional[List[str]] = None
    is_active: Optional[bool] = None


# ==================== USER MODELS ====================

class UserBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str = Field(default_factory=lambda: f"user_{uuid.uuid4().hex[:12]}")
    email: EmailStr
    name: str
    role_id: Optional[str] = None
    role: str = "employee"
    entity_id: Optional[str] = None
    department: Optional[str] = None
    picture: Optional[str] = None
    reports_to: Optional[str] = None
    is_active: bool = True
    is_approved: bool = False
    approval_status: str = "pending"
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    custom_permissions: List[str] = []
    revoked_permissions: List[str] = []
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str
    role: str = "employee"
    role_id: Optional[str] = None
    entity_id: Optional[str] = None
    department: Optional[str] = None
    reports_to: Optional[str] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    email: str
    name: str
    role: str
    role_id: Optional[str] = None
    entity_id: Optional[str] = None
    extra_entity_ids: List[str] = []
    department: Optional[str] = None
    picture: Optional[str] = None
    reports_to: Optional[str] = None
    is_active: bool
    is_approved: bool
    approval_status: str
    permissions: List[str] = []
    hidden_modules: List[str] = []
    must_change_password: bool = False

class UserUpdate(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    role_id: Optional[str] = None
    entity_id: Optional[str] = None
    extra_entity_ids: Optional[List[str]] = None
    department: Optional[str] = None
    reports_to: Optional[str] = None
    is_active: Optional[bool] = None
    custom_permissions: Optional[List[str]] = None
    revoked_permissions: Optional[List[str]] = None

class UserApproval(BaseModel):
    action: str
    reason: Optional[str] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# ==================== ENTITY MODELS ====================

class Entity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    entity_id: str = Field(default_factory=lambda: f"entity_{uuid.uuid4().hex[:8]}")
    name: str
    type: str
    code: str
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    compliance_body: Optional[str] = None
    hr_user_id: Optional[str] = None
    parent_entity_id: Optional[str] = None
    # Pre-computed ancestor chain (root → … → parent) for fast descendant lookups.
    ancestors: List[str] = []
    level: int = 0   # 0=trust root, 1=institute, 2=branch, 3=sub-branch ...
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class EntityCreate(BaseModel):
    name: str
    type: str
    code: str
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    compliance_body: Optional[str] = None
    hr_user_id: Optional[str] = None
    parent_entity_id: Optional[str] = None


# ==================== EMPLOYEE MODELS ====================

class Employee(BaseModel):
    model_config = ConfigDict(extra="ignore")
    employee_id: str = Field(default_factory=lambda: f"EMP{uuid.uuid4().hex[:8].upper()}")
    user_id: Optional[str] = None
    entity_id: str
    first_name: str
    middle_name: Optional[str] = None
    last_name: str
    email: EmailStr
    phone: Optional[str] = None
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None
    address: Optional[str] = None
    aadhaar_number: Optional[str] = None
    pan_number: Optional[str] = None
    category: str
    department: str
    designation: str
    date_of_joining: str
    appointment_type: str
    pay_scale: Optional[str] = None
    # Salary type: "breakdown" (default - basic/da/hra...) or "consolidated" (single flat amount)
    salary_type: str = "breakdown"
    consolidated_salary: float = 0
    # Salary components
    basic_salary: float = 0
    gross_salary: float = 0
    agp: float = 0
    da: float = 0
    hra: float = 0
    cla: float = 0
    hod_allowance: float = 0
    special_allowance: float = 0
    other_allowance: float = 0
    # Deduction components
    provident_fund: float = 0
    esic: float = 0
    profession_tax: float = 0
    bus: float = 0
    accommodation: float = 0
    tds: float = 0
    localmart: float = 0
    other_deduction: float = 0
    # Applicability flags — auto-slab-compute PF / PT / Local Mart when True and the
    # fixed amount above is 0 (matches SGI manual salary template formulas)
    pf_applicable: bool = True
    pt_applicable: bool = True
    local_mart_applicable: bool = True
    da_percentage: float = 0
    esic_applicable: bool = False
    is_handicapped: bool = False
    is_senior_citizen: bool = False
    late_check_in_after: Optional[str] = None
    morning_half_day_after: Optional[str] = None
    face_match_tolerance: Optional[float] = None
    display_order: Optional[int] = None  # custom sequence for lists / statements
    # Qualifications & experience
    highest_qualification: Optional[str] = None
    specialization: Optional[str] = None
    experience_years: float = 0
    ugc_approval_status: Optional[str] = None
    aicte_approval_status: Optional[str] = None
    api_score: float = 0
    bank_name: Optional[str] = None
    bank_account: Optional[str] = None
    ifsc_code: Optional[str] = None
    reports_to: Optional[str] = None
    is_active: bool = True
    profile_picture: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    emergency_contact: Optional[str] = None
    blood_group: Optional[str] = None
    aadhar_number: Optional[str] = None

class EmployeeCreate(BaseModel):
    entity_id: str
    first_name: str
    middle_name: Optional[str] = None
    last_name: str
    email: EmailStr
    phone: Optional[str] = None
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None
    address: Optional[str] = None
    aadhaar_number: Optional[str] = None
    pan_number: Optional[str] = None
    category: str
    department: str
    designation: str
    date_of_joining: str
    appointment_type: str
    pay_scale: Optional[str] = None
    salary_type: str = "breakdown"
    consolidated_salary: float = 0
    basic_salary: float = 0
    gross_salary: float = 0
    agp: float = 0
    da: float = 0
    hra: float = 0
    cla: float = 0
    hod_allowance: float = 0
    special_allowance: float = 0
    other_allowance: float = 0
    provident_fund: float = 0
    esic: float = 0
    profession_tax: float = 0
    bus: float = 0
    accommodation: float = 0
    tds: float = 0
    localmart: float = 0
    other_deduction: float = 0
    pf_applicable: bool = True
    pt_applicable: bool = True
    local_mart_applicable: bool = True
    da_percentage: float = 0
    esic_applicable: bool = False
    is_handicapped: bool = False
    is_senior_citizen: bool = False
    late_check_in_after: Optional[str] = None
    morning_half_day_after: Optional[str] = None
    face_match_tolerance: Optional[float] = None
    highest_qualification: Optional[str] = None
    specialization: Optional[str] = None
    experience_years: float = 0
    bank_name: Optional[str] = None
    bank_account: Optional[str] = None
    ifsc_code: Optional[str] = None
    reports_to: Optional[str] = None


# ==================== ATTENDANCE MODELS ====================

class Attendance(BaseModel):
    model_config = ConfigDict(extra="ignore")
    attendance_id: str = Field(default_factory=lambda: f"att_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    date: str
    check_in: Optional[str] = None
    check_out: Optional[str] = None
    status: str = "absent"
    attendance_type: str = "manual"
    late_mark: bool = False
    work_hours: float = 0
    lectures_assigned: int = 0
    lectures_delivered: int = 0
    remarks: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    distance_from_campus: Optional[float] = None
    inside_geofence: Optional[bool] = None
    marked_by: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class AttendanceCreate(BaseModel):
    employee_id: str
    entity_id: str
    date: str
    check_in: Optional[str] = None
    check_out: Optional[str] = None
    status: str = "present"
    attendance_type: str = "manual"
    late_mark: bool = False
    lectures_assigned: int = 0
    lectures_delivered: int = 0
    remarks: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    distance_from_campus: Optional[float] = None
    inside_geofence: Optional[bool] = None


# ==================== GEO-FENCE MODELS ====================

class GeoFenceConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    config_id: str = Field(default_factory=lambda: f"geo_{uuid.uuid4().hex[:8]}")
    entity_id: str
    enabled: bool = True
    latitude: float = 0.0
    longitude: float = 0.0
    radius: int = 300
    strict_mode: bool = False
    grace_period: int = 10
    work_start_time: str = "09:00"
    work_end_time: str = "17:30"
    # Attendance timing rules
    checkin_start: str = "07:00"
    checkin_end: str = "11:00"
    checkout_start: str = "16:00"
    checkout_end: str = "20:00"
    late_mark_after: str = "09:15"
    morning_half_day_after: str = "11:00"
    evening_half_day_before: str = "13:00"
    auto_checkout_time: str = "18:00"
    updated_by: Optional[str] = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class GeoFenceConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius: Optional[int] = None
    strict_mode: Optional[bool] = None
    grace_period: Optional[int] = None
    work_start_time: Optional[str] = None
    work_end_time: Optional[str] = None
    checkin_start: Optional[str] = None
    checkin_end: Optional[str] = None
    checkout_start: Optional[str] = None
    checkout_end: Optional[str] = None
    late_mark_after: Optional[str] = None
    morning_half_day_after: Optional[str] = None
    evening_half_day_before: Optional[str] = None
    auto_checkout_time: Optional[str] = None

class GeoCheckIn(BaseModel):
    latitude: float
    longitude: float

class BiometricMarkAttendance(BaseModel):
    employee_id: str
    date: str
    status: str = "present"
    check_in: Optional[str] = None
    check_out: Optional[str] = None
    remarks: Optional[str] = None


# ==================== LEAVE MODELS ====================

class LeaveBalance(BaseModel):
    leave_type: str
    total: int
    used: int
    balance: int

class LeaveRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    leave_id: str = Field(default_factory=lambda: f"leave_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    leave_type: str
    start_date: str
    end_date: str
    days: float
    half_day: bool = False
    half_day_session: Optional[str] = None  # "morning" or "afternoon"
    reason: str
    status: str = "pending"
    current_approval_level: str = "L1"
    approval_history: List[Dict] = []
    approved_by: Optional[str] = None
    rejection_reason: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LeaveRequestCreate(BaseModel):
    employee_id: str = Field(min_length=1)
    entity_id: str
    leave_type: str
    start_date: str
    end_date: str
    days: float
    half_day: bool = False
    half_day_session: Optional[str] = None
    reason: str

    @model_validator(mode="after")
    def _validate_half_day(self):
        # Auto-set half_day=True for Half Day leave_type, and enforce constraints
        if self.leave_type == "Half Day":
            self.half_day = True
        if self.half_day:
            if abs(self.days - 0.5) > 1e-6:
                raise ValueError("days must equal 0.5 when half_day is true")
            if self.half_day_session not in ("morning", "afternoon"):
                raise ValueError("half_day_session must be 'morning' or 'afternoon' for half-day leaves")
            if self.start_date != self.end_date:
                raise ValueError("start_date and end_date must be the same for a half-day leave")
        return self

class LeaveApprovalAction(BaseModel):
    action: str
    comment: Optional[str] = None
    paid_days: Optional[float] = None  # HR partial approval: paid days; rest = without pay (LOP)
    # Mark the WHOLE leave as Leave Without Pay: deducted from monthly attendance /
    # payable days only, never from the leave balance
    lwp: bool = False
    # HR / Super Admin only: grant an expired comp-off request as it is
    special_provision: bool = False
    special_remark: Optional[str] = None


# ==================== PAYROLL MODELS ====================

class PayrollRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    payroll_id: str = Field(default_factory=lambda: f"pay_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    month: str
    salary_type: str = "breakdown"
    consolidated_salary: float = 0
    # ---- CTC / annual structure ----
    pay: float = 0                # Base pay (renamed from basic_salary for clarity; mirrors employee.basic_salary)
    agp: float = 0                # Academic Grade Pay (was grade_pay)
    gross_basic: float = 0        # = pay + agp
    # ---- Monthly earned components (after applying present/working days) ----
    basic_salary: float = 0       # Earned basic for the month (= gross_basic prorated)
    grade_pay: float = 0          # Kept for backward compatibility = agp (deprecated)
    da: float = 0
    hra: float = 0
    cla: float = 0                # City/Compensatory Local Allowance (configurable per designation)
    ta: float = 0                 # Transport Allowance (legacy, kept for back-compat)
    allowance: float = 0          # Generic allowance bucket
    research_allowance: float = 0
    special_allowance: float = 0
    other_allowances: float = 0
    arrears: float = 0            # Manually-entered arrears
    gross_salary: float = 0
    # ---- Deductions ----
    pf: float = 0
    esi: float = 0
    pf_employer: float = 0   # 13% employer share — stored, hidden from slips
    esi_employer: float = 0  # 3.25% employer share — stored, hidden from slips
    professional_tax: float = 0
    tds: float = 0
    leave_deduction: float = 0
    late_penalty: float = 0
    bus_charges: float = 0
    advance: float = 0
    staff_quarters: float = 0
    electricity: float = 0
    local_mart_deduction: float = 0
    other_deductions: float = 0
    total_deductions: float = 0
    net_salary: float = 0
    attendance_percentage: float = 0
    working_days: int = 0
    month_days: int = 0                      # Calendar days in the month (proration denominator)
    present_days: float = 0
    approved_leave_days: float = 0           # Paid leaves (CL/SL/EL/CompOff) — count as present
    unapproved_absent_days: float = 0        # Unauthorised / unapproved absent → LOP
    payable_days: float = 0                  # = month_days − unapproved absences (weekoffs/holidays/paid leave count)
    lop_amount: float = 0                    # Salary deducted for unapproved absences
    status: str = "draft"
    processed_date: Optional[str] = None
    # Verification & approval workflow (employee can view report only when both true)
    verified: bool = False
    verified_by: Optional[str] = None
    verified_date: Optional[str] = None
    approved: bool = False
    approved_by: Optional[str] = None
    approved_date: Optional[str] = None
    # Link back to the MonthlyAttendanceApproval record that locked the source attendance
    attendance_approval_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class PayrollCreate(BaseModel):
    employee_id: str
    entity_id: str
    month: str


# ==================== MONTHLY ATTENDANCE APPROVAL ====================

class MonthlyAttendanceApproval(BaseModel):
    """HR locks the month's attendance before payroll can be generated.

    Once approved, the recorded present_days/approved_leave_days per employee become the
    source of truth for that month's payroll. HR can unlock as long as payroll has not been
    generated against this approval.
    """
    model_config = ConfigDict(extra="ignore")
    approval_id: str = Field(default_factory=lambda: f"matt_{uuid.uuid4().hex[:10]}")
    entity_id: str
    month: str                                # YYYY-MM
    locked: bool = True                       # When true, payroll may use this snapshot
    working_days: int = 0                     # Calendar working days for the month
    employees_snapshot: List[Dict[str, Any]] = []  # [{employee_id, present_days, approved_leave_days, payable_days, late_marks}]
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    unlocked_by: Optional[str] = None
    unlocked_at: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ==================== DEPARTMENT MODELS ====================

class Department(BaseModel):
    model_config = ConfigDict(extra="ignore")
    department_id: str = Field(default_factory=lambda: f"dept_{uuid.uuid4().hex[:8]}")
    entity_id: str
    name: str
    code: str
    hod_id: Optional[str] = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class DepartmentCreate(BaseModel):
    entity_id: str
    name: str
    code: str
    hod_id: Optional[str] = None


# ==================== PERFORMANCE APPRAISAL MODELS ====================

class PerformanceKPI(BaseModel):
    kpi_id: str = Field(default_factory=lambda: f"kpi_{uuid.uuid4().hex[:8]}")
    name: str
    description: Optional[str] = None
    category: str
    max_score: float = 100
    weight: float = 1.0
    is_active: bool = True

class AppraisalCycle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    cycle_id: str = Field(default_factory=lambda: f"cycle_{uuid.uuid4().hex[:8]}")
    name: str
    entity_id: str
    start_date: str
    end_date: str
    status: str = "draft"
    kpi_ids: List[str] = []
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class PerformanceAppraisal(BaseModel):
    model_config = ConfigDict(extra="ignore")
    appraisal_id: str = Field(default_factory=lambda: f"appraisal_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    cycle_id: str
    period: str
    self_scores: Dict[str, float] = {}
    self_remarks: Dict[str, str] = {}
    hod_scores: Dict[str, float] = {}
    hod_remarks: Dict[str, str] = {}
    final_scores: Dict[str, float] = {}
    overall_score: float = 0
    overall_grade: Optional[str] = None
    api_score: float = 0
    api_category_scores: Dict[str, float] = {}
    status: str = "draft"
    self_submitted_at: Optional[datetime] = None
    hod_reviewed_at: Optional[datetime] = None
    hod_reviewer_id: Optional[str] = None
    hr_approved_at: Optional[datetime] = None
    hr_approver_id: Optional[str] = None
    achievements: List[str] = []
    areas_of_improvement: List[str] = []
    training_needs: List[str] = []
    goals_next_period: List[str] = []
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class AppraisalCreate(BaseModel):
    employee_id: str
    entity_id: str
    cycle_id: str
    period: str

class AppraisalSelfSubmit(BaseModel):
    self_scores: Dict[str, float]
    self_remarks: Dict[str, str] = {}
    achievements: List[str] = []
    areas_of_improvement: List[str] = []
    training_needs: List[str] = []

class AppraisalHODReview(BaseModel):
    hod_scores: Dict[str, float]
    hod_remarks: Dict[str, str] = {}
    goals_next_period: List[str] = []

class AppraisalPrincipalReview(BaseModel):
    principal_comments: str = ""
    recommendation: str = "approve"


# ==================== EMAIL NOTIFICATION MODELS ====================

class EmailNotification(BaseModel):
    notification_id: str = Field(default_factory=lambda: f"notif_{uuid.uuid4().hex[:10]}")
    recipient_email: str
    recipient_name: str
    subject: str
    notification_type: str
    related_id: Optional[str] = None
    status: str = "pending"
    sent_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ==================== DOCUMENT MODELS ====================

class EmployeeDocument(BaseModel):
    document_id: str = Field(default_factory=lambda: f"doc_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    department: Optional[str] = None
    category: str
    document_type: str
    document_name: str
    file_name: str
    file_data: Optional[str] = None
    file_size: int = 0
    mime_type: str = "application/pdf"
    is_verified: bool = False
    verified_by: Optional[str] = None
    verified_at: Optional[str] = None
    uploaded_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class DocumentUpload(BaseModel):
    category: str
    document_type: str
    document_name: str
    file_data: str
    file_name: str
    mime_type: str = "application/pdf"


# ==================== NOTICE MODELS ====================

class Notice(BaseModel):
    notice_id: str = Field(default_factory=lambda: f"notice_{uuid.uuid4().hex[:10]}")
    title: str
    content: str
    priority: str = "normal"
    sender_id: str
    sender_name: str
    sender_role: str
    sender_entity_id: Optional[str] = None
    sender_department: Optional[str] = None
    target_type: str
    target_entities: List[str] = []
    target_departments: List[str] = []
    target_roles: List[str] = []
    target_employees: List[str] = []
    has_attachment: bool = False
    attachment_name: Optional[str] = None
    attachment_data: Optional[str] = None
    attachment_type: Optional[str] = None
    attachment_size: int = 0
    read_by: List[str] = []
    is_active: bool = True
    expires_at: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class NoticeCreate(BaseModel):
    title: str
    content: str
    priority: str = "normal"
    target_type: str
    target_entities: List[str] = []
    target_departments: List[str] = []
    target_roles: List[str] = []
    target_employees: List[str] = []
    attachment_name: Optional[str] = None
    attachment_data: Optional[str] = None
    attachment_type: Optional[str] = None
    expires_at: Optional[str] = None


# ==================== LEARNING & DEVELOPMENT MODELS ====================

LND_CATEGORIES = [
    "Journal Paper Published",
    "Conference Paper Presented",
    "Conference/Seminar Attended",
    "Faculty Development Program (FDP)",
    "Guest Lecture / Invited Talk",
    "Session Chair / Keynote Speaker",
    "Workshop Conducted",
    "Workshop Attended",
    "Book / Chapter Published",
    "Patent Filed / Granted",
    "Online Certification / Course",
    "Custom"
]

class LndActivity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    activity_id: str = Field(default_factory=lambda: f"lnd_{uuid.uuid4().hex[:10]}")
    employee_id: str
    entity_id: str
    category: str
    custom_category: Optional[str] = None
    title: str
    description: Optional[str] = None
    date: str
    end_date: Optional[str] = None
    # Publication details
    journal_name: Optional[str] = None
    issn: Optional[str] = None
    impact_factor: Optional[float] = None
    indexing: Optional[str] = None  # Scopus, SCI, UGC, Web of Science
    doi: Optional[str] = None
    # Conference/Event details
    event_name: Optional[str] = None
    organizer: Optional[str] = None
    location: Optional[str] = None
    role: Optional[str] = None  # Presenter, Attendee, Chair, Keynote
    # Book details
    publisher: Optional[str] = None
    isbn: Optional[str] = None
    # Patent details
    patent_number: Optional[str] = None
    patent_status: Optional[str] = None  # Filed, Published, Granted
    # FDP / Workshop / Certification
    duration_days: Optional[int] = None
    certificate_url: Optional[str] = None
    # Attachment
    attachment_name: Optional[str] = None
    attachment_data: Optional[str] = None
    attachment_type: Optional[str] = None
    # Status
    status: str = "submitted"  # submitted, verified, rejected
    verified_by: Optional[str] = None
    verified_at: Optional[str] = None
    rejection_reason: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LndActivityCreate(BaseModel):
    category: str
    custom_category: Optional[str] = None
    title: str
    description: Optional[str] = None
    date: str
    end_date: Optional[str] = None
    journal_name: Optional[str] = None
    issn: Optional[str] = None
    impact_factor: Optional[float] = None
    indexing: Optional[str] = None
    doi: Optional[str] = None
    event_name: Optional[str] = None
    organizer: Optional[str] = None
    location: Optional[str] = None
    role: Optional[str] = None
    publisher: Optional[str] = None
    isbn: Optional[str] = None
    patent_number: Optional[str] = None
    patent_status: Optional[str] = None
    duration_days: Optional[int] = None
    certificate_url: Optional[str] = None
    attachment_name: Optional[str] = None
    attachment_data: Optional[str] = None
    attachment_type: Optional[str] = None



# ==================== SALARY REVISION MODELS ====================

SALARY_FIELDS = [
    "basic_salary", "gross_salary", "agp", "da", "hra", "cla", "other_allowance",
    "provident_fund", "profession_tax", "bus", "accommodation", "tds", "localmart", "other_deduction",
    "pay_scale", "designation"
]

class SalaryRevisionCreate(BaseModel):
    employee_id: str
    entity_id: str
    effective_date: str
    reason: str
    proposed_changes: Dict[str, Any]

class SalaryRevisionAction(BaseModel):
    action: str  # approve / reject
    comment: Optional[str] = None
