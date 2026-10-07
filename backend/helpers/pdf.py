import io
from datetime import datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from helpers.names import full_name
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.enums import TA_CENTER, TA_RIGHT

# ==================== PDF GENERATION HELPERS ====================

def generate_salary_slip_pdf(employee: dict, payroll: dict, entity: dict) -> io.BytesIO:
    """Generate PDF salary slip"""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('Title', parent=styles['Heading1'], fontSize=16, alignment=TA_CENTER, textColor=colors.HexColor('#DC2626'))
    subtitle_style = ParagraphStyle('Subtitle', parent=styles['Normal'], fontSize=10, alignment=TA_CENTER, textColor=colors.gray)
    
    elements = []
    
    # Header
    elements.append(Paragraph(entity.get('name', 'SGI Institute'), title_style))
    elements.append(Paragraph(f"Salary Slip for {payroll.get('month', 'N/A')}", subtitle_style))
    elements.append(Spacer(1, 20))
    
    # Employee Info
    emp_data = [
        ['Employee Name:', full_name(employee), 'Employee ID:', employee.get('employee_id', '')],
        ['Department:', employee.get('department', ''), 'Designation:', employee.get('designation', '')],
        ['Bank Account:', employee.get('bank_account', 'N/A'), 'IFSC:', employee.get('ifsc_code', 'N/A')],
    ]
    emp_table = Table(emp_data, colWidths=[100, 150, 100, 150])
    emp_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('TEXTCOLOR', (0, 0), (0, -1), colors.gray),
        ('TEXTCOLOR', (2, 0), (2, -1), colors.gray),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(emp_table)
    elements.append(Spacer(1, 20))
    
    # Earnings and Deductions
    is_consolidated = (payroll.get("salary_type") or "breakdown").lower() == "consolidated"

    def _fmt(v):
        try:
            v = float(v or 0)
        except Exception:
            v = 0
        return f"Rs. {v:,.2f}" if v else "-"

    if is_consolidated:
        earnings = [
            ['EARNINGS', '', 'DEDUCTIONS', ''],
            ['Pay (CTC)', _fmt(payroll.get('consolidated_salary') or payroll.get('pay')),
                'Profession Tax', _fmt(payroll.get('professional_tax'))],
            ['Payable Days', f"{payroll.get('payable_days', 0)}/{payroll.get('month_days') or payroll.get('working_days', 0)}",
                'TDS', _fmt(payroll.get('tds'))],
            ['Basic (Earned)', _fmt(payroll.get('basic_salary')),
                'Advance', _fmt(payroll.get('advance'))],
            ['', '', 'Local Mart Deduction', _fmt(payroll.get('local_mart_deduction'))],
            ['', '', 'Other Deductions', _fmt(payroll.get('other_deductions'))],
            ['', '', '', ''],
            ['GROSS SALARY', _fmt(payroll.get('gross_salary')),
                'TOTAL DEDUCTIONS', _fmt(payroll.get('total_deductions'))],
        ]
    else:
        earnings = [
            ['EARNINGS', '', 'DEDUCTIONS', ''],
            ['Pay', _fmt(payroll.get('pay')), 'Provident Fund', _fmt(payroll.get('pf'))],
            ['AGP', _fmt(payroll.get('agp')), 'Profession Tax', _fmt(payroll.get('professional_tax'))],
            ['Gross Basic (Pay+AGP)', _fmt(payroll.get('gross_basic')), 'TDS', _fmt(payroll.get('tds'))],
            ['Basic (Earned)', _fmt(payroll.get('basic_salary')), 'Bus Charges', _fmt(payroll.get('bus_charges'))],
            ['Dearness Allowance', _fmt(payroll.get('da')), 'Advance', _fmt(payroll.get('advance'))],
            ['HRA', _fmt(payroll.get('hra')), 'Staff Quarters', _fmt(payroll.get('staff_quarters'))],
            ['CLA', _fmt(payroll.get('cla')), 'Electricity', _fmt(payroll.get('electricity'))],
            ['Special Allowance', _fmt(payroll.get('special_allowance')),
                'Local Mart Deduction', _fmt(payroll.get('local_mart_deduction'))],
            ['Allowance', _fmt(payroll.get('allowance')),
                'Late Penalty', _fmt(payroll.get('late_penalty'))],
            ['Arrears', _fmt(payroll.get('arrears')),
                'Other Deductions', _fmt(payroll.get('other_deductions'))],
            ['', '', '', ''],
            ['GROSS SALARY', _fmt(payroll.get('gross_salary')),
                'TOTAL DEDUCTIONS', _fmt(payroll.get('total_deductions'))],
        ]
    
    salary_table = Table(earnings, colWidths=[130, 120, 130, 120])
    salary_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('BACKGROUND', (0, 0), (1, 0), colors.HexColor('#DC2626')),
        ('BACKGROUND', (2, 0), (3, 0), colors.HexColor('#1f2937')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('ALIGN', (3, 0), (3, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('LINEBELOW', (0, 0), (-1, 0), 1, colors.white),
        ('LINEBELOW', (0, -2), (-1, -2), 1, colors.gray),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 1), (-1, -2), 0.5, colors.lightgrey),
    ]))
    elements.append(salary_table)
    elements.append(Spacer(1, 20))
    
    # Net Salary
    net_data = [['NET PAYABLE', _fmt(payroll.get('net_salary'))]]
    net_table = Table(net_data, colWidths=[400, 100])
    net_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 12),
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#16A34A')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
        ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
        ('TOPPADDING', (0, 0), (-1, -1), 12),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
    ]))
    elements.append(net_table)
    elements.append(Spacer(1, 30))
    
    # Attendance Summary
    att_data = [
        ['ATTENDANCE SUMMARY', '', '', ''],
        ['Days in Month', str(payroll.get('month_days') or payroll.get('working_days', 0)),
         'Present Days', str(payroll.get('present_days', 0))],
        ['Payable Days', str(payroll.get('payable_days', 0)),
         'Unpaid Days (LWP/Absent)', str(payroll.get('unapproved_absent_days', 0))],
        ['Attendance %', f"{payroll.get('attendance_percentage', 0):.1f}%", 'Processed Date', payroll.get('processed_date', 'N/A')],
    ]
    att_table = Table(att_data, colWidths=[130, 120, 130, 120])
    att_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('SPAN', (0, 0), (-1, 0)),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f3f4f6')),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.lightgrey),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(att_table)
    elements.append(Spacer(1, 40))
    
    # Footer
    footer_style = ParagraphStyle('Footer', parent=styles['Normal'], fontSize=8, textColor=colors.gray, alignment=TA_CENTER)
    elements.append(Paragraph("This is a computer-generated document. No signature required.", footer_style))
    elements.append(Paragraph(f"Generated on {datetime.now().strftime('%d %B %Y at %H:%M')}", footer_style))
    
    doc.build(elements)
    buffer.seek(0)
    return buffer

