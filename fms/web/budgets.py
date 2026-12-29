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
from ..budgets.summary import MONTH_NAMES, SummaryError, build_summary, build_summary_workbook
from ..extensions import db
from ..models import (
    Branch,
    BudgetLineItem,
    BudgetSubmission,
    ChartOfAccount,
    DepartmentBudgetReference,
)
from ..models.budget import BudgetState, PeriodType
from ..rbac import Permission, user_has_permission
from .routes import BUDGET_STATE_LABELS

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
REFERENCE_ALLOCATION_STATES = (
    BudgetState.SUBMITTED.value,
    BudgetState.UNDER_REVIEW.value,
    BudgetState.APPROVED.value,
)


def _department_reference_context(fiscal_year: str, submission=None):
    reference = DepartmentBudgetReference.query.filter_by(
        fiscal_year=fiscal_year
    ).first()
    if reference is None:
        return None, {}

    limits = {
        line.account_id: {
            "ceiling": float(line.annual_amount),
            "committed": 0.0,
            "current": 0.0,
        }
        for line in reference.line_items
    }
    committed = BudgetSubmission.query.filter_by(
        period_type="yearly",
        fiscal_year=fiscal_year,
    ).filter(
        BudgetSubmission.state.in_(REFERENCE_ALLOCATION_STATES),
    )
    if submission is not None:
        committed = committed.filter(BudgetSubmission.id != submission.id)
    for existing in committed.all():
        for item in existing.line_items:
            row = limits.setdefault(
                item.account_id,
                {"ceiling": 0.0, "committed": 0.0, "current": 0.0},
            )
            row["committed"] += float(item.annual_amount)

    if submission is not None:
        for item in submission.line_items:
            row = limits.setdefault(
                item.account_id,
                {"ceiling": 0.0, "committed": 0.0, "current": 0.0},
            )
            row["current"] += float(item.annual_amount)

    for row in limits.values():
        row["remaining"] = row["ceiling"] - row["committed"] - row["current"]
    return reference, limits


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


def _format_amount(value) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}"


def _postable_accounts():
    return (
        ChartOfAccount.query.filter_by(is_header=False)
        .order_by(ChartOfAccount.obj, ChartOfAccount.s1, ChartOfAccount.s2, ChartOfAccount.s3)
        .all()
    )


def _known_activities() -> list[str]:
    """Activities already used on any budget, offered as suggestions so each
    activity is spelled the same way across branches on the summary sheet."""
    query = (
        db.session.query(BudgetLineItem.activity)
        .filter(BudgetLineItem.activity.isnot(None))
        .distinct()
    )
    return sorted({a for (a,) in query}, key=str.casefold)


def _empty_line_item_form() -> dict:
    return {"account_id": None, "activity": "", "annual_amount": "", "months": [""] * 12}


def _submitted_line_item_form() -> dict:
    account_id = request.form.get("account_id", "")
    return {
        "account_id": int(account_id) if account_id.isdigit() else None,
        "activity": request.form.get("activity", ""),
        "annual_amount": request.form.get("annual_amount", ""),
        "months": [request.form.get(f"month_{m}", "") for m in range(1, 13)],
        "spread_evenly": bool(request.form.get("spread_evenly")),
    }


def _parse_line_item_form():
    """Parse the add/edit line-item form; raises ValueError with a
    user-facing message. Blank months spread the annual amount evenly."""
    account_id = request.form.get("account_id", "")
    account = db.session.get(ChartOfAccount, int(account_id)) if account_id.isdigit() else None
    if account is None or account.is_header:
        raise ValueError("Select a valid chart-of-account line.")
    try:
        activity = services.normalize_activity(request.form.get("activity", ""))
    except BudgetError as err:
        raise ValueError(err.message)
    annual = _parse_amount(request.form.get("annual_amount", ""))
    monthly = [_parse_amount(request.form.get(f"month_{m}", "")) for m in range(1, 13)]
    if annual is None:
        raise ValueError("Enter the annual amount.")
    if request.form.get("spread_evenly") or all(m is None for m in monthly):
        monthly = _spread_evenly(annual)
    else:
        monthly = [m if m is not None else Decimal("0") for m in monthly]
    return account, activity, annual, [float(m) for m in monthly]


@bp.app_context_processor
def _inject_budget_helpers():
    return {
        "can_view_budgets": (
            user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS)
            or user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS)
        ),
        "can_view_budget_summary": user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET),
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

    review_queue_query = query.filter(BudgetSubmission.state.in_(REVIEW_STATES))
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


SUMMARY_SCOPES = {
    "submitted": (
        "Submitted, under review & approved",
        (BudgetState.SUBMITTED.value, BudgetState.UNDER_REVIEW.value, BudgetState.APPROVED.value),
    ),
    "approved": ("Approved only", (BudgetState.APPROVED.value,)),
    "awaiting_review": ("Awaiting review", REVIEW_STATES),
    "all": ("Any status (including drafts)", None),
}


def _summary_request():
    """Read the summary-sheet filters and load the matching budgets."""
    if not user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET):
        abort(403)
    fiscal_years = sorted(
        {fy for (fy,) in db.session.query(BudgetSubmission.fiscal_year).distinct()},
        reverse=True,
    )
    # Default to the latest year so monthly columns don't mix fiscal years.
    fiscal_year = request.args.get("fiscal_year", fiscal_years[0] if fiscal_years else "")
    scope = request.args.get("scope", "submitted")
    if scope not in SUMMARY_SCOPES:
        scope = "submitted"
    branch_id = request.args.get("branch_id", type=int)
    filters = {
        "fiscal_year": fiscal_year,
        "scope": scope,
        "branch_id": branch_id,
        "activity": request.args.get("activity", "").strip()[:200],
        "object": request.args.get("object", "").strip()[:200],
    }

    query = BudgetSubmission.query.options(
        selectinload(BudgetSubmission.line_items).joinedload(BudgetLineItem.account),
        joinedload(BudgetSubmission.branch),
    )
    if fiscal_year:
        query = query.filter_by(fiscal_year=fiscal_year)
    if branch_id:
        query = query.filter_by(branch_id=branch_id)
    states = SUMMARY_SCOPES[scope][1]
    if states:
        query = query.filter(BudgetSubmission.state.in_(states))
    try:
        summary = build_summary(
            query.order_by(BudgetSubmission.id).all(),
            activity_query=filters["activity"],
            object_query=filters["object"],
        )
    except SummaryError as err:
        current_app.logger.error("Budget summary failed: %s", err)
        flash(str(err), "error")
        abort(redirect(url_for("web.budgets_list")))
    return summary, filters, fiscal_years


@bp.get("/budgets/summary")
@login_required
def budgets_summary():
    summary, filters, fiscal_years = _summary_request()
    return render_template(
        "budgets/summary.html",
        summary=summary,
        filters=filters,
        fiscal_years=fiscal_years,
        branches=Branch.query.order_by(Branch.name).all(),
        scopes=SUMMARY_SCOPES,
        known_activities=_known_activities(),
        month_names=MONTH_NAMES,
    )


@bp.get("/budgets/summary.xlsx")
@login_required
def budgets_summary_export():
    summary, filters, _ = _summary_request()
    branch = db.session.get(Branch, filters["branch_id"]) if filters["branch_id"] else None
    scope_label = branch.name if branch else "All branches"
    fy_label = f"FY {filters['fiscal_year']}" if filters["fiscal_year"] else "All fiscal years"
    described = [scope_label, fy_label, SUMMARY_SCOPES[filters["scope"]][0]]
    if filters["activity"]:
        described.append(f"Activity contains '{filters['activity']}'")
    if filters["object"]:
        described.append(f"Object matches '{filters['object']}'")
    workbook = build_summary_workbook(
        summary,
        title="Department of Government Chemist - Budget Summary by Activity and Object",
        filters=described,
    )
    record_audit(current_user, "BUDGET_SUMMARY_EXPORTED", "BudgetSubmission", None,
                 after={k: v for k, v in filters.items() if v})
    db.session.commit()
    return send_file(
        workbook,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"Budget summary {filters['fiscal_year'] or 'all years'} {_slug(scope_label)}.xlsx",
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
    department_reference = None
    if form["period"].startswith("yearly:"):
        department_reference, _ = _department_reference_context(form["fiscal_year"])
    if request.method == "GET":
        return render_template(
            "budgets/new.html",
            form=form,
            department_reference=department_reference,
        )

    errors = []
    period_type, _, index_raw = form["period"].partition(":")
    period_index = int(index_raw) if index_raw.isdigit() else -1
    if period_index not in PERIOD_INDEX_RANGE.get(period_type, ()):
        errors.append("Select a valid budget period.")
    if not services.is_valid_fiscal_year(form["fiscal_year"]):
        errors.append("Fiscal year must look like 2027-2028.")
    if errors:
        for message in errors:
            flash(message, "error")
        return render_template(
            "budgets/new.html",
            form=form,
            department_reference=department_reference,
        ), 400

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
        return render_template(
            "budgets/new.html",
            form=form,
            department_reference=department_reference,
        ), err.status_code
    flash("Draft budget created. Add line items, then submit it for review.", "success")
    return redirect(url_for("web.budgets_detail", submission_id=submission.id))


@bp.get("/budgets/<int:submission_id>")
@login_required
def budgets_detail(submission_id):
    submission = _load_visible(submission_id)
    can_edit = _can_edit(submission)
    accounts = []
    validation_errors = []
    department_reference = None
    reference_limits = {}
    if submission.period_type == "yearly":
        department_reference, reference_limits = _department_reference_context(
            submission.fiscal_year, submission
        )
    if can_edit:
        accounts = _postable_accounts()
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
        known_activities=_known_activities() if can_edit else [],
        form=_empty_line_item_form(),
        department_reference=department_reference,
        reference_limits=reference_limits,
    )


@bp.post("/budgets/<int:submission_id>/line-items")
@login_required
def budgets_add_line_item(submission_id):
    submission = _load_visible(submission_id)
    back = redirect(url_for("web.budgets_detail", submission_id=submission.id))

    try:
        account, activity, annual, monthly = _parse_line_item_form()
    except ValueError as err:
        flash(str(err), "error")
        return back
    try:
        services.add_line_item(
            current_user, submission,
            account_id=account.id,
            annual_amount=annual,
            monthly_amounts=monthly,
            activity=activity,
        )
    except BudgetError as err:
        _flash_budget_error(err)
        return back
    flash(
        f"Added {account.code} {account.description}. Add more lines, or press "
        "Submit for review when you're done.", "success",
    )
    return back


@bp.route("/budgets/<int:submission_id>/line-items/<int:item_id>/edit", methods=["GET", "POST"])
@login_required
def budgets_edit_line_item(submission_id, item_id):
    submission = _load_visible(submission_id)
    item = db.session.get(BudgetLineItem, item_id)
    if item is None or item.submission_id != submission.id:
        abort(404)
    back = redirect(url_for("web.budgets_detail", submission_id=submission.id))
    if not _can_edit(submission):
        flash("This budget can only be changed while it is a draft or returned for revision.", "error")
        return back

    def render(form, status=200):
        if submission.period_type == "yearly":
            department_reference, reference_limits = _department_reference_context(
                submission.fiscal_year, submission
            )
        else:
            department_reference, reference_limits = None, {}
        return render_template(
            "budgets/edit_line_item.html",
            submission=submission,
            item=item,
            accounts=_postable_accounts(),
            known_activities=_known_activities(),
            form=form,
            department_reference=department_reference,
            reference_limits=reference_limits,
        ), status

    if request.method == "GET":
        monthly = list(item.monthly_amounts or [])
        return render({
            "account_id": item.account_id,
            "activity": item.activity or "",
            "annual_amount": _format_amount(item.annual_amount),
            "months": [_format_amount(monthly[m]) if m < len(monthly) else "" for m in range(12)],
        })

    try:
        account, activity, annual, monthly = _parse_line_item_form()
        services.update_line_item(
            current_user, submission, item,
            account_id=account.id,
            annual_amount=annual,
            monthly_amounts=monthly,
            activity=activity,
        )
    except (ValueError, BudgetError) as err:
        db.session.rollback()
        if isinstance(err, BudgetError):
            _flash_budget_error(err)
        else:
            flash(str(err), "error")
        return render(_submitted_line_item_form(), 400)
    flash(f"Updated {account.code} {account.description}.", "success")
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
