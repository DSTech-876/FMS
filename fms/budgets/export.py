"""Exports budgets in the department's "Cash flow.xlsx" layout.

The workbook shipped with the project is used as a template, so exported
files keep its exact rows, styling, subtotal and "Total to Date" / "Balance
on Budget" formulas. Budget figures are written into the "Budget" (F) and
monthly (G-R, April-March) columns of the row whose Obj/S1/S2/S3 code
matches each line item's chart-of-account code.
"""
from __future__ import annotations

import re
from datetime import MAXYEAR, MINYEAR, datetime
from io import BytesIO
from pathlib import Path

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import BudgetSubmission, ChartOfAccount

HEADER_ROW = 4
FIRST_DATA_ROW = 5
BUDGET_COL = 6  # F
FIRST_MONTH_COL = 7  # G (April)
LAST_COL = 20  # T, "Balance on Budget"
TITLE_CELL = "E2"
EXTERNAL_REF_RE = re.compile(r"\[\d+\]")


class ExportError(Exception):
    pass


def _row_code(ws, row: int) -> str | None:
    values = [ws.cell(row, col).value for col in range(1, 5)]
    if not isinstance(values[0], (int, float)):
        return None
    obj, s1, s2, s3 = (int(v or 0) for v in values)
    return ChartOfAccount.build_code(obj, s1, s2, s3)


def _aggregate(submissions: list[BudgetSubmission]) -> dict[str, dict]:
    """Sum line items by account code across the given submissions."""
    totals: dict[str, dict] = {}
    for submission in submissions:
        for item in submission.line_items:
            amounts = item.monthly_amounts or []
            if len(amounts) != 12:
                raise ExportError(
                    f"Submission {submission.id} has {len(amounts)} monthly amounts "
                    "for account "
                    f"{item.account.code}; expected 12 (Apr-Mar)."
                )
            entry = totals.setdefault(
                item.account.code,
                {"description": item.account.description, "annual": 0.0, "monthly": [0.0] * 12},
            )
            entry["annual"] += float(item.annual_amount or 0)
            for m in range(12):
                entry["monthly"][m] += float(amounts[m] or 0)
    return totals


def _is_section_header(ws, row: int) -> bool:
    return isinstance(ws.cell(row, 1).value, (int, float)) and not ws.cell(row, 3).value and not ws.cell(row, 4).value


def _repair_section_subtotals(ws) -> None:
    """Point every section header's subtotal (F-T) at its whole section, and
    make the "TOTAL HEAD" row sum those repaired section headers.

    Some headers in the template have no subtotal formula or a range that
    stops short of the section's last line, which would leave exported
    figures out of the "TOTAL HEAD" row. The total row itself can also be a
    literal value (e.g. a stale 0) rather than a formula, which otherwise
    leaves "Total to Date"/"Balance on Budget" at zero even though the
    section subtotals are correct.
    """
    headers = [r for r in range(FIRST_DATA_ROW, ws.max_row + 1) if _is_section_header(ws, r)]
    total_row = next(
        (r for r in range(FIRST_DATA_ROW, ws.max_row + 1)
         if isinstance(ws.cell(r, 1).value, str) and ws.cell(r, 1).value.strip().lower() == "total head"),
        ws.max_row + 1,
    )
    for i, row in enumerate(headers):
        last = (headers[i + 1] if i + 1 < len(headers) else total_row) - 1
        if last <= row:
            continue
        for col in range(BUDGET_COL, LAST_COL + 1):
            letter = get_column_letter(col)
            ws.cell(row, col).value = f"=SUM({letter}{row + 1}:{letter}{last})"

    if headers and total_row <= ws.max_row:
        for col in range(BUDGET_COL, LAST_COL + 1):
            letter = get_column_letter(col)
            refs = "+".join(f"{letter}{row}" for row in headers)
            ws.cell(total_row, col).value = f"={refs}"


def build_cash_flow_workbook(
    template_path: str | Path,
    submissions: list[BudgetSubmission],
    *,
    fiscal_year: str,
    title: str,
) -> BytesIO:
    """Return an .xlsx (in memory) in the cash-flow template's layout."""
    template_path = Path(template_path)
    if not template_path.is_file():
        raise ExportError(f"Cash-flow template not found at {template_path}.")
    wb = openpyxl.load_workbook(template_path)
    ws = wb.active

    # The template links to another workbook that isn't shipped; drop those
    # links so Excel doesn't prompt to update them, and blank the cells.
    wb._external_links = []
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("=") and EXTERNAL_REF_RE.search(cell.value):
                cell.value = None

    match = re.match(r"^(\d{4})-(\d{4})$", fiscal_year) if isinstance(fiscal_year, str) else None
    if not match or int(match.group(2)) != int(match.group(1)) + 1:
        raise ExportError(f"Fiscal year '{fiscal_year}' is not in the expected 'YYYY-YYYY' format.")
    start_year = int(match.group(1))
    # The monthly headers run into the following year, so both must be valid datetime years.
    if not MINYEAR <= start_year < MAXYEAR:
        raise ExportError(f"Fiscal year '{fiscal_year}' is out of range.")
    ws.cell(HEADER_ROW, BUDGET_COL).value = f"Budget \n{fiscal_year}"
    for m in range(12):
        year = start_year if m < 9 else start_year + 1
        ws.cell(HEADER_ROW, FIRST_MONTH_COL + m).value = datetime(year, (m + 3) % 12 + 1, 1)
    ws[TITLE_CELL] = title

    totals = _aggregate(submissions)
    _repair_section_subtotals(ws)
    written = set()
    for row in range(FIRST_DATA_ROW, ws.max_row + 1):
        code = _row_code(ws, row)
        if code is None or code not in totals:
            continue
        entry = totals[code]
        ws.cell(row, BUDGET_COL).value = round(entry["annual"], 2)
        for m, amount in enumerate(entry["monthly"]):
            ws.cell(row, FIRST_MONTH_COL + m).value = round(amount, 2)
        written.add(code)

    unmapped = {code: entry for code, entry in totals.items() if code not in written}
    if unmapped:
        _add_unmapped_sheet(wb, ws, unmapped)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def _add_unmapped_sheet(wb, template_ws, unmapped: dict[str, dict]) -> None:
    """Lines whose account code has no row in the template are listed on a
    separate sheet so no budget figure is silently dropped."""
    ws = wb.create_sheet("Unmapped lines")
    headers = ["Code", "Description", "Budget"] + [
        template_ws.cell(HEADER_ROW, FIRST_MONTH_COL + m).value for m in range(12)
    ] + ["Total to Date", "Balance on Budget"]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="FFFFC000")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        if isinstance(cell.value, datetime):
            cell.number_format = "mmm-yy"
    for r, (code, entry) in enumerate(sorted(unmapped.items()), start=2):
        ws.append([code, entry["description"], round(entry["annual"], 2)]
                  + [round(a, 2) for a in entry["monthly"]]
                  + [f"=SUM(D{r}:O{r})", f"=C{r}-P{r}"])
        for cell in ws[r][2:]:
            cell.number_format = template_ws.cell(FIRST_DATA_ROW + 1, BUDGET_COL).number_format
    ws.column_dimensions["B"].width = 45
