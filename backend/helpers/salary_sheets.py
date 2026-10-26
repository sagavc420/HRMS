"""OpenPyXL builders for the SGI statutory salary reports.

Pure formatting layer — all figures are passed in already-computed by the caller
(routes/salary_reports.py), which reads them from the generated monthly payroll.

Report builders:
  build_detailed_statement  — A3 landscape, 12 rows/page, repeating header, signatory footer
  build_summary_statement   — A4 portrait consolidated totals per institute × category
  build_pf_report           — Provident Fund listing
  build_pt_report           — Profession Tax listing
  build_net_pay_sheet       — Bank transfer / net pay sheet
"""
from datetime import datetime
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.page import PageMargins

TRUST_NAME = "Sou. Sushila Danchand Ghodawat Charitable Trust's"
# Fixed signatory block (confirmed with the user — matches the detailed Teaching template)
SIGNATORIES = ["Prepared By", "Checked By", "Chief Accountant", "Registrar", "Director", "Trustee"]

_thin = Side(border_style="thin", color="000000")
BOX = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="center")
GREY = PatternFill(start_color="E8E8E8", end_color="E8E8E8", fill_type="solid")
YELLOW = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")

MONEY = "#,##0"
MONEY_D = "#,##0.##"


def month_label(month: str) -> str:
    try:
        return datetime.strptime(month, "%Y-%m").strftime("%B %Y").upper()
    except Exception:
        return (month or "").upper()


def _title_cell(ws, row, last_letter, text, size=12, bold=True):
    ws.merge_cells(f"A{row}:{last_letter}{row}")
    c = ws[f"A{row}"]
    c.value = text
    c.font = Font(name="Arial", size=size, bold=bold)
    c.alignment = CENTER


def _num(cell, value, fmt=MONEY):
    cell.value = value
    cell.border = BOX
    cell.alignment = CENTER
    cell.font = Font(name="Arial", size=9)
    if isinstance(value, (int, float)):
        cell.number_format = fmt


# ======================= DETAILED SALARY STATEMENT =======================

# 33-column layout matching the manual SGI salary sheet
_DET_HEADERS = [
    "SR. NO.", "NAME OF THE EMPLOYEE", "DESIGNATION",
    "PAY", "AGP", "GROSS BASIC", "D.A.", "H.R.A.", "C.L.A.",
    "H.O.D. ALLOWANCE", "SPECIAL ALLOWANCE", "GROSS SALARY",
    "PRESENT DAYS", "BASIC", "D.A.", "H.R.A.", "C.L.A.",
    "H.O.D. ALLOWANCE", "SPECIAL ALLOWANCE", "ARREARS", "GROSS SALARY",
    "PROVIDENT FUND", "PROFESSION TAX", "ESIC", "BUS CHARGES", "TDS",
    "ADVANCE", "STAFF QUARTERS", "ELECTRICITY", "LOCAL MART DEDUCTION",
    "TOTAL DEDUCTION", "NET PAYABLE", "SIGN",
]
# keys, in column order, for the numeric columns (col 4..32). present(13) is decimal.
_DET_KEYS = [
    "pay", "agp", "gross_basic", "da_c", "hra_c", "cla_c", "hod_c", "special_c", "gross_c",
    "present", "basic_e", "da_e", "hra_e", "cla_e", "hod_e", "special_e", "arrears", "gross_e",
    "pf", "pt", "esic", "bus", "tds", "advance", "sq", "elec", "lm", "tot_ded", "net",
]
_DET_SUM_KEYS = [k for k in _DET_KEYS if k != "present"]
_DET_WIDTHS = {
    1: 6, 2: 32, 3: 20, 4: 10, 5: 9, 6: 11, 7: 10, 8: 10, 9: 9, 10: 12, 11: 13, 12: 13,
    13: 10, 14: 11, 15: 10, 16: 10, 17: 9, 18: 12, 19: 13, 20: 10, 21: 13,
    22: 11, 23: 11, 24: 9, 25: 10, 26: 9, 27: 10, 28: 12, 29: 11, 30: 13, 31: 12, 32: 13, 33: 10,
}


def build_detailed_statement(ws, *, institute_name, title, monthly_days, rows, rows_per_page=12):
    """Populate `ws` with an A3 salary statement. `rows` = list of dicts (see _DET_KEYS)."""
    last_col = len(_DET_HEADERS)
    last_letter = get_column_letter(last_col)

    _title_cell(ws, 1, last_letter, TRUST_NAME, 12)
    _title_cell(ws, 2, last_letter, institute_name, 12)
    _title_cell(ws, 3, last_letter, title, 11)

    # Monthly days note (right side, row 4)
    ws.merge_cells("N4:U4")
    c = ws["N4"]
    c.value = f"MONTHLY DAYS :  {monthly_days}"
    c.font = Font(name="Arial", size=10, bold=True)
    c.alignment = Alignment(horizontal="right", vertical="center")

    # Row 6: super-headers
    hdr_font = Font(name="Arial", size=10, bold=True)
    for a, b, text in [("D6", "L6", "MONTHLY SALARY (FIXED)"),
                       ("N6", "U6", "EARNED THIS MONTH"),
                       ("V6", "AE6", "DEDUCTIONS")]:
        ws.merge_cells(f"{a}:{b}")
        cc = ws[a]
        cc.value = text
        cc.font = hdr_font
        cc.alignment = CENTER
        cc.fill = GREY
        cc.border = BOX

    # Row 7: column labels
    for idx, h in enumerate(_DET_HEADERS, start=1):
        cc = ws.cell(row=7, column=idx, value=h)
        cc.font = Font(name="Arial", size=8, bold=True)
        cc.alignment = CENTER
        cc.fill = GREY
        cc.border = BOX

    data_start = 8
    for i, r in enumerate(rows):
        row = data_start + i
        # SR / Name / Designation
        sr = ws.cell(row=row, column=1, value=i + 1)
        sr.border = BOX; sr.alignment = CENTER; sr.font = Font(name="Arial", size=9)
        nm = ws.cell(row=row, column=2, value=r.get("name", ""))
        nm.border = BOX; nm.alignment = LEFT; nm.font = Font(name="Arial", size=9)
        dg = ws.cell(row=row, column=3, value=r.get("designation", ""))
        dg.border = BOX; dg.alignment = LEFT; dg.font = Font(name="Arial", size=8)
        # numeric columns 4..32
        for j, key in enumerate(_DET_KEYS):
            col = 4 + j
            fmt = MONEY_D if key == "present" else MONEY
            _num(ws.cell(row=row, column=col), round(float(r.get(key) or 0), 2), fmt)
        # signature column
        sgn = ws.cell(row=row, column=33, value="")
        sgn.border = BOX
        ws.row_dimensions[row].height = 26
        # manual page break after every `rows_per_page` data rows
        if (i + 1) % rows_per_page == 0 and (i + 1) < len(rows):
            ws.row_breaks.append(Break(id=row))

    # TOTAL row
    total_row = data_start + len(rows)
    t1 = ws.cell(row=total_row, column=1, value="")
    t1.border = BOX; t1.fill = GREY
    tl = ws.cell(row=total_row, column=2, value="TOTAL")
    tl.font = Font(name="Arial", size=10, bold=True); tl.alignment = CENTER; tl.fill = GREY; tl.border = BOX
    ws.cell(row=total_row, column=3, value="").border = BOX
    for j, key in enumerate(_DET_KEYS):
        col = 4 + j
        cc = ws.cell(row=total_row, column=col)
        cc.border = BOX; cc.fill = GREY; cc.alignment = CENTER
        cc.font = Font(name="Arial", size=9, bold=True)
        if key == "present":
            cc.value = ""
        else:
            cc.value = round(sum(float(r.get(key) or 0) for r in rows), 2)
            cc.number_format = MONEY
    ws.cell(row=total_row, column=33, value="").border = BOX

    # Column widths
    for col_num, w in _DET_WIDTHS.items():
        ws.column_dimensions[get_column_letter(col_num)].width = w
    ws.row_dimensions[6].height = 22
    ws.row_dimensions[7].height = 46

    # Repeat the title + header block on every printed page
    ws.print_title_rows = "1:7"
    ws.freeze_panes = "A8"

    # A3 landscape, fit width to one page, flow height across pages
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 8  # A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True
    ws.page_margins = PageMargins(left=0.2, right=0.2, top=0.5, bottom=0.6, header=0.3, footer=0.3)

    # Signatory footer + page numbers (print view)
    ws.oddFooter.center.text = "        ".join(SIGNATORIES)
    ws.oddFooter.right.text = "Page &P of &N"
    ws.evenFooter.center.text = ws.oddFooter.center.text
    ws.evenFooter.right.text = ws.oddFooter.right.text


# ======================= SUMMARY STATEMENT =======================

_SUM_HEADERS = ["SR. NO.", "PARTICULARS", "INSTITUTE", "NO OF EMPLOYEE",
                "FIXED GROSS SALARY", "ACTUAL GROSS SALARY", "TOTAL DEDUCTION",
                "NET PAY", "BANK TRANSFER", "CHEQUE", "TOTAL BANK + CHEQUE"]


def build_summary_statement(ws, *, month, group_rows, grand):
    """group_rows: list of dicts {particulars, institute, employees, fixed_gross,
    actual_gross, total_deduction, net_pay, bank, cheque}. grand: same totals."""
    last_letter = get_column_letter(len(_SUM_HEADERS))
    _title_cell(ws, 1, last_letter, "SANJAY GHODAWAT INSTITUTE", 13)
    _title_cell(ws, 2, last_letter, f"SALARY SUMMARY STATEMENT FOR THE MONTH OF {month_label(month)}", 11)

    hdr_row = 4
    for idx, h in enumerate(_SUM_HEADERS, start=1):
        cc = ws.cell(row=hdr_row, column=idx, value=h)
        cc.font = Font(name="Arial", size=9, bold=True)
        cc.alignment = CENTER; cc.fill = GREY; cc.border = BOX
    ws.row_dimensions[hdr_row].height = 40

    r = hdr_row + 1
    for i, g in enumerate(group_rows, start=1):
        ws.cell(row=r, column=1, value=i).border = BOX
        ws.cell(row=r, column=1).alignment = CENTER
        pc = ws.cell(row=r, column=2, value=g["particulars"]); pc.border = BOX; pc.alignment = LEFT
        pc.font = Font(name="Arial", size=9)
        ic = ws.cell(row=r, column=3, value=g.get("institute", "")); ic.border = BOX; ic.alignment = CENTER
        ic.font = Font(name="Arial", size=9)
        _num(ws.cell(row=r, column=4), g["employees"], "0")
        for col, key in [(5, "fixed_gross"), (6, "actual_gross"), (7, "total_deduction"),
                         (8, "net_pay"), (9, "bank"), (10, "cheque")]:
            _num(ws.cell(row=r, column=col), round(float(g.get(key) or 0), 2))
        _num(ws.cell(row=r, column=11), round(float(g.get("bank", 0)) + float(g.get("cheque", 0)), 2))
        r += 1

    # GRAND TOTAL
    gl = ws.cell(row=r, column=2, value="GRAND TOTAL")
    gl.font = Font(name="Arial", size=10, bold=True); gl.alignment = CENTER; gl.fill = YELLOW; gl.border = BOX
    for col in (1, 3):
        ws.cell(row=r, column=col, value="").border = BOX
        ws.cell(row=r, column=col).fill = YELLOW
    _num(ws.cell(row=r, column=4), grand["employees"], "0")
    ws.cell(row=r, column=4).fill = YELLOW
    ws.cell(row=r, column=4).font = Font(name="Arial", size=9, bold=True)
    for col, key in [(5, "fixed_gross"), (6, "actual_gross"), (7, "total_deduction"),
                     (8, "net_pay"), (9, "bank"), (10, "cheque")]:
        cc = ws.cell(row=r, column=col)
        _num(cc, round(float(grand.get(key) or 0), 2))
        cc.fill = YELLOW; cc.font = Font(name="Arial", size=9, bold=True)
    tc = ws.cell(row=r, column=11)
    _num(tc, round(float(grand.get("bank", 0)) + float(grand.get("cheque", 0)), 2))
    tc.fill = YELLOW; tc.font = Font(name="Arial", size=9, bold=True)

    widths = {1: 7, 2: 24, 3: 12, 4: 14, 5: 18, 6: 18, 7: 16, 8: 16, 9: 16, 10: 14, 11: 18}
    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w

    _signature_block(ws, start_row=r + 3, last_col=len(_SUM_HEADERS))

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True


# ======================= PF / PT LISTINGS =======================

def _simple_listing(ws, *, institute_name, title, headers, data_rows, widths,
                     total_cols=None, paper=9, signatures=False, last_label_col=2):
    last_letter = get_column_letter(len(headers))
    _title_cell(ws, 1, last_letter, TRUST_NAME, 11)
    _title_cell(ws, 2, last_letter, institute_name, 11)
    _title_cell(ws, 3, last_letter, title, 11)

    hdr_row = 5
    for idx, h in enumerate(headers, start=1):
        cc = ws.cell(row=hdr_row, column=idx, value=h)
        cc.font = Font(name="Arial", size=9, bold=True)
        cc.alignment = CENTER; cc.fill = GREY; cc.border = BOX

    r = hdr_row + 1
    total_cols = total_cols or []
    sums = {c: 0.0 for c in total_cols}
    for i, row in enumerate(data_rows, start=1):
        for col, val in enumerate(row, start=1):
            cc = ws.cell(row=r, column=col)
            if col == 2:  # name column, left
                cc.value = val; cc.alignment = LEFT; cc.font = Font(name="Arial", size=9); cc.border = BOX
            elif isinstance(val, (int, float)):
                _num(cc, val)
                if col in sums:
                    sums[col] += float(val)
            else:
                cc.value = val; cc.alignment = CENTER; cc.font = Font(name="Arial", size=9); cc.border = BOX
        r += 1

    if total_cols:
        tl = ws.cell(row=r, column=last_label_col, value="TOTAL")
        tl.font = Font(name="Arial", size=10, bold=True); tl.alignment = CENTER; tl.fill = GREY; tl.border = BOX
        for col in range(1, len(headers) + 1):
            if col == last_label_col:
                continue
            cc = ws.cell(row=r, column=col)
            cc.border = BOX; cc.fill = GREY
            if col in sums:
                cc.value = round(sums[col], 2)
                cc.number_format = MONEY
                cc.font = Font(name="Arial", size=9, bold=True)
                cc.alignment = CENTER

    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w

    if signatures:
        _signature_block(ws, start_row=r + 3, last_col=len(headers))

    ws.page_setup.orientation = "portrait"
    ws.page_setup.paperSize = paper
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True
    ws.print_title_rows = "1:5"


def build_pt_report(ws, *, institute_name, month, rows):
    """rows: list of [sr, name, gross_salary, pt_amount, gender]."""
    _simple_listing(
        ws,
        institute_name=institute_name,
        title=f"PROFESSIONAL TAX LISTING FOR THE MONTH - {month_label(month)}",
        headers=["Sr.No.", "Name Of Employee", "Gross Salary", "P.T. Amount", "Gender"],
        data_rows=rows,
        widths={1: 8, 2: 38, 3: 16, 4: 14, 5: 12},
        total_cols=[3, 4],
    )


def build_pf_report(ws, *, institute_name, month, rows):
    """rows: list of [sr, name, basic_da, pf_employee, pf_employer, total]."""
    _simple_listing(
        ws,
        institute_name=institute_name,
        title=f"PROVIDENT FUND LISTING FOR THE MONTH - {month_label(month)}",
        headers=["Sr.No.", "Name Of Employee", "Basic + D.A.", "P.F. (Employee)",
                 "P.F. (Employer)", "Total P.F."],
        data_rows=rows,
        widths={1: 8, 2: 38, 3: 16, 4: 15, 5: 15, 6: 15},
        total_cols=[3, 4, 5, 6],
    )


def build_net_pay_sheet(ws, *, institute_name, month, rows):
    """rows: list of [sr, bank_ac, name, net_salary, narration]."""
    _simple_listing(
        ws,
        institute_name=institute_name,
        title=f"SALARY - MONTH {month_label(month)}",
        headers=["Sr.No.", "Bank A/C No", "Employee Name", "Net Salary", "Narration"],
        data_rows=rows,
        widths={1: 8, 2: 22, 3: 36, 4: 16, 5: 26},
        total_cols=[4],
        last_label_col=3,
        signatures=True,
    )


def _signature_block(ws, *, start_row, last_col):
    """Lay the 6 signatory labels across two rows (3 per row), centred over the sheet."""
    span = max(1, last_col // 3)
    labels = SIGNATORIES
    r = start_row
    for pos, label in enumerate(labels):
        col_block = pos % 3
        if pos == 3:
            r = start_row + 3
        start_c = col_block * span + 1
        end_c = min(start_c + span - 1, last_col)
        try:
            ws.merge_cells(start_row=r, start_column=start_c, end_row=r, end_column=end_c)
        except Exception:
            pass
        cc = ws.cell(row=r, column=start_c, value=label)
        cc.alignment = CENTER
        cc.font = Font(name="Arial", size=9, bold=True)



# ======================= TEMPLATED (CUSTOM-HEAD) STATEMENT =======================

def build_templated_statement(ws, *, institute_name, title, monthly_days, heads, rows,
                              rows_per_page=12):
    """A salary statement whose COLUMNS come from a salary template.

    heads : ordered list of {head_id, label, bucket}  (bucket: earning|deduction|info)
    rows  : list of {name, designation, values:{head_id: number}}

    Reuses the standard SGI page frame (trust/institute/title, EARNINGS/DEDUCTIONS
    super-headers, TOTAL row, signatory footer). Three columns are always computed
    and appended: GROSS SALARY (sum of earnings), TOTAL DEDUCTION (sum of deductions)
    and NET PAYABLE (gross − deductions)."""
    info = [h for h in heads if h.get("bucket") == "info"]
    earns = [h for h in heads if h.get("bucket") == "earning"]
    deds = [h for h in heads if h.get("bucket") == "deduction"]

    # Ordered column plan: (kind, head_or_None). kind drives the value + totalling.
    col_defs = [("sr", None), ("name", None), ("desig", None)]
    col_defs += [("head", h) for h in info]
    col_defs += [("head", h) for h in earns]
    col_defs.append(("gross", None))
    col_defs += [("head", h) for h in deds]
    col_defs.append(("totded", None))
    col_defs.append(("net", None))
    col_defs.append(("sign", None))

    headers = []
    for kind, h in col_defs:
        headers.append({"sr": "SR. NO.", "name": "NAME OF THE EMPLOYEE", "desig": "DESIGNATION",
                        "gross": "GROSS SALARY", "totded": "TOTAL DEDUCTION", "net": "NET PAYABLE",
                        "sign": "SIGN"}.get(kind, (h or {}).get("label", "").upper()))
    last_col = len(headers)
    last_letter = get_column_letter(last_col)

    _title_cell(ws, 1, last_letter, TRUST_NAME, 12)
    _title_cell(ws, 2, last_letter, institute_name, 12)
    _title_cell(ws, 3, last_letter, title, 11)

    md = ws.cell(row=4, column=last_col, value=f"MONTHLY DAYS :  {monthly_days}")
    md.font = Font(name="Arial", size=10, bold=True)
    md.alignment = Alignment(horizontal="right", vertical="center")

    # Column index ranges for the EARNINGS / DEDUCTIONS super-headers (row 5)
    info_start = 4
    earn_start = info_start + len(info)
    gross_col = earn_start + len(earns)
    ded_start = gross_col + 1
    totded_col = ded_start + len(deds)

    def _super(c1, c2, text):
        if c2 < c1:
            return
        ws.merge_cells(f"{get_column_letter(c1)}5:{get_column_letter(c2)}5")
        cc = ws[f"{get_column_letter(c1)}5"]
        cc.value = text
        cc.font = Font(name="Arial", size=10, bold=True)
        cc.alignment = CENTER; cc.fill = GREY; cc.border = BOX

    if earns:
        _super(earn_start, gross_col, "EARNINGS")
    if deds:
        _super(ded_start, totded_col, "DEDUCTIONS")

    for idx, h in enumerate(headers, start=1):
        cc = ws.cell(row=6, column=idx, value=h)
        cc.font = Font(name="Arial", size=8, bold=True)
        cc.alignment = CENTER; cc.fill = GREY; cc.border = BOX

    data_start = 7
    money_cols = {}  # col -> running sum (skip info columns in totals)
    for ri, r in enumerate(rows):
        row = data_start + ri
        vals = r.get("values") or {}
        gross = round(sum(float(vals.get(h["head_id"]) or 0) for h in earns), 2)
        totded = round(sum(float(vals.get(h["head_id"]) or 0) for h in deds), 2)
        net = round(gross - totded, 2)
        for ci, (kind, h) in enumerate(col_defs, start=1):
            cell = ws.cell(row=row, column=ci)
            cell.border = BOX
            cell.font = Font(name="Arial", size=9)
            if kind == "sr":
                cell.value = ri + 1; cell.alignment = CENTER
            elif kind == "name":
                cell.value = r.get("name", ""); cell.alignment = LEFT
            elif kind == "desig":
                cell.value = r.get("designation", ""); cell.alignment = LEFT
                cell.font = Font(name="Arial", size=8)
            elif kind == "sign":
                cell.value = ""
            else:
                if kind == "head":
                    v = round(float(vals.get(h["head_id"]) or 0), 2)
                    is_info = h.get("bucket") == "info"
                    cell.number_format = MONEY_D if is_info else MONEY
                    if not is_info:
                        money_cols[ci] = money_cols.get(ci, 0.0) + v
                elif kind == "gross":
                    v = gross; cell.number_format = MONEY; money_cols[ci] = money_cols.get(ci, 0.0) + v
                elif kind == "totded":
                    v = totded; cell.number_format = MONEY; money_cols[ci] = money_cols.get(ci, 0.0) + v
                else:  # net
                    v = net; cell.number_format = MONEY; money_cols[ci] = money_cols.get(ci, 0.0) + v
                cell.value = v; cell.alignment = CENTER
        ws.row_dimensions[row].height = 24
        if (ri + 1) % rows_per_page == 0 and (ri + 1) < len(rows):
            ws.row_breaks.append(Break(id=row))

    # TOTAL row
    total_row = data_start + len(rows)
    t2 = ws.cell(row=total_row, column=2, value="TOTAL")
    t2.font = Font(name="Arial", size=10, bold=True); t2.alignment = CENTER; t2.fill = GREY; t2.border = BOX
    for ci in range(1, last_col + 1):
        if ci == 2:
            continue
        cc = ws.cell(row=total_row, column=ci)
        cc.border = BOX; cc.fill = GREY; cc.alignment = CENTER
        cc.font = Font(name="Arial", size=9, bold=True)
        if ci in money_cols:
            cc.value = round(money_cols[ci], 2); cc.number_format = MONEY

    # Column widths
    ws.column_dimensions["A"].width = 6
    ws.column_dimensions["B"].width = 32
    ws.column_dimensions["C"].width = 20
    for ci, (kind, h) in enumerate(col_defs, start=1):
        if kind in ("sr", "name", "desig"):
            continue
        label = headers[ci - 1]
        ws.column_dimensions[get_column_letter(ci)].width = max(10, min(16, len(label) // 2 + 8))
    ws.row_dimensions[5].height = 20
    ws.row_dimensions[6].height = 42

    ws.print_title_rows = "1:6"
    ws.freeze_panes = f"A{data_start}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 8  # A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True
    ws.page_margins = PageMargins(left=0.2, right=0.2, top=0.5, bottom=0.6, header=0.3, footer=0.3)
    ws.oddFooter.center.text = "        ".join(SIGNATORIES)
    ws.oddFooter.right.text = "Page &P of &N"
    ws.evenFooter.center.text = ws.oddFooter.center.text
    ws.evenFooter.right.text = ws.oddFooter.right.text
