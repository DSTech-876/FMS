import os

import pytest

from fms.chart_of_accounts import load_accounts_from_workbook

WORKBOOK_PATH = os.path.join(os.path.dirname(__file__), "..", "Cash flow.xlsx")


@pytest.mark.skipif(not os.path.exists(WORKBOOK_PATH), reason="workbook not present")
def test_loader_parses_header_and_leaf_rows():
    accounts = load_accounts_from_workbook(WORKBOOK_PATH)
    assert len(accounts) > 0

    codes = {a["code"]: a for a in accounts}
    assert "2.1.0.0" in codes
    assert codes["2.1.0.0"]["is_header"] is True
    assert codes["2.1.0.0"]["description"] == "COMPENSATION OF EMPLOYEES"

    assert "2.1.1.1" in codes
    assert codes["2.1.1.1"]["is_header"] is False
    assert codes["2.1.1.1"]["description"].startswith("Salaries")


@pytest.mark.skipif(not os.path.exists(WORKBOOK_PATH), reason="workbook not present")
def test_loader_codes_are_unique():
    accounts = load_accounts_from_workbook(WORKBOOK_PATH)
    codes = [a["code"] for a in accounts]
    assert len(codes) == len(set(codes))
