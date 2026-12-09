"""Parses the department's cash-flow workbook into ChartOfAccount rows.

The workbook encodes a 4-segment code per row: Obj, S1, S2, S3, plus a
description. Header/subtotal rows have S1 == S2 == S3 == 0 (or blank).
Codes are rendered as ``{Obj}{S1}.{S2}.{S3}`` (e.g. 2/1/1/5 -> ``21.1.5``).
"""
from __future__ import annotations

from pathlib import Path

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
