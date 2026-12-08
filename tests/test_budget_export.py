"""Unit tests for fms.budgets.export, independent of the web/API layers."""
from pathlib import Path

import openpyxl
import pytest

from fms.budgets.export import ExportError, build_cash_flow_workbook
from fms.models import Branch, BudgetLineItem, BudgetSubmission, ChartOfAccount

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "Cash flow.xlsx"


def _make_submission(db, branches, users, account, monthly_amounts, annual_amount=1200):
    branch = branches["hrma"]
    submission = BudgetSubmission(
        branch_id=branch.id, period_type="monthly", fiscal_year="2027-2028",
        period_index=0, state="approved", submitted_by_id=users["branch_head_hrma"].id,
    )
    db.session.add(submission)
    db.session.flush()
    item = BudgetLineItem(
        submission_id=submission.id, account_id=account.id,
        annual_amount=annual_amount, monthly_amounts=monthly_amounts,
    )
    db.session.add(item)
    db.session.commit()
    return submission


def test_build_cash_flow_workbook_repairs_total_head_row(db, branches, users, account):
    submission = _make_submission(db, branches, users, account, [100] * 12)
    buffer = build_cash_flow_workbook(
        TEMPLATE_PATH, [submission], fiscal_year="2027-2028", title="Test",
    )
    wb = openpyxl.load_workbook(buffer)
    ws = wb.active
    assert ws["F6"].value == 1200
    # The TOTAL HEAD row's own F/S/T values must stay formulas that sum the
    # (repaired) section headers, not a stale literal value.
    for col in ("F", "S", "T"):
        assert str(ws[f"{col}405"].value).startswith("=")


def test_build_cash_flow_workbook_rejects_non_twelve_month_arrays(db, branches, users, account):
    # A malformed/legacy line item with more than 12 monthly entries must
    # fail the export rather than silently truncating the extra months.
    submission = _make_submission(db, branches, users, account, [50] * 13, annual_amount=650)
    with pytest.raises(ExportError):
        build_cash_flow_workbook(
            TEMPLATE_PATH, [submission], fiscal_year="2027-2028", title="Test",
        )


def test_build_cash_flow_workbook_rejects_malformed_fiscal_year(db, branches, users, account):
    submission = _make_submission(db, branches, users, account, [100] * 12)
    with pytest.raises(ExportError):
        build_cash_flow_workbook(
            TEMPLATE_PATH, [submission], fiscal_year="FY2027-2028", title="Test",
        )


@pytest.mark.parametrize("fiscal_year", ["0000-0001", "2027-2025", 2027])
def test_build_cash_flow_workbook_rejects_unusable_fiscal_year(db, branches, users, account, fiscal_year):
    submission = _make_submission(db, branches, users, account, [100] * 12)
    with pytest.raises(ExportError):
        build_cash_flow_workbook(
            TEMPLATE_PATH, [submission], fiscal_year=fiscal_year, title="Test",
        )
