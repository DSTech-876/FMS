import pytest

from fms.models import (
    BudgetSubmission,
    ChartOfAccount,
    DepartmentBudgetReference,
    Notification,
)
from fms.web.budgets import _parse_amount

from .test_web_auth import CSRF, post, web_login


@pytest.fixture()
def web(client):
    with client.session_transaction() as sess:
        sess["_csrf_token"] = CSRF
    return client


def test_parse_amount_rejects_oversized_value_without_crashing(app):
    # Decimal("1e1000000") is finite but too large for quantize(), which
    # must be handled as a validation error (not an uncaught 500).
    with app.app_context():
        with pytest.raises(ValueError, match="not a valid amount"):
            _parse_amount("1e1000000")


def _create_draft(web, account, period="yearly:0"):
    resp = post(web, "/budgets/new", period=period, fiscal_year="2027-2028")
    assert resp.status_code == 302
    submission = BudgetSubmission.query.order_by(BudgetSubmission.id.desc()).first()
    assert resp.headers["Location"].endswith(f"/budgets/{submission.id}")
    return submission


def test_branch_head_prepares_and_submits_budget_then_finance_approves(web, users, account):
    web_login(web, "branch_head_hrma")
    assert b'href="/budgets"' in web.get("/dashboard").data
    submission = _create_draft(web, account, period="quarterly:2")
    assert (submission.period_type, submission.period_index) == ("quarterly", 2)

    # Blank months spread the annual amount evenly, with rounding on the last month.
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1,000.00")
    item = submission.line_items[0]
    assert item.monthly_amounts[:11] == [83.33] * 11 and item.monthly_amounts[11] == 83.37
    assert float(item.balance) == 0

    page = web.get(f"/budgets/{submission.id}")
    assert b"Ready to send" in page.data and b"Submit for review" in page.data
    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "submitted"
    assert Notification.query.filter_by(recipient_id=users["director_finance"].id).count() == 1
    post(web, "/logout")

    web_login(web, "director_finance")
    queue = web.get("/budgets")
    assert b"Review queue (1)" in queue.data and b"HRM&amp;A" in queue.data
    assert b"Approve" in web.get(f"/budgets/{submission.id}").data

    resp = post(web, f"/budgets/{submission.id}/decide", decision="return")
    assert resp.status_code == 302 and submission.state == "submitted"
    assert b"A comment is required" in web.get(f"/budgets/{submission.id}").data

    post(web, f"/budgets/{submission.id}/decide", decision="approve", comment="OK")
    assert submission.state == "approved"
    assert [d.to_state for d in submission.decisions] == ["submitted", "approved"]


def test_yearly_branch_allocations_cannot_exceed_department_reference(
    web, db, users, branches, account
):
    reference = DepartmentBudgetReference.query.filter_by(
        fiscal_year="2027-2028"
    ).one()
    reference.line_items[0].annual_amount = 100
    db.session.commit()

    web_login(web, "branch_head_hrma")
    first = _create_draft(web, account)
    post(web, f"/budgets/{first.id}/line-items", account_id=str(account.id),
         annual_amount="60")
    post(web, f"/budgets/{first.id}/submit")
    assert first.state == "submitted"
    post(web, "/logout")

    web_login(web, "branch_head_anad")
    second = _create_draft(web, account)
    post(web, f"/budgets/{second.id}/line-items", account_id=str(account.id),
         annual_amount="50")
    post(web, f"/budgets/{second.id}/submit")
    assert second.state == "draft"
    assert b"yearly branch allocations (110.00) exceed the department reference ceiling (100.00)" in web.get(
        f"/budgets/{second.id}"
    ).data


def test_yearly_submission_requires_department_reference(web, db, account):
    db.session.query(DepartmentBudgetReference).delete()
    db.session.commit()
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="100")
    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "draft"
    assert b"No department budget reference is loaded for FY 2027-2028" in web.get(
        f"/budgets/{submission.id}"
    ).data


def test_review_queue_respects_branch_and_fiscal_year_filters(web, users, account, branches):
    web_login(web, "branch_head_hrma")
    hrma_submission = _create_draft(web, account)
    post(web, f"/budgets/{hrma_submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200")
    post(web, f"/budgets/{hrma_submission.id}/submit")
    post(web, "/logout")

    web_login(web, "branch_head_anad")
    anad_submission = _create_draft(web, account)
    post(web, f"/budgets/{anad_submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200")
    post(web, f"/budgets/{anad_submission.id}/submit")
    post(web, "/logout")

    web_login(web, "director_finance")
    # Unfiltered: both branches' submitted budgets are in the queue.
    assert b"Review queue (2)" in web.get("/budgets").data
    # Filtering by branch must narrow the review queue too, not just the list.
    resp = web.get(f"/budgets?branch_id={branches['hrma'].id}")
    assert b"Review queue (1)" in resp.data


def test_mismatched_months_block_submit_and_line_can_be_removed(web, users, account):
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200", month_1="100")
    assert b"does not reconcile" in web.get(f"/budgets/{submission.id}").data
    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "draft"

    post(web, f"/budgets/{submission.id}/line-items/{submission.line_items[0].id}/delete")
    assert submission.line_items == []


def test_budget_pages_are_scoped_by_branch_and_role(web, users, account):
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    assert post(web, "/budgets/new", period="monthly:13", fiscal_year="2027-2028").status_code == 400
    post(web, "/logout")

    web_login(web, "branch_head_anad")
    assert web.get(f"/budgets/{submission.id}").status_code == 403
    assert b"No budget submissions match" in web.get("/budgets").data
    post(web, "/logout")

    web_login(web, "viewer")
    assert web.get(f"/budgets/{submission.id}").status_code == 200
    assert web.get("/budgets/new").status_code == 403
    post(web, f"/budgets/{submission.id}/decide", decision="approve")
    assert submission.state == "draft"


def _open_xlsx(resp):
    from io import BytesIO

    import openpyxl

    assert resp.status_code == 200
    assert resp.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return openpyxl.load_workbook(BytesIO(resp.data))


def test_budget_exports_in_cash_flow_layout(web, users, account):
    from fms.models import AuditLog

    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1,200.00")

    wb = _open_xlsx(web.get(f"/budgets/{submission.id}/export.xlsx"))
    ws = wb.active
    assert ws.title == "Sheet1" and wb.sheetnames == ["Sheet1"]
    # Same rows/formulas as Cash flow.xlsx; account 21.1.1 lives on row 6.
    assert (ws["E6"].value, ws["S6"].value, ws["T6"].value) == (
        "Salaries ( monthly paid staff)", "=SUM(G6:R6)", "=+F6-S6")
    assert ws["F6"].value == 1200 and [ws.cell(6, c).value for c in range(7, 19)] == [100] * 12
    assert ws["F4"].value == "Budget \n2027-2028"
    assert (ws["G4"].value.year, ws["G4"].value.month, ws["R4"].value.year, ws["R4"].value.month) == (2027, 4, 2028, 3)
    assert "HRM&A" in ws["E2"].value
    assert ws["F7"].value is None and wb._external_links == []
    # Section subtotals cover their whole section, even where the template's don't.
    assert (ws["F134"].value, ws["S5"].value) == ("=SUM(F135:F157)", "=SUM(S6:S106)")
    assert AuditLog.query.filter_by(action="BUDGET_EXPORTED", entity_id=submission.id).count() == 1

    # Other branches can't download it.
    post(web, "/logout")
    web_login(web, "branch_head_anad")
    assert web.get(f"/budgets/{submission.id}/export.xlsx").status_code == 403


def test_consolidated_export_sums_filtered_budgets_for_one_fiscal_year(web, users, account):
    web_login(web, "branch_head_hrma")
    first = _create_draft(web, account, period="quarterly:1")
    post(web, f"/budgets/{first.id}/line-items", account_id=str(account.id), annual_amount="1200")
    post(web, "/logout")
    web_login(web, "branch_head_anad")
    second = _create_draft(web, account)
    post(web, f"/budgets/{second.id}/line-items", account_id=str(account.id), annual_amount="2400")
    post(web, "/logout")

    web_login(web, "director_finance")
    ws = _open_xlsx(web.get("/budgets/export.xlsx?fiscal_year=2027-2028")).active
    assert ws["F6"].value == 3600 and ws["G6"].value == 300
    assert "All branches" in ws["E2"].value

    ws = _open_xlsx(web.get(f"/budgets/export.xlsx?branch_id={users['branch_head_anad'].branch_id}")).active
    assert ws["F6"].value == 2400

    resp = web.get("/budgets/export.xlsx?state=approved")
    assert resp.status_code == 302
    assert b"nothing to export" in web.get(resp.headers["Location"]).data


def test_assigned_branch_head_can_submit_regardless_of_role(web, users, branches, account):
    """Whoever an admin assigns as a branch's head can submit its budgets."""
    anad = branches["anad"]
    web_login(web, "admin")
    post(web, f"/admin/branches/{anad.id}/edit", name=anad.name, code=anad.code,
         head_user_id=str(users["viewer"].id))
    post(web, "/logout")

    web_login(web, "viewer")
    dashboard = web.get("/dashboard").data
    assert b"Start a new budget" in dashboard and b"Analytical &amp; Advisory" in dashboard
    submission = _create_draft(web, account)
    assert submission.branch_id == anad.id
    assert b"Waiting for you to submit (1)" in web.get("/dashboard").data
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200")
    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "submitted"
    assert Notification.query.filter_by(
        recipient_id=users["director_finance"].id, related_entity_id=submission.id
    ).count() == 1
    post(web, "/logout")

    # Once replaced as head, the viewer loses the branch-head rights.
    web_login(web, "admin")
    post(web, f"/admin/branches/{anad.id}/edit", name=anad.name, code=anad.code,
         head_user_id=str(users["branch_head_anad"].id))
    post(web, "/logout")
    web_login(web, "viewer")
    assert web.get("/budgets/new").status_code == 403


def test_returned_budget_shows_reviewer_comment_to_branch_head(web, users, account):
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200")
    post(web, f"/budgets/{submission.id}/submit")
    assert b"waiting for a decision" in web.get(f"/budgets/{submission.id}").data
    post(web, "/logout")

    web_login(web, "director_finance")
    post(web, f"/budgets/{submission.id}/decide", decision="return", comment="Split salaries by month")
    post(web, "/logout")

    web_login(web, "branch_head_hrma")
    assert b"Split salaries by month" in web.get("/dashboard").data
    page = web.get(f"/budgets/{submission.id}").data
    assert b"Returned for revision by director_finance" in page and b"Resubmit for review" in page


def test_theme_toggle_is_on_every_page(client, users):
    page = client.get("/login").data
    assert b"data-theme-toggle" in page and b"theme.js" in page


def test_review_queue_respects_non_review_state_filter(web, users, account):
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200")
    post(web, f"/budgets/{submission.id}/submit")
    post(web, "/logout")

    web_login(web, "director_finance")
    assert b"Review queue (1)" in web.get("/budgets?state=submitted").data
    assert b"Review queue (0)" in web.get("/budgets?state=approved").data
    assert b"Review queue (0)" in web.get("/budgets?state=draft").data


@pytest.fixture()
def more_accounts(db, account):
    from fms.models import DepartmentBudgetReferenceLine

    header = ChartOfAccount(code="21.0.0", obj=2, s1=1, s2=0, s3=0,
                            description="COMPENSATION OF EMPLOYEES", is_header=True)
    travel = ChartOfAccount(code="22.1.1", obj=2, s1=2, s2=1, s3=1,
                            description="Local travel", is_header=False)
    db.session.add_all([header, travel])
    db.session.commit()
    reference = DepartmentBudgetReference.query.filter_by(
        fiscal_year="2027-2028"
    ).one()
    reference.line_items.append(DepartmentBudgetReferenceLine(
        account_id=travel.id,
        annual_amount=1_000_000_000,
        monthly_amounts=[0] * 12,
    ))
    db.session.commit()
    return {"header": header, "travel": travel}


def test_line_item_can_be_edited_in_draft_and_when_returned(web, users, account, more_accounts):
    from fms.models import AuditLog

    travel = more_accounts["travel"]
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    post(web, f"/budgets/{submission.id}/line-items", account_id=str(account.id),
         annual_amount="1200", activity="  Forensic   analysis ")
    item = submission.line_items[0]
    assert item.activity == "Forensic analysis"
    edit_url = f"/budgets/{submission.id}/line-items/{item.id}/edit"
    assert edit_url.encode() in web.get(f"/budgets/{submission.id}").data
    page = web.get(edit_url).data
    assert b'value="1200.00"' in page and b'value="Forensic analysis"' in page

    # Invalid input re-renders the form with what the user typed.
    resp = post(web, edit_url, account_id=str(travel.id), annual_amount="abc", activity="Travel")
    assert resp.status_code == 400 and b"not a valid amount" in resp.data and b'value="Travel"' in resp.data
    assert item.account_id == account.id

    resp = post(web, edit_url, account_id=str(travel.id), annual_amount="2,400", activity="Field work")
    assert resp.status_code == 302
    assert (item.account_id, item.activity, float(item.annual_amount)) == (travel.id, "Field work", 2400)
    assert item.monthly_amounts == [200.0] * 12
    assert AuditLog.query.filter_by(action="BUDGET_LINE_ITEM_UPDATED").count() == 1
    # Header rows can't be selected.
    post(web, edit_url, account_id=str(more_accounts["header"].id), annual_amount="1")
    assert item.account_id == travel.id

    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "submitted"
    assert web.get(edit_url).status_code == 302
    post(web, edit_url, account_id=str(travel.id), annual_amount="1")
    assert float(item.annual_amount) == 2400
    post(web, "/logout")

    web_login(web, "director_finance")
    post(web, f"/budgets/{submission.id}/decide", decision="return", comment="Too high")
    post(web, "/logout")

    web_login(web, "branch_head_hrma")
    assert web.get(edit_url).status_code == 200
    post(web, edit_url, account_id=str(travel.id), annual_amount="1800", activity="Field work",
         month_1="200", spread_evenly="1")
    assert float(item.annual_amount) == 1800 and item.monthly_amounts == [150.0] * 12
    post(web, f"/budgets/{submission.id}/submit")
    assert submission.state == "submitted"
    post(web, "/logout")

    # Other branches can't edit it.
    web_login(web, "branch_head_anad")
    assert web.get(edit_url).status_code == 403


def test_account_picker_is_searchable(web, users, account):
    web_login(web, "branch_head_hrma")
    submission = _create_draft(web, account)
    page = web.get(f"/budgets/{submission.id}").data
    assert b'data-account-search="account_id"' in page and b"account-search.js" in page


def _submitted_budget(web, username, lines):
    web_login(web, username)
    submission = _create_draft(web, None)
    for account_id, amount, activity in lines:
        post(web, f"/budgets/{submission.id}/line-items", account_id=str(account_id),
             annual_amount=amount, activity=activity)
    post(web, f"/budgets/{submission.id}/submit")
    post(web, "/logout")
    return submission


def _summary_activities(page):
    import re

    return re.findall(r'scope="colgroup">([^<]+)</th>', page)


def test_finance_summary_totals_by_activity_and_object_and_is_searchable(web, users, account, more_accounts):
    travel = more_accounts["travel"]
    _submitted_budget(web, "branch_head_hrma", [
        (account.id, "1200", "Forensic analysis"), (travel.id, "600", "Forensic analysis"),
    ])
    _submitted_budget(web, "branch_head_anad", [
        (account.id, "2400", "Forensic analysis"), (travel.id, "120", "Training"),
    ])
    web_login(web, "branch_head_hrma")
    draft = _create_draft(web, account, period="monthly:1")
    post(web, f"/budgets/{draft.id}/line-items", account_id=str(account.id),
         annual_amount="99999", activity="Draft only")
    post(web, "/logout")

    assert web.get("/budgets/summary").status_code == 302  # login required
    web_login(web, "viewer")
    assert web.get("/budgets/summary").status_code == 403
    assert b"/budgets/summary" not in web.get("/budgets").data
    post(web, "/logout")

    web_login(web, "director_finance")
    assert b'href="/budgets/summary"' in web.get("/budgets").data
    page = web.get("/budgets/summary").data.decode()
    # Both branches' salaries under one activity, drafts excluded by default.
    assert _summary_activities(page) == ["Forensic analysis", "Training"]
    assert "3,600.00" in page and "Analytical &amp; Advisory, HRM&amp;A" in page
    assert "COMPENSATION OF EMPLOYEES" in page and "4,320.00" in page

    page = web.get("/budgets/summary?activity=train").data.decode()
    assert _summary_activities(page) == ["Training"] and "120.00" in page

    page = web.get("/budgets/summary?object=22").data.decode()
    assert "Local travel" in page and "Salaries (monthly paid staff)" not in page and "720.00" in page
    page = web.get("/budgets/summary?object=salaries&activity=forensic").data.decode()
    assert "3,600.00" in page and "Local travel" not in page
    assert "No budget line items match" in web.get("/budgets/summary?activity=nothing").data.decode()
    assert "Draft only" in _summary_activities(web.get("/budgets/summary?scope=all").data.decode())

    ws = _open_xlsx(web.get("/budgets/summary.xlsx?activity=forensic")).active
    rows = [r for r in ws.iter_rows(min_row=5, values_only=True) if r[0]]
    assert rows[0][:2] == ("Forensic analysis", "21.1.1") and rows[0][5] == 3600
    assert rows[2][0] == "Total – Forensic analysis" and rows[2][5] == 4200
    assert "Activity contains 'forensic'" in ws["A2"].value


def test_object_code_search_matches_by_segment(app, account, more_accounts):
    from fms.budgets.summary import _object_matches

    assert _object_matches("21", account, "")
    assert _object_matches("21.1", account, "")
    assert not _object_matches("21", more_accounts["travel"], "")
    assert not _object_matches("2", account, "")
    assert _object_matches("employees", account, "COMPENSATION OF EMPLOYEES")


def test_summary_export_writes_formula_like_activity_as_text(web, users, account):
    import zipfile
    from io import BytesIO

    _submitted_budget(web, "branch_head_hrma", [(account.id, "1200", "=1+1")])
    web_login(web, "director_finance")
    resp = web.get("/budgets/summary.xlsx")
    ws = _open_xlsx(resp).active
    assert (ws["A5"].value, ws["A5"].data_type) == ("=1+1", "s")
    assert ws["A6"].value == "Total – =1+1" and ws["A6"].data_type == "s"
    sheet_xml = zipfile.ZipFile(BytesIO(resp.data)).read("xl/worksheets/sheet1.xml")
    assert b"<f>" not in sheet_xml


def test_summary_rejects_more_than_twelve_monthly_amounts(web, users, account, db):
    submission = _submitted_budget(web, "branch_head_hrma", [(account.id, "600", "Lab")])
    item = submission.line_items[0]
    item.annual_amount = 650
    item.monthly_amounts = [50] * 13
    db.session.commit()

    web_login(web, "director_finance")
    for url in ("/budgets/summary", "/budgets/summary.xlsx"):
        resp = web.get(url)
        assert resp.status_code == 302 and resp.headers["Location"].endswith("/budgets")
        page = web.get(resp.headers["Location"]).data.decode()
        assert "has 13 monthly amounts for account 21.1.1" in page
