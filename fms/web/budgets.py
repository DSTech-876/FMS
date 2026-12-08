"""Budget pages: branch users prepare and submit budgets; the Director,
Finance & Accounts reviews and decides on them.

Every state change goes through `fms.budgets.services` so validation, RBAC,
audit logging and notifications match the JSON API exactly.
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, selectinload

from . import bp
from ..audit import record_audit
from ..budgets import services
from ..budgets.export import ExportError, build_cash_flow_workbook
from ..budgets.services import BudgetError
from ..extensions import db
from ..models import Branch, BudgetLineItem, BudgetSubmission, ChartOfAccount
from ..models.budget import BudgetState, PeriodType
from ..rbac import Permission, user_has_permission
from .routes import BUDGET_STATE_LABELS

FISCAL_YEAR_RE = re.compile(r"^(\d{4})-(\d{4})$")
REVIEW_STATES = (BudgetState.SUBMITTED.value, BudgetState.UNDER_REVIEW.value)
EDITABLE_STATES = (BudgetState.DRAFT.value, BudgetState.RETURNED_FOR_REVISION.value)
STATE_BADGES = {
    BudgetState.DRAFT.value: "muted",
    BudgetState.SUBMITTED.value: "info",
    BudgetState.UNDER_REVIEW.value: "info",
    BudgetState.APPROVED.value: "ok",
    BudgetState.DENIED.value: "danger",
    BudgetState.RETURNED_FOR_REVISION.value: "warn",
}
PERIOD_TYPE_LABELS = {
    PeriodType.MONTHLY.value: "Monthly",
    PeriodType.QUARTERLY.value: "Quarterly",
    PeriodType.YEARLY.value: "Yearly",
}
PERIOD_INDEX_RANGE = {
    PeriodType.MONTHLY.value: range(1, 13),
    PeriodType.QUARTERLY.value: range(1, 5),
    PeriodType.YEARLY.value: range(0, 1),
}


def period_label(submission: BudgetSubmission) -> str:
    kind, index = submission.period_type, submission.period_index
    if kind == PeriodType.MONTHLY.value and index:
        return f"Monthly · Month {index}"
    if kind == PeriodType.QUARTERLY.value and index:
        return f"Quarterly · Q{index}"
    return f"{PERIOD_TYPE_LABELS.get(kind, kind)} · Full year"


def current_fiscal_year(today: date | None = None) -> str:
    """Government fiscal years run April to March."""
    today = today or date.today()
    start = today.year if today.month >= 4 else today.year - 1
    return f"{start}-{start + 1}"


def _can_view(submission: BudgetSubmission) -> bool:
    if user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS):
        return True
    return (
        user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS)
        and current_user.branch_id == submission.branch_id
    )


def _can_edit(submission: BudgetSubmission) -> bool:
    return (
        user_has_permission(current_user, Permission.CREATE_EDIT_OWN_BUDGET)
        and current_user.branch_id == submission.branch_id
        and submission.state in EDITABLE_STATES
    )


def _load_visible(submission_id: int) -> BudgetSubmission:
    submission = db.session.get(BudgetSubmission, submission_id) or abort(404)
    if not _can_view(submission):
        abort(403)
    return submission


def _flash_budget_error(err: BudgetError) -> None:
    flash(err.message, "error")
    for message in err.errors:
        flash(message, "error")


def _parse_amount(raw: str) -> Decimal | None:
    raw = (raw or "").replace(",", "").strip()
    if not raw:
        return None
    try:
        value = Decimal(raw)
        if not value.is_finite():
            raise ValueError(f"'{raw}' is not a valid amount.")
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError(f"'{raw}' is not a valid amount.")


def _spread_evenly(annual: Decimal) -> list[Decimal]:
    share = (annual / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    months = [share] * 11
    months.append(annual - share * 11)
    return months


@bp.app_context_processor
def _inject_budget_helpers():
    return {
        "can_view_budgets": (
            user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS)
            or user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS)
        ),
        "period_label": period_label,
        "state_badge": lambda state: STATE_BADGES.get(state, "muted"),
    }


def _filtered_submissions():
    """Budgets visible to the current user, narrowed by the list filters.
    Also returns a review-queue query built from the same branch/fiscal-year
    filters so the Director's queue and its count match what they selected."""
    view_all = user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS)
    if not view_all and not user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS):
        abort(403)

    base = BudgetSubmission.query
    if view_all:
        branch_id = request.args.get("branch_id", type=int)
        if branch_id:
            base = base.filter_by(branch_id=branch_id)
    else:
        base = base.filter_by(branch_id=current_user.branch_id)

    fiscal_year = request.args.get("fiscal_year", "")
    if fiscal_year:
        base = base.filter_by(fiscal_year=fiscal_year)

    state = request.args.get("state", "")
    query = base
    if state == "awaiting_review":
        query = query.filter(BudgetSubmission.state.in_(REVIEW_STATES))
    elif state in BUDGET_STATE_LABELS:
        query = query.filter_by(state=state)

    review_states = (state,) if state in REVIEW_STATES else REVIEW_STATES
    review_queue_query = base.filter(BudgetSubmission.state.in_(review_states))
    return query, view_all, review_queue_query


@bp.get("/budgets")
@login_required
def budgets_list():
    query, view_all, review_queue_query = _filtered_submissions()
    branches = Branch.query.order_by(Branch.name).all() if view_all else []
    visible = BudgetSubmission.query
    if not view_all:
        visible = visible.filter_by(branch_id=current_user.branch_id)
    fiscal_years = sorted(
        {fy for (fy,) in visible.with_entities(BudgetSubmission.fiscal_year).distinct()},
        reverse=True,
    )

    submissions = query.order_by(BudgetSubmission.updated_at.desc()).all()
    can_review = user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET)
    review_queue = []
    if can_review:
        review_queue = (
            review_queue_query.order_by(BudgetSubmission.updated_at).all()
        )
    return render_template(
        "budgets/list.html",
        submissions=submissions,
        review_queue=review_queue,
        branches=branches,
        fiscal_years=fiscal_years,
        state_labels=BUDGET_STATE_LABELS,
        selected_state=request.args.get("state", ""),
        selected_branch=request.args.get("branch_id", type=int),
        selected_fiscal_year=request.args.get("fiscal_year", ""),
        can_review=can_review,
        can_create=(
            user_has_permission(current_user, Permission.CREATE_EDIT_OWN_BUDGET)
            and current_user.branch_id is not None
        ),
    )


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-") or "budget"


def _send_cash_flow(submissions, *, fiscal_year, title, filename, audit_entity_id, audit_details):
    try:
        workbook = build_cash_flow_workbook(
            current_app.config["CASHFLOW_TEMPLATE"], submissions,
            fiscal_year=fiscal_year, title=title,
        )
    except ExportError as err:
        current_app.logger.error("Budget export failed: %s", err)
        abort(500)
    record_audit(current_user, "BUDGET_EXPORTED", "BudgetSubmission", audit_entity_id,
                 after=audit_details)
    db.session.commit()
    return send_file(
        workbook,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename,
    )


@bp.get("/budgets/export.xlsx")
@login_required
def budgets_export():
    """Consolidated cash flow of every budget matching the list filters."""
    query, _, _ = _filtered_submissions()
    submissions = (
        query.options(
            selectinload(BudgetSubmission.line_items).joinedload(BudgetLineItem.account),
            joinedload(BudgetSubmission.branch),
        )
        .order_by(BudgetSubmission.id)
        .all()
    )
    back = redirect(url_for("web.budgets_list", **request.args))
    if not submissions:
        flash("No budget submissions match the filters, so there is nothing to export.", "warning")
        return back
    fiscal_years = {s.fiscal_year for s in submissions}
    if len(fiscal_years) > 1:
        flash("Select a single fiscal year before exporting a consolidated cash flow.", "warning")
        return back
    fiscal_year = fiscal_years.pop()
    branch_names = sorted({s.branch.name for s in submissions})
    scope = branch_names[0] if len(branch_names) == 1 else "All branches"
    return _send_cash_flow(
        submissions,
        fiscal_year=fiscal_year,
        title=f"Department of Government Chemist - Annual Cash Flow ({scope}, FY {fiscal_year})",
        filename=f"Cash flow {fiscal_year} {_slug(scope)}.xlsx",
        audit_entity_id=None,
        audit_details={"submission_ids": [s.id for s in submissions], "fiscal_year": fiscal_year},
    )


@bp.get("/budgets/<int:submission_id>/export.xlsx")
@login_required
def budgets_export_one(submission_id):
    submission = _load_visible(submission_id)
    return _send_cash_flow(
        [submission],
        fiscal_year=submission.fiscal_year,
        title=(
            f"Department of Government Chemist - Annual Cash Flow "
            f"({submission.branch.name}, {period_label(submission)}, FY {submission.fiscal_year})"
        ),
        filename=f"Cash flow {submission.fiscal_year} {_slug(submission.branch.name)} {submission.id}.xlsx",
        audit_entity_id=submission.id,
        audit_details={"fiscal_year": submission.fiscal_year},
    )


@bp.route("/budgets/new", methods=["GET", "POST"])
@login_required
def budgets_new():
    if not user_has_permission(current_user, Permission.CREATE_EDIT_OWN_BUDGET):
        abort(403)
    if current_user.branch_id is None:
        flash(
            "You are not assigned to a branch yet. Contact an administrator "
            "before preparing a budget.", "error",
        )
        return redirect(url_for("web.budgets_list"))

    form = {
        "period": request.form.get("period", "yearly:0"),
        "fiscal_year": request.form.get("fiscal_year", current_fiscal_year()).strip(),
    }
    if request.method == "GET":
        return render_template("budgets/new.html", form=form)

    errors = []
    period_type, _, index_raw = form["period"].partition(":")
    period_index = int(index_raw) if index_raw.isdigit() else -1
    if period_index not in PERIOD_INDEX_RANGE.get(period_type, ()):
        errors.append("Select a valid budget period.")
    match = FISCAL_YEAR_RE.match(form["fiscal_year"])
    if not match or int(match.group(2)) != int(match.group(1)) + 1:
        errors.append("Fiscal year must look like 2027-2028.")
    if errors:
        for message in errors:
            flash(message, "error")
        return render_template("budgets/new.html", form=form), 400

    try:
        submission = services.create_submission(
            current_user,
            branch_id=current_user.branch_id,
            period_type=period_type,
            fiscal_year=form["fiscal_year"],
            period_index=period_index,
        )
    except BudgetError as err:
        _flash_budget_error(err)
        return render_template("budgets/new.html", form=form), err.status_code
    flash("Draft budget created. Add line items, then submit it for review.", "success")
    return redirect(url_for("web.budgets_detail", submission_id=submission.id))


@bp.get("/budgets/<int:submission_id>")
@login_required
def budgets_detail(submission_id):
    submission = _load_visible(submission_id)
    can_edit = _can_edit(submission)
    accounts = []
    validation_errors = []
    if can_edit:
        accounts = (
            ChartOfAccount.query.filter_by(is_header=False)
            .order_by(ChartOfAccount.obj, ChartOfAccount.s1, ChartOfAccount.s2, ChartOfAccount.s3)
            .all()
        )
        if submission.line_items:
            validation_errors = services.validate_submission(submission)
            # validate_submission recomputes derived totals; don't persist from a GET.
            db.session.rollback()
    monthly = [li.monthly_amounts or [] for li in submission.line_items]
    totals = {
        "annual": sum(float(li.annual_amount) for li in submission.line_items),
        "monthly": [
            sum(float(amounts[m]) for amounts in monthly if m < len(amounts))
            for m in range(12)
        ],
        "to_date": sum(float(li.total_to_date) for li in submission.line_items),
        "balance": sum(float(li.balance) for li in submission.line_items),
    }
    return render_template(
        "budgets/detail.html",
        submission=submission,
        accounts=accounts,
        can_edit=can_edit,
        can_review=(
            user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET)
            and submission.state in REVIEW_STATES
        ),
        validation_errors=validation_errors,
        totals=totals,
        state_labels=BUDGET_STATE_LABELS,
    )


@bp.post("/budgets/<int:submission_id>/line-items")
@login_required
def budgets_add_line_item(submission_id):
    submission = _load_visible(submission_id)
    back = redirect(url_for("web.budgets_detail", submission_id=submission.id))

    account_id = request.form.get("account_id", "")
    account = db.session.get(ChartOfAccount, int(account_id)) if account_id.isdigit() else None
    if account is None or account.is_header:
        flash("Select a valid chart-of-account line.", "error")
        return back
    try:
        annual = _parse_amount(request.form.get("annual_amount", ""))
        monthly = [_parse_amount(request.form.get(f"month_{m}", "")) for m in range(1, 13)]
    except ValueError as err:
        flash(str(err), "error")
        return back
    if annual is None:
        flash("Enter the annual amount.", "error")
        return back
    if all(m is None for m in monthly):
        monthly = _spread_evenly(annual)
    else:
        monthly = [m if m is not None else Decimal("0") for m in monthly]

    try:
        services.add_line_item(
            current_user, submission,
            account_id=account.id,
            annual_amount=annual,
            monthly_amounts=[float(m) for m in monthly],
        )
    except BudgetError as err:
        _flash_budget_error(err)
        return back
    flash(
        f"Added {account.code} {account.description}. Add more lines, or press "
        "Submit for review when you're done.", "success",
    )
    return back


@bp.post("/budgets/<int:submission_id>/line-items/<int:item_id>/delete")
@login_required
def budgets_remove_line_item(submission_id, item_id):
    submission = _load_visible(submission_id)
    item = db.session.get(BudgetLineItem, item_id) or abort(404)
    try:
        services.remove_line_item(current_user, submission, item)
    except BudgetError as err:
        _flash_budget_error(err)
    else:
        flash("Line item removed.", "success")
    return redirect(url_for("web.budgets_detail", submission_id=submission.id))


@bp.post("/budgets/<int:submission_id>/submit")
@login_required
def budgets_submit(submission_id):
    submission = _load_visible(submission_id)
    try:
        services.submit(current_user, submission)
    except BudgetError as err:
        db.session.rollback()
        _flash_budget_error(err)
    else:
        flash(
            "Budget submitted to the Director, Finance & Accounts for review.", "success"
        )
    return redirect(url_for("web.budgets_detail", submission_id=submission.id))


@bp.post("/budgets/<int:submission_id>/start-review")
@login_required
def budgets_start_review(submission_id):
    submission = _load_visible(submission_id)
    try:
        services.start_review(current_user, submission)
    except BudgetError as err:
        _flash_budget_error(err)
    else:
        flash("Marked as under review.", "success")
    return redirect(url_for("web.budgets_detail", submission_id=submission.id))


@bp.post("/budgets/<int:submission_id>/decide")
@login_required
def budgets_decide(submission_id):
    submission = _load_visible(submission_id)
    decision = request.form.get("decision", "")
    comment = request.form.get("comment", "").strip() or None
    try:
        services.decide(current_user, submission, decision=decision, comment=comment)
    except BudgetError as err:
        _flash_budget_error(err)
        return redirect(url_for("web.budgets_detail", submission_id=submission.id))
    labels = {"approve": "approved", "deny": "denied", "return": "returned for revision"}
    flash(f"Budget #{submission.id} {labels[decision]}; the submitter has been notified.", "success")
    return redirect(url_for("web.budgets_list"))
