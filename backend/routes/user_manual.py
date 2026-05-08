from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from auth import get_current_user
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm, cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER
import io

router = APIRouter()

BRAND_RED = colors.HexColor("#DC2626")
BRAND_DARK = colors.HexColor("#1E293B")
LIGHT_BG = colors.HexColor("#F8FAFC")

def _get_styles():
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='ManualTitle', fontSize=22, leading=28, textColor=BRAND_RED, fontName='Helvetica-Bold', spaceAfter=6))
    styles.add(ParagraphStyle(name='ManualSubtitle', fontSize=11, leading=14, textColor=colors.HexColor("#64748B"), spaceAfter=20))
    styles.add(ParagraphStyle(name='SectionHead', fontSize=14, leading=18, textColor=BRAND_DARK, fontName='Helvetica-Bold', spaceBefore=16, spaceAfter=8))
    styles.add(ParagraphStyle(name='StepTitle', fontSize=10, leading=14, textColor=BRAND_DARK, fontName='Helvetica-Bold', spaceBefore=4))
    styles.add(ParagraphStyle(name='StepDesc', fontSize=9, leading=13, textColor=colors.HexColor("#475569"), leftIndent=20, spaceAfter=4))
    styles.add(ParagraphStyle(name='TipText', fontSize=9, leading=12, textColor=colors.HexColor("#1E40AF"), leftIndent=10, spaceAfter=6))
    styles.add(ParagraphStyle(name='FooterText', fontSize=8, leading=10, textColor=colors.HexColor("#94A3B8"), alignment=TA_CENTER))
    return styles


def _add_header(elements, styles, role_label):
    elements.append(Paragraph("SGI HRMS — User Manual", styles['ManualTitle']))
    elements.append(Paragraph(f"{role_label} Edition  |  Sanjay Ghodawat Institute", styles['ManualSubtitle']))
    elements.append(HRFlowable(width="100%", thickness=1, color=BRAND_RED, spaceAfter=12))


def _add_section(elements, styles, title, steps, tips=None):
    elements.append(Paragraph(title, styles['SectionHead']))
    for i, (step_title, step_desc) in enumerate(steps, 1):
        elements.append(Paragraph(f"Step {i}: {step_title}", styles['StepTitle']))
        if step_desc:
            elements.append(Paragraph(step_desc, styles['StepDesc']))
    if tips:
        for tip in tips:
            elements.append(Spacer(1, 4))
            elements.append(Paragraph(f"<b>Tip:</b> {tip}", styles['TipText']))
    elements.append(Spacer(1, 8))


def _add_quick_ref(elements, styles):
    elements.append(Paragraph("Quick Reference", styles['SectionHead']))
    data = [
        ["Work Hours", "Geo-Fence", "Support"],
        ["Start: 09:00 AM\nEnd: 05:00 PM\nGrace: 10 minutes",
         "Campus: Atigre, Kolhapur\nRadius: 500 meters\nMode: Strict (block outside)",
         "Forgot password? Contact HR\nTechnical issue? Contact Admin\nGPS not working? Enable in settings"],
    ]
    t = Table(data, colWidths=[170, 170, 170])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), BRAND_RED),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BACKGROUND', (0, 1), (-1, -1), LIGHT_BG),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 20))


def generate_employee_manual():
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm, leftMargin=2*cm, rightMargin=2*cm)
    styles = _get_styles()
    elements = []

    _add_header(elements, styles, "Employee")

    _add_section(elements, styles, "1. Login & First Steps", [
        ("Open the HRMS Portal", "Go to the HRMS URL in your browser (works on phone and desktop)."),
        ("Enter Your Credentials", "Email: Your registered email. Password: Provided by HR (first 4 chars of your name + last 4 of Employee ID)."),
        ("Click 'Sign In'", "You'll be redirected to the Dashboard with attendance, leave balance, and events."),
        ("Change Your Password", "Go to Settings (bottom of sidebar) to change your default password."),
    ], ["If you forgot your password, contact HR. They can reset it from the Admin Panel."])

    _add_section(elements, styles, "2. Mark Attendance (Geo-Fence)", [
        ("Go to Attendance", "Click 'Attendance' in the sidebar. You'll see 'My Attendance' tab."),
        ("Allow Location Access", "Your browser will ask for GPS. Click 'Allow'. Required for geo-fence."),
        ("Click 'Check In'", "System checks your GPS against campus boundary (500m radius). Must be inside campus."),
        ("Check Out at End of Day", "Come back to Attendance and click 'Check Out'. Hours calculated automatically."),
    ], [
        "STRICT MODE ACTIVE: You MUST be inside campus (500m) to check in. Outside attempts are blocked.",
        "Late Marking: Check-in after 09:10 AM (9:00 + 10 min grace) is marked 'Late'. Overtime for >8 hours.",
    ])

    _add_section(elements, styles, "3. Apply for Leave", [
        ("Go to Leaves", "Click 'Leaves' in the sidebar."),
        ("Check Leave Balance", "See remaining leaves: Casual, Sick, Earned, etc."),
        ("Click 'Apply for Leave'", "Select type, dates, reason."),
        ("Submit", "Request goes to HOD for approval."),
        ("Track Status", "Check 'My Leaves' tab for Pending/Approved/Rejected."),
    ], ["Leave policies are set by HR. Different employees may have different allocations."])

    _add_section(elements, styles, "4. View Payslip & Salary", [
        ("Go to Payroll", "Click 'Payroll' in the sidebar."),
        ("View Salary Records", "Monthly breakdown: Basic, HRA, DA, PF, ESI, TDS."),
        ("Download Salary Slip", "Click download icon for PDF salary slip."),
        ("Form 16", "'Form 16' tab for annual tax form."),
        ("PF & ESI Details", "'PF/ESI' tab for provident fund and insurance."),
    ])

    _add_section(elements, styles, "5. Documents", [
        ("Go to Documents", "Click 'Documents' in the sidebar."),
        ("Upload Documents", "Upload Aadhar, PAN, certificates for HR records."),
        ("View Uploaded", "See all documents with download links."),
    ])

    _add_section(elements, styles, "6. Notices & Announcements", [
        ("Go to Notices", "Click 'Notices' to see all announcements."),
        ("View Details", "Click any notice for full content and attachments."),
    ])

    _add_section(elements, styles, "7. Performance & Appraisals", [
        ("Go to Performance", "Click 'Performance' in the sidebar."),
        ("View Appraisals", "See past and current reviews, ratings, feedback."),
        ("AICTE/UGC Scores", "View API score calculations under L&D module."),
    ])

    _add_section(elements, styles, "8. Settings & Profile", [
        ("Change Password", "Settings → current password → new password → Save."),
        ("Upload Profile Photo", "Settings → click avatar → select image → Upload."),
        ("View Profile", "Name, email, department, entity shown in Settings."),
    ])

    _add_quick_ref(elements, styles)
    elements.append(Paragraph("SGI HRMS — Employee Manual  |  Sanjay Ghodawat Institute  |  Confidential", styles['FooterText']))

    doc.build(elements)
    buf.seek(0)
    return buf


def generate_hr_manual():
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm, leftMargin=2*cm, rightMargin=2*cm)
    styles = _get_styles()
    elements = []

    _add_header(elements, styles, "HR")

    _add_section(elements, styles, "1. Employee Management", [
        ("View All Employees", "'Employees' → full list with search, filter by department/entity."),
        ("Add New Employee", "'Add Employee' → personal details, department, salary → Save."),
        ("Bulk Upload", "'Bulk Upload' → download CSV template → fill → upload."),
        ("Edit Employee", "Click employee → update details, department, salary."),
        ("Employee Exit", "Employee detail → 'Process Exit' → exit date, reason → relieving letter."),
    ], ["After adding employees, use 'Admin Panel → Bulk Create Accounts' for login credentials."])

    _add_section(elements, styles, "2. ESSL Biometric & Attendance", [
        ("Go to Attendance → ESSL Devices", "Register ESSL biometric machines."),
        ("Add Device", "'+ Add Device' → ICLOCK Push → enter IP (172.168.63.74), port, serial number."),
        ("Map Employees", "'Map' → '+ Add Mapping' → ESSL User ID → select HRMS employee."),
        ("Sync Attendance", "Option A: Local Sync Agent. Option B: CSV export from eTimeTrackLite."),
        ("Geo-Fence Setup", "Attendance → Geo-Fence tab → set campus center, radius, strict mode."),
        ("Manual Attendance", "'Mark Attendance' tab for manual biometric marking."),
        ("Team Records", "View all attendance records, filter by date, export."),
    ])

    _add_section(elements, styles, "3. Leave Management", [
        ("Review Requests", "'Leaves' → pending requests → Approve/Reject with comments."),
        ("Leave Policy", "'Leave Policy' → create templates → assign to employees."),
        ("Track Balances", "View/adjust employee leave balances."),
    ])

    _add_section(elements, styles, "4. Payroll Processing", [
        ("Generate Payroll", "'Payroll' → select month → 'Generate Payroll' (individual or bulk)."),
        ("Review & Edit", "Check salary breakdown, edit if needed."),
        ("Send to Finance", "After review, goes to Finance for verification."),
        ("Custom Reports", "'Custom Reports' tab → download employee data, bank details, salary as CSV."),
    ], ["Payroll Workflow: HR generates → Finance verifies → Finance marks paid → Bank export."])

    _add_section(elements, styles, "5. Recruitment", [
        ("Create Request", "'Recruitment' → 'New Request' → position, department, requirements."),
        ("Approval Flow", "HR → HOD → Principal. Track status in real-time."),
        ("Onboarding Link", "Approved → unique link generated → share with candidate."),
        ("Candidate Submits", "Candidate fills details, qualifications, documents via link."),
    ])

    _add_section(elements, styles, "6. Reports & Analytics", [
        ("Attendance Analytics", "Attendance → Analytics tab for punctuality, absenteeism charts."),
        ("Custom Reports", "Reports → Custom Reports → download employee, bank, salary data."),
        ("Payroll Dashboard", "Payroll → Dashboard tab for distribution charts and trends."),
    ])

    _add_section(elements, styles, "7. Notices", [
        ("Create Notice", "'Notices' → 'Create Notice' → audience, content, attachments."),
        ("Manage Notices", "Edit, delete, view read receipts."),
    ])

    _add_quick_ref(elements, styles)
    elements.append(Paragraph("SGI HRMS — HR Manual  |  Sanjay Ghodawat Institute  |  Confidential", styles['FooterText']))

    doc.build(elements)
    buf.seek(0)
    return buf


def generate_admin_manual():
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm, leftMargin=2*cm, rightMargin=2*cm)
    styles = _get_styles()
    elements = []

    _add_header(elements, styles, "Admin / Super Admin")

    _add_section(elements, styles, "1. Admin Panel — Users", [
        ("View All Users", "See all accounts across institutes with search."),
        ("Add User", "'+ Add User' → name, email, password, role, institute → Create."),
        ("Edit User", "Edit icon → change name, email, role, status → Save."),
        ("Reset Password", "Key icon → new password → Reset."),
        ("Bulk Create Accounts", "Creates login for all employees without accounts. Auto-generates passwords."),
    ])

    _add_section(elements, styles, "2. Admin Panel — Institutes & Data", [
        ("Manage Institutes", "Add/edit/delete institutes. Create sub-institutes."),
        ("Load Demo Data", "Populates system with sample data for testing."),
        ("Clear Data", "Removes all data (use with extreme caution!)."),
    ])

    _add_section(elements, styles, "3. Role Management", [
        ("View Roles", "'Roles' → system roles + custom roles."),
        ("Assign Role", "'Assign' on any role → search user → assign."),
        ("Create Custom Role", "'Create Role' → name, code, permissions → Save."),
    ], ["Be careful changing roles. Downgrading from 'hr' to 'employee' removes HR access."])

    _add_section(elements, styles, "4. Institute Management", [
        ("View Institutes", "All institutes with codes, types, employee counts."),
        ("Add Institute", "'Add Institute' → name, code, type, compliance body."),
        ("Sub-Institutes", "Create hierarchical structures (departments under colleges)."),
    ])

    _add_section(elements, styles, "5. Audit Trail", [
        ("View Actions", "'Audit Trail' → all system actions: who, what, when, which record."),
        ("Filter & Search", "Filter by user, action type, entity, date range."),
        ("Compliance", "Use for regulatory audits. All CRUD operations logged automatically."),
    ])

    _add_section(elements, styles, "6. Salary Revisions", [
        ("View Requests", "'Salary Revisions' → pending and approved requests."),
        ("Workflow", "Finance proposes → Principal approves/rejects → HR implements."),
        ("History", "Salary revision timeline on employee profiles."),
    ])

    _add_quick_ref(elements, styles)
    elements.append(Paragraph("SGI HRMS — Admin Manual  |  Sanjay Ghodawat Institute  |  Confidential", styles['FooterText']))

    doc.build(elements)
    buf.seek(0)
    return buf


def generate_finance_manual():
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm, leftMargin=2*cm, rightMargin=2*cm)
    styles = _get_styles()
    elements = []

    _add_header(elements, styles, "Finance Manager")

    _add_section(elements, styles, "1. Payroll Verification", [
        ("Go to Payroll", "See institute-specific payroll records pending your review."),
        ("Verify Payroll", "Review salary breakdown → 'Verify' if correct, 'Reject' if issues."),
        ("Finalize", "After verification, 'Finalize' to approve for payment."),
        ("Mark as Paid", "Once payment processed, mark as 'Paid'."),
        ("Bank Export", "'Export Bank Details' for CSV with bank account numbers."),
    ], ["Workflow: HR generates → You verify → You finalize → Mark paid → Bank export."])

    _add_section(elements, styles, "2. Salary Revisions", [
        ("Propose Revision", "'Salary Revisions' → 'New Revision' → employee → proposed salary → submit."),
        ("Approval", "Principal reviews and approves/rejects."),
        ("Track History", "View all past revision requests and status."),
    ])

    _add_section(elements, styles, "3. Reports", [
        ("Custom Reports", "Reports → Custom Reports → salary, bank, employee data as CSV."),
        ("Payroll Dashboard", "Payroll → Dashboard tab → distribution charts, monthly trends."),
        ("PF/ESI Reports", "Payroll → PF/ESI tab → provident fund, insurance details."),
    ])

    _add_quick_ref(elements, styles)
    elements.append(Paragraph("SGI HRMS — Finance Manual  |  Sanjay Ghodawat Institute  |  Confidential", styles['FooterText']))

    doc.build(elements)
    buf.seek(0)
    return buf


@router.get("/user-manual/download")
async def download_manual(role: str = "employee", current_user: dict = Depends(get_current_user)):
    """Download role-specific user manual as PDF."""
    generators = {
        "employee": generate_employee_manual,
        "hr": generate_hr_manual,
        "admin": generate_admin_manual,
        "finance": generate_finance_manual,
    }
    gen = generators.get(role)
    if not gen:
        raise HTTPException(status_code=400, detail=f"Invalid role. Choose from: {', '.join(generators.keys())}")

    buf = gen()
    return StreamingResponse(buf, media_type="application/pdf",
                             headers={"Content-Disposition": f"attachment; filename=SGI_HRMS_Manual_{role}.pdf"})
