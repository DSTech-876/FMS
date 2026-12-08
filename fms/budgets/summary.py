"""Finance summary sheet: budget line items totalled by activity and by
object (chart-of-account line) across branches, for the Director, Finance &
Accounts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import BudgetSubmission, ChartOfAccount

CODE_QUERY_RE = re.compile(r"^\d+(\.\d+){0,3}$")
NO_ACTIVITY = "No activity specified"
MONTHS = 12
MONTH_NAMES = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]


class SummaryError(Exception):
    pass


@dataclass
class Totals:
    annual: float = 0.0
    monthly: list[float] = field(default_factory=lambda: [0.0] * 12)

    @property
    def to_date(self) -> float:
        return sum(self.monthly)

    @property
    def balance(self) -> float:
        return self.annual - self.to_date

    def add(self, annual: float, monthly: list[float]) -> None:
        self.annual += annual
        if len(monthly) > MONTHS:
            raise SummaryError(f"Expected at most {MONTHS} monthly amounts, got {len(monthly)}.")
        for m, amount in enumerate(monthly):
            self.monthly[m] += amount


@dataclass
class ObjectRow:
    account: ChartOfAccount
    object_class: str
    branches: set[str] = field(default_factory=set)
    totals: Totals = field(default_factory=Totals)


@dataclass
class ActivityGroup:
    name: str
    rows: list[ObjectRow]
    totals: Totals


@dataclass
class ObjectClassTotal:
    code: str
    name: str
    totals: Totals


@dataclass
class Summary:
    activities: list[ActivityGroup]
    object_classes: list[ObjectClassTotal]
    totals: Totals
    submission_count: int

    @property
    def row_count(self) -> int:
        return sum(len(group.rows) for group in self.activities)


def _object_class_names() -> dict[tuple[int, int], str]:
    """Category headers such as 2.1.0.0 'COMPENSATION OF EMPLOYEES', keyed by (obj, s1)."""
    return {
        (a.obj, a.s1): a.description
        for a in ChartOfAccount.query.filter_by(is_header=True, s2=0, s3=0)
    }


def _matches(needle: str, *haystacks: str) -> bool:
    return all(
        any(term in (h or "").casefold() for h in haystacks)
        for term in needle.casefold().split()
    )


def _object_matches(query: str, account: ChartOfAccount, object_class: str) -> bool:
    """A code like '2.1' matches by segment prefix (2.1.x.x but not 2.2.1.1);
    anything else searches the description and object class."""
    query = query.strip()
    if CODE_QUERY_RE.match(query):
        return account.code == query or account.code.startswith(query + ".")
    return _matches(query, account.description, object_class)


def build_summary(submissions: list[BudgetSubmission], activity_query: str = "",
                  object_query: str = "") -> Summary:
    """Total line items by (activity, account). `activity_query` and
    `object_query` keep only rows whose activity / object (code, description
    or object class) contain every search word, case-insensitively."""
    class_names = _object_class_names()
    rows: dict[tuple[str, int], ObjectRow] = {}
    used_submissions: set[int] = set()

    for submission in submissions:
        for item in submission.line_items:
            activity = item.activity or NO_ACTIVITY
            account = item.account
            object_class = class_names.get((account.obj, account.s1), "")
            if activity_query and not _matches(activity_query, activity):
                continue
            if object_query and not _object_matches(object_query, account, object_class):
                continue
            amounts = item.monthly_amounts or []
            if len(amounts) > MONTHS:
                raise SummaryError(
                    f"Budget {submission.id} ({submission.branch.name}) has {len(amounts)} "
                    f"monthly amounts for account {account.code}; expected at most "
                    f"{MONTHS} (Apr-Mar). Correct the line item before viewing the summary."
                )
            row = rows.setdefault(
                (activity, account.id), ObjectRow(account=account, object_class=object_class)
            )
            row.branches.add(submission.branch.name)
            row.totals.add(
                float(item.annual_amount or 0),
                [float(a or 0) for a in amounts],
            )
            used_submissions.add(submission.id)

    def account_sort_key(row: ObjectRow):
        a = row.account
        return (a.obj, a.s1, a.s2, a.s3)

    by_activity: dict[str, list[ObjectRow]] = {}
    for (activity, _), row in rows.items():
        by_activity.setdefault(activity, []).append(row)

    groups = []
    for activity in sorted(by_activity, key=lambda a: (a == NO_ACTIVITY, a.casefold())):
        group_rows = sorted(by_activity[activity], key=account_sort_key)
        totals = Totals()
        for row in group_rows:
            totals.add(row.totals.annual, row.totals.monthly)
        groups.append(ActivityGroup(name=activity, rows=group_rows, totals=totals))

    classes: dict[tuple[int, int], ObjectClassTotal] = {}
    grand = Totals()
    for row in rows.values():
        a = row.account
        entry = classes.setdefault(
            (a.obj, a.s1),
            ObjectClassTotal(code=f"{a.obj}.{a.s1}", name=row.object_class or "—", totals=Totals()),
        )
        entry.totals.add(row.totals.annual, row.totals.monthly)
        grand.add(row.totals.annual, row.totals.monthly)

    return Summary(
        activities=groups,
        object_classes=[classes[k] for k in sorted(classes)],
        totals=grand,
        submission_count=len(used_submissions),
    )


def build_summary_workbook(summary: Summary, *, title: str, filters: list[str]) -> BytesIO:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    subtotal_fill = PatternFill("solid", fgColor="E8EEF9")
    money = "#,##0.00"

    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = " · ".join(filters)

    headers = ["Activity", "Object code", "Object class", "Description", "Branches", "Budget",
               *MONTH_NAMES, "Total to Date", "Balance on Budget"]
    header_row = 4
    for col, label in enumerate(headers, start=1):
        cell = ws.cell(header_row, col, label)
        cell.font = bold
        cell.alignment = Alignment(wrap_text=True, vertical="center")

    def write_amounts(row: int, totals: Totals, font=None):
        values = [totals.annual, *totals.monthly, totals.to_date, totals.balance]
        for offset, value in enumerate(values):
            cell = ws.cell(row, 6 + offset, round(value, 2))
            cell.number_format = money
            if font:
                cell.font = font

    r = header_row + 1
    for group in summary.activities:
        for row in group.rows:
            # Activities are user input; store them as text so a leading "="
            # is never evaluated as a formula when the export is opened.
            ws.cell(r, 1, group.name).data_type = "s"
            ws.cell(r, 2, row.account.code)
            ws.cell(r, 3, row.object_class)
            ws.cell(r, 4, row.account.description)
            ws.cell(r, 5, ", ".join(sorted(row.branches)))
            write_amounts(r, row.totals)
            r += 1
        total_cell = ws.cell(r, 1, f"Total – {group.name}")
        total_cell.data_type = "s"
        total_cell.font = bold
        write_amounts(r, group.totals, bold)
        for col in range(1, len(headers) + 1):
            ws.cell(r, col).fill = subtotal_fill
        r += 1

    ws.cell(r, 1, "GRAND TOTAL").font = bold
    write_amounts(r, summary.totals, bold)
    r += 2

    ws.cell(r, 1, "Totals by object class").font = Font(bold=True, size=12)
    r += 1
    for group_row in summary.object_classes:
        ws.cell(r, 2, group_row.code)
        ws.cell(r, 3, group_row.name)
        write_amounts(r, group_row.totals)
        r += 1

    widths = {1: 30, 2: 12, 3: 30, 4: 40, 5: 28}
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = widths.get(col, 14)
    ws.freeze_panes = ws.cell(header_row + 1, 2)

    out = BytesIO()
    wb.save(out)
    out.seek(0)
    return out
