# RCA — SGI HRMS Excel Salary Template "Records" view: HRA flat ₹18,700 for every employee

**Scope:** Read-only RCA on PRODUCTION (`https://hrms.sginstitute.in`), DB `talent-pipeline-65-test_database`, active run `711acef1-982b-4c0f-a4d7-462cafdded2e`. Nothing modified.

**Verdict:** TEMPLATE-CONFIG BUG. NOT a code bug, NOT a data issue. The "HRA" column in the "SGJC Teaching" template is hard-coded as a formula `13700+5000` (= 18700) that ignores the employee entirely. The employee masters AND the payroll records already hold the CORRECT per-employee HRA — the template simply never reads them.

---

## 1. The template (`salary_excel_templates`, projection excluded `file_b64`)

Matched template for ADHOC(SGJC) / Teaching(SGJC):
- `_id`: `6aed51f75ae61030fb9b38b6`
- `template_id`: `xltmpl_389e1eaa`
- `name`: **"SGJC Teaching"**
- `applies_to.appointment_types`: `["ADHOC(SGJC)"]`, `applies_to.categories`: `["Teaching(SGJC)"]`
- `locked: true`, file `SGJC.xlsx`, sheet `TEACHING ATIGRE`

Column definitions (col_letter | header | kind | field_key | formula | constant | role):

| col | header | kind | field_key | formula | constant | role |
|-----|--------|------|-----------|---------|----------|------|
| A | SR. NO. | serial | — | — | 1 | — |
| B | NAME OF THE EMPLOYEE | field | employee_name | — | — | — |
| C | DESIGNATION | field | designation | — | — | — |
| D | PAY SCALE | field | appointment_type | — | — | — |
| E | CONSOLIDATED SALARY PM | field | ctc_basic | — | — | basic |
| **F** | **HRA** | **formula** | **null** | **`13700+5000`** | **null** | **hra** |
| G | GROSS SALARY | formula | — | `+[CONSOLIDATED SALARY PM]+[HRA]` | — | gross |
| H | PRESENT DAYS | field | present_days | — | — | — |
| I | BASIC / EARNED CONSOLIDATED SALARY PM | formula | — | `[CONSOLIDATED SALARY PM]/31*[PRESENT DAYS]` | — | — |
| **J** | **EARNED HRA** | **formula** | **null** | **`+[HRA]/31*[PRESENT DAYS]`** | **null** | — |
| K | ARREARS OF PREVIOUS MONTHS | constant | — | — | null | — |
| L | TOTAL EARNINGS | formula | — | `ROUND(SUM([...I],[...J],[...K]),0)` | — | — |
| M | PROVIDENT FUND | formula | — | `+[...I]*12%` | — | — |
| N | PROFESSION TAX | field | professional_tax | — | — | — |
| O | BUS CHARGES | field | bus_charges | — | — | — |
| P | TDS | field | tds | — | — | — |
| Q | ELECTRICITY | field | electricity | — | — | — |
| R | ESIC | field | esic | — | — | — |
| S | LOCALMART | field | local_mart | — | — | — |
| T | TOTAL DEDUCTION | formula | — | `SUM([M],[N],[O],[P],[Q],[R],[S])` | — | deductions |
| U | NET PAYABLE | formula | — | `ROUND(SUM([L]-[T]),0)` | — | net |
| V | SIGNATURE | constant | — | — | null | — |

**The HRA column (F)** — the one the user asked about specifically — is `kind="formula"`, `formula="13700+5000"`, `field_key=null`, `constant=null`, `role="hra"`. `13700 + 5000 = 18700`. This is a constant arithmetic expression with no employee reference, so it resolves to **18700 for every row**. It is NOT `kind=constant`, and it is NOT `kind=field field_key=hra/ctc_hra` — it is a hard-coded formula.

**EARNED HRA (J)** = `+[HRA]/31*[PRESENT DAYS]` → references col F, so it prorates the flat 18700 (e.g. 18700/31*30 = 18096.7 ≈ 18,097, matching the screenshot).

**GROSS SALARY (G)** = `[CONSOLIDATED SALARY PM]+[HRA]` = consolidated + 18700 (matches ISHWAR 10,000+18,700=28,700).

> Note: the sibling template "SGJC GURUMAULI SERVICES" (`xltmpl_84e1a66e`) does this correctly — its HRA column (G) is `kind=field`, `field_key="ctc_hra"`, `role="hra"`. So there is in-app precedent for a per-employee HRA mapping.

## 2. Employee masters (`employees`) — per-employee HRA IS stored and DOES vary

| name | employee_id | salary_type | consolidated_salary | basic_salary | agp | da / da_% | **hra (stored)** | pf_applicable | provident_fund |
|------|-------------|-------------|---------------------|--------------|-----|-----------|-----------------|---------------|----------------|
| ISHWAR MARUTI KURHADE | EMP5C79FD49 | breakdown | 28700 | 10000 | 0 | 0 / 0 | **18700** | — | 1200 |
| SACHIN MAHADEV SHRAWASTHI | EMP272D26E1 | breakdown | 41200 | 41200 | 0 | 0 / 0 | **0** | true | 1800 |
| ABHIJEET MADHUKAR PARIT | EMP0B57324B | breakdown | 14000 | 10000 | 0 | 0 / 0 | **4000** | — | 1200 |

Masters store the correct, DIFFERENT HRA per employee (18700, 0, 4000) — they do NOT all store 18700.

## 3. Payroll records (`payroll`, month `2026-10`) — also correct and varied

| employee_id | hra | basic_salary | da | gross_salary | present_days |
|-------------|-----|--------------|-----|--------------|--------------|
| EMP5C79FD49 (ISHWAR) | 18700 | 10000 | 0 | 28700 | 26 |
| EMP272D26E1 (SACHIN) | 0 | 41200 | 0 | 41200 | 25.5 |
| EMP0B57324B (ABHIJEET) | 4000 | 10000 | 0 | 14000 | 25.5 |

`payroll.hra` holds the correct per-employee value — exactly what `field_values()` returns for `field_key="hra"` (`p.get("hra")`).

## 4. Root cause

The HRA column (col F) of template "SGJC Teaching" (`xltmpl_389e1eaa`, `_id 6aed51f75ae61030fb9b38b6`) is defined as `kind="formula"` with the hard-coded expression **`13700+5000` = 18700**. `compute_template_row` faithfully evaluates it to 18700 for every row because the formula contains no employee/field reference. The downstream EARNED HRA (J) and GROSS SALARY (G) reference col F, so they inherit the flat value. `excel_payroll.mapped_financials` then picks this HRA (role="hra") into the Records view.

The code path is working as designed — it evaluates whatever the template defines. The bug is purely in the template's column definition. Confirmed:
- HRA column is `kind="formula"` (`13700+5000`), NOT `kind=constant` and NOT `kind=field field_key=hra/ctc_hra`.
- Employee masters do NOT all store 18700 — they store 18700 / 0 / 4000. `payroll.hra` matches.

## 5. Fix (no deploy, no code change)

HR must edit the "SGJC Teaching" template in the in-app template editor and re-map the **HRA** column (col F) from the hard-coded formula `13700+5000` to **`kind=field`, `field_key=hra`** (role `hra`) — mirroring how the "SGJC GURUMAULI SERVICES" template already maps its HRA column (there via `ctc_hra`). After re-mapping and regenerating the sheet, HRA will resolve per employee: ISHWAR → 18,700, SACHIN → 0, ABHIJEET → 4,000; EARNED HRA and GROSS SALARY (which reference the HRA column) will then prorate/compute correctly per employee.

No source fix and no redeploy are required — the data (masters + payroll) is already correct; only the template column mapping is wrong.
