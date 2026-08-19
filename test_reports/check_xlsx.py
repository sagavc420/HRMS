import openpyxl, sys
for f in ["/tmp/co_1.xlsx", "/tmp/co_2.xlsx"]:
    print("=== ", f)
    wb = openpyxl.load_workbook(f)
    ws = wb.active
    print("sheet:", ws.title, "dims:", ws.dimensions)
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i > 12:
            break
        print([str(c)[:28] if c is not None else '' for c in row])
