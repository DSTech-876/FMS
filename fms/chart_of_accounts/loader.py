"""Parses the department's cash-flow workbook into ChartOfAccount rows.

The workbook encodes a 4-segment code per row: Obj, S1, S2, S3, plus a
description. Header/subtotal rows have S1 == S2 == S3 == 0 (or blank).
Codes are rendered as ``{Obj}{S1}.{S2}.{S3}`` (e.g. 2/1/1/5 -> ``21.1.5``).
"""
from __future__ import annotations

from pathlib import Path
from io import BytesIO
import re
from datetime import date

from ..extensions import db
from ..models import ChartOfAccount

HEADER_ROW_MARKERS = {"obj", "total head"}


def load_accounts_from_workbook(path: str | Path) -> list[dict]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active
    accounts: list[dict] = []

    for row in ws.iter_rows(min_row=1, values_only=True):
        if not row or row[0] is None:
            continue
        obj = row[0]
        if isinstance(obj, str) and obj.strip().lower() in HEADER_ROW_MARKERS:
            continue
        if not isinstance(obj, (int, float)):
            continue

        s1 = row[1] or 0
        s2 = row[2] or 0
        s3 = row[3] or 0
        description = row[4]
        if not description:
            continue

        is_header = s1 == 0 or (s2 == 0 and s3 == 0)
        code = ChartOfAccount.build_code(int(obj), int(s1), int(s2), int(s3))
        accounts.append(
            {
                "code": code,
                "obj": int(obj),
                "s1": int(s1),
                "s2": int(s2),
                "s3": int(s3),
                "description": str(description).strip(),
                "is_header": bool(is_header),
            }
        )
    return accounts


def seed_chart_of_accounts(path: str | Path) -> int:
    """Idempotently insert any accounts from the workbook not already present.
    Returns the number of newly inserted rows."""
    accounts = load_accounts_from_workbook(path)
    existing_codes = {c.code for c in ChartOfAccount.query.all()}
    inserted = 0
    for data in accounts:
        if data["code"] in existing_codes:
            continue
        db.session.add(ChartOfAccount(**data))
        existing_codes.add(data["code"])
        inserted += 1
    db.session.commit()
    return inserted


class WorkbookImportError(Exception):
    pass


def _current_fiscal_year() -> str:
    today = date.today()
    start = today.year if today.month >= 4 else today.year - 1
    return f"{start}-{start + 1}"


def parse_workbook_import(
    stream: BytesIO,
) -> tuple[str, str, str | None, list[dict], list[dict]]:
    """Parse the department cash-flow workbook for branch budget import.

    Returns ``(fiscal_year, document_title, head_number, accounts, line_items)``.
    Account rows include headers and postable rows; line items contain the
    workbook's postable budget rows.
    """
    import openpyxl

    try:
        wb = openpyxl.load_workbook(stream, data_only=True)
    except Exception as exc:
        raise WorkbookImportError("The uploaded file is not a valid Excel workbook.") from exc

    ws = wb.active
    head_number = ws.cell(1, 5).value
    head_number = str(head_number).strip() if head_number is not None else None
    document_title = ws.cell(2, 5).value
    document_title = str(document_title).strip() if document_title else ""
    fiscal_year = None
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 10), values_only=False):
        for cell in row:
            value = cell.value
            if isinstance(value, str):
                match = re.search(r"(?<!\d)(20\d{2})-(20\d{2})(?!\d)", value)
                if match and int(match.group(2)) == int(match.group(1)) + 1:
                    fiscal_year = f"{match.group(1)}-{match.group(2)}"
                    break
        if fiscal_year:
            break
    fiscal_year = fiscal_year or _current_fiscal_year()

    accounts: list[dict] = []
    line_items: list[dict] = []
    seen_codes: set[str] = set()
    for row in range(1, ws.max_row + 1):
        obj = ws.cell(row, 1).value
        s1 = ws.cell(row, 2).value
        s2 = ws.cell(row, 3).value
        s3 = ws.cell(row, 4).value
        description = ws.cell(row, 5).value
        if not isinstance(obj, (int, float)):
            continue
        if not all(isinstance(v, (int, float)) for v in (s1, s2, s3)):
            continue
        if not isinstance(description, str) or not description.strip():
            continue

        obj_i, s1_i, s2_i, s3_i = int(obj), int(s1), int(s2), int(s3)
        code = ChartOfAccount.build_code(obj_i, s1_i, s2_i, s3_i)
        is_header = s2_i == 0 or s3_i == 0
        data = {
            "code": code,
            "obj": obj_i,
            "s1": s1_i,
            "s2": s2_i,
            "s3": s3_i,
            "description": description.strip(),
            "is_header": is_header,
        }
        if code not in seen_codes:
            accounts.append(data)
            seen_codes.add(code)

        if is_header:
            continue
        raw_annual = ws.cell(row, 6).value
        raw_monthly = [ws.cell(row, col).value for col in range(7, 19)]

        monthly = []
        for value in raw_monthly:
            if value is None or isinstance(value, str) and not value.strip():
                monthly.append(0.0)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                monthly.append(float(value))
            else:
                raise WorkbookImportError(
                    f"Invalid monthly amount in row {row} for account {code}."
                )
        if isinstance(raw_annual, (int, float)) and not isinstance(raw_annual, bool):
            annual = float(raw_annual)
        elif raw_annual is None or (
            isinstance(raw_annual, str) and not raw_annual.strip()
        ):
            annual = sum(monthly)
        else:
            raise WorkbookImportError(
                f"Invalid annual amount in row {row} for account {code}."
            )
        if annual < 0 or any(value < 0 for value in monthly):
            raise WorkbookImportError(
                f"Negative amounts are not allowed in row {row} for account {code}."
            )
        line_items.append({
            "code": code,
            "annual_amount": annual,
            "monthly_amounts": monthly,
            "activity": None,
        })

    if not accounts:
        raise WorkbookImportError("No chart-of-account rows were found in the workbook.")
    return (
        fiscal_year,
        document_title[:255],
        head_number[:30] if head_number else None,
        accounts,
        line_items,
    )


def upsert_accounts(accounts: list[dict]) -> int:
    existing = {account.code: account for account in ChartOfAccount.query.all()}
    inserted = 0
    for data in accounts:
        account = existing.get(data["code"])
        if account is None:
            account = ChartOfAccount(**data)
            db.session.add(account)
            existing[data["code"]] = account
            inserted += 1
        else:
            account.obj = data["obj"]
            account.s1 = data["s1"]
            account.s2 = data["s2"]
            account.s3 = data["s3"]
            account.description = data["description"]
            account.is_header = data["is_header"]
    db.session.flush()
    return inserted
