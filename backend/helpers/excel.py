import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from fastapi.responses import StreamingResponse


def rows_to_xlsx(title: str, headers: list, rows: list, filename: str) -> StreamingResponse:
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    ws.append([title])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, len(headers)))
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(headers)
    for c in ws[2]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="FDE68A")
    for r in rows:
        ws.append(["" if v is None else v for v in r])
    for i, hd in enumerate(headers):
        col = get_column_letter(i + 1)
        candidates = [len(str(hd)) + 4, 10]
        candidates += [len(str(r[i])) + 2 for r in rows[:200] if i < len(r)]
        ws.column_dimensions[col].width = min(max(candidates), 45)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"})


def apply_sort(rows: list, sort: str, name_key: str = "employee_name",
               dept_key: str = "department", date_key: str = None):
    if not sort or not rows:
        return rows
    if sort == "employee_list":
        # Same order as the Employees list: saved display_order, then department & name
        return sorted(rows, key=lambda r: (
            float(r.get("display_order") if r.get("display_order") is not None else 1e9),
            (r.get(dept_key) or "").lower(),
            (r.get(name_key) or "").lower()))
    if sort == "name_asc":
        return sorted(rows, key=lambda r: (r.get(name_key) or "").lower())
    if sort == "name_desc":
        return sorted(rows, key=lambda r: (r.get(name_key) or "").lower(), reverse=True)
    if sort == "department":
        return sorted(rows, key=lambda r: ((r.get(dept_key) or "").lower(), (r.get(name_key) or "").lower()))
    if date_key and sort == "date_desc":
        return sorted(rows, key=lambda r: r.get(date_key) or "", reverse=True)
    if date_key and sort == "date_asc":
        return sorted(rows, key=lambda r: r.get(date_key) or "")
    return rows
