"""Budget lifecycle service.

All financial state changes go through this module so that validation,
audit logging, and notifications stay consistent and transactional.
"""
from __future__ import annotations

import math
import re
from datetime import MAXYEAR, MINYEAR
from decimal import Decimal

from flask import current_app

from ..extensions import db
from ..models import (
    BudgetLineItem,
    BudgetState,
    BudgetSubmission,
    DepartmentBudgetReference,
    DecisionHistory,
)
from ..models.budget import ACTIVE_STATES
from ..rbac import Permission, Role, is_assigned_branch_head, user_has_permission
from ..audit import record_audit
from ..notifications import notify


class BudgetError(Exception):
    """Raised for business-rule violations (duplicate submission, invalid
    state transition, failed validation, etc.)."""

    def __init__(self, message: str, *, status_code: int = 400, errors=None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.errors = errors or []


FISCAL_YEAR_RE = re.compile(r"^(\d{4})-(\d{4})$")


def is_valid_fiscal_year(fiscal_year) -> bool:
    """True for consecutive 'YYYY-YYYY' years that the cash-flow exporter can render
    (both years must be valid datetime years)."""
    match = FISCAL_YEAR_RE.match(fiscal_year) if isinstance(fiscal_year, str) else None
    if not match:
        return False
    start_year = int(match.group(1))
    return int(match.group(2)) == start_year + 1 and MINYEAR <= start_year < MAXYEAR


def _is_branch_authority(user, branch_id: int) -> bool:
    """True if `user` may create/edit/submit budgets for `branch_id`."""
    if user.role in (Role.BRANCH_HEAD.value, Role.DIRECTOR_HRMA.value) and user.branch_id == branch_id:
        return True
    return is_assigned_branch_head(user, branch_id)


def create_submission(user, branch_id: int, period_type: str, fiscal_year: str, period_index: int) -> BudgetSubmission:
    if not user_has_permission(user, Permission.CREATE_EDIT_OWN_BUDGET):
        raise BudgetError("Not permitted to create budgets.", status_code=403)
    if not _is_branch_authority(user, branch_id):
        raise BudgetError("Cannot create a budget for another branch.", status_code=403)
    if not is_valid_fiscal_year(fiscal_year):
        raise BudgetError("Fiscal year must look like '2024-2025'.", status_code=400)

    duplicate = (
        BudgetSubmission.query.filter_by(
            branch_id=branch_id,
            period_type=period_type,
            fiscal_year=fiscal_year,
            period_index=period_index,
        )
        .filter(BudgetSubmission.state.in_([s.value for s in ACTIVE_STATES]))
        .first()
    )
    if duplicate is not None:
        raise BudgetError(
            "An active submission already exists for this branch and period.",
            status_code=409,
        )

    submission = BudgetSubmission(
        branch_id=branch_id,
        period_type=period_type,
        fiscal_year=fiscal_year,
        period_index=period_index,
        state=BudgetState.DRAFT.value,
        submitted_by_id=user.id,
    )
    db.session.add(submission)
    db.session.flush()
    record_audit(
        user,
        "BUDGET_CREATED",
        "BudgetSubmission",
        submission.id,
        after={"branch_id": branch_id, "period_type": period_type, "fiscal_year": fiscal_year},
    )
    db.session.commit()
    return submission


ACTIVITY_MAX_LENGTH = 120


def normalize_activity(activity) -> str | None:
    """Collapse whitespace so 'Forensic  analysis ' and 'Forensic analysis'
    group together on the summary sheet; blank means no activity."""
    if activity is None:
        return None
    if not isinstance(activity, str):
        raise BudgetError("Activity must be text.", status_code=400)
    activity = " ".join(activity.split())
    if len(activity) > ACTIVITY_MAX_LENGTH:
        raise BudgetError(
            f"Activity must be at most {ACTIVITY_MAX_LENGTH} characters.", status_code=400
        )
    return activity or None


def _check_line_items_editable(user, submission: BudgetSubmission) -> None:
    if not user_has_permission(user, Permission.CREATE_EDIT_OWN_BUDGET):
        raise BudgetError("Not permitted to edit budgets.", status_code=403)
    if not _is_branch_authority(user, submission.branch_id):
        raise BudgetError("Cannot edit a budget for another branch.", status_code=403)
    if submission.state not in (BudgetState.DRAFT.value, BudgetState.RETURNED_FOR_REVISION.value):
        raise BudgetError("Submission is not editable in its current state.", status_code=409)


def _postable_account(account_id):
    from ..models import ChartOfAccount

    account = db.session.get(ChartOfAccount, account_id) if isinstance(account_id, int) else None
    if account is None or account.is_header:
        raise BudgetError("Select a valid chart-of-account line.", status_code=400)
    return account


def _is_amount(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # e.g. a huge JSON integer that can't convert to float
        return False


def _check_amounts(annual_amount, monthly_amounts) -> None:
    if not _is_amount(annual_amount):
        raise BudgetError("Annual amount must be a number.", status_code=400)
    if not isinstance(monthly_amounts, (list, tuple)) or len(monthly_amounts) > 12:
        raise BudgetError("Monthly amounts must be a list of up to 12 numbers.", status_code=400)
    if not all(_is_amount(a) for a in monthly_amounts):
        raise BudgetError("Monthly amounts must be numbers.", status_code=400)


def _line_item_snapshot(item: BudgetLineItem) -> dict:
    return {
        "line_item_id": item.id,
        "account_id": item.account_id,
        "activity": item.activity,
        "annual_amount": float(item.annual_amount),
        "monthly_amounts": [float(a) for a in (item.monthly_amounts or [])],
    }


def add_line_item(user, submission: BudgetSubmission, account_id: int, annual_amount, monthly_amounts,
                  activity: str | None = None) -> BudgetLineItem:
    _check_line_items_editable(user, submission)

    item = BudgetLineItem(
        submission_id=submission.id,
        account_id=account_id,
        activity=normalize_activity(activity),
        annual_amount=annual_amount,
        monthly_amounts=list(monthly_amounts or []),
    )
    item.recompute()
    db.session.add(item)
    db.session.commit()
    return item


def update_line_item(user, submission: BudgetSubmission, item: BudgetLineItem, account_id: int,
                     annual_amount, monthly_amounts, activity: str | None = None) -> BudgetLineItem:
    """Edit a line item while its submission is a draft or returned for revision."""
    _check_line_items_editable(user, submission)
    if item.submission_id != submission.id:
        raise BudgetError("Line item not found.", status_code=404)
    account = _postable_account(account_id)
    activity = normalize_activity(activity)
    _check_amounts(annual_amount, monthly_amounts)

    before = _line_item_snapshot(item)
    item.account = account
    item.activity = activity
    item.annual_amount = annual_amount
    item.monthly_amounts = list(monthly_amounts or [])
    item.recompute()
    db.session.flush()
    after = _line_item_snapshot(item)
    if after != before:
        record_audit(
            user, "BUDGET_LINE_ITEM_UPDATED", "BudgetSubmission", submission.id,
            before=before, after=after,
        )
    db.session.commit()
    return item


def remove_line_item(user, submission: BudgetSubmission, item: BudgetLineItem) -> None:
    _check_line_items_editable(user, submission)
    if item.submission_id != submission.id:
        raise BudgetError("Line item not found.", status_code=404)

    record_audit(
        user, "BUDGET_LINE_ITEM_REMOVED", "BudgetSubmission", submission.id,
        before={
            "line_item_id": item.id, "account_id": item.account_id,
            "annual_amount": float(item.annual_amount),
        },
    )
    submission.line_items.remove(item)
    db.session.commit()


def validate_submission(
    submission: BudgetSubmission, *, lock_reference: bool = False
) -> list[str]:
    """Return a list of human-readable validation errors; empty means valid."""
    errors: list[str] = []
    tolerance = current_app.config.get("BUDGET_RECONCILIATION_TOLERANCE", 0.01)

    if not submission.line_items:
        errors.append("Submission has no line items.")

    if submission.period_type == "yearly":
        reference_query = DepartmentBudgetReference.query.filter_by(
            fiscal_year=submission.fiscal_year
        )
        if lock_reference:
            reference_query = reference_query.with_for_update()
        reference = reference_query.first()
        if reference is None:
            errors.append(
                f"No department budget reference is loaded for FY "
                f"{submission.fiscal_year}."
            )
        else:
            ceilings = {
                line.account_id: float(line.annual_amount)
                for line in reference.line_items
            }
            allocated: dict[int, float] = {}
            consuming_states = (
                BudgetState.SUBMITTED.value,
                BudgetState.UNDER_REVIEW.value,
                BudgetState.APPROVED.value,
            )
            other_submissions = BudgetSubmission.query.filter_by(
                period_type="yearly",
                fiscal_year=submission.fiscal_year,
            ).filter(
                BudgetSubmission.id != submission.id,
                BudgetSubmission.state.in_(consuming_states),
            ).all()
            for other in other_submissions:
                for item in other.line_items:
                    allocated[item.account_id] = (
                        allocated.get(item.account_id, 0.0) + float(item.annual_amount)
                    )
            for item in submission.line_items:
                allocated[item.account_id] = (
                    allocated.get(item.account_id, 0.0) + float(item.annual_amount)
                )
            for account_id, amount in allocated.items():
                ceiling = ceilings.get(account_id, 0.0)
                if amount > ceiling + current_app.config.get(
                    "BUDGET_RECONCILIATION_TOLERANCE", 0.01
                ):
                    from ..models import ChartOfAccount

                    account = db.session.get(ChartOfAccount, account_id)
                    code = account.code if account else str(account_id)
                    errors.append(
                        f"Account {code}: yearly branch allocations "
                        f"({amount:.2f}) exceed the department reference ceiling "
                        f"({ceiling:.2f}) for FY {submission.fiscal_year}."
                    )

    for item in submission.line_items:
        item.recompute()
        annual = float(item.annual_amount)
        monthly_sum = float(item.total_to_date)

        if submission.period_type == "monthly" and len(item.monthly_amounts or []) != 12:
            errors.append(
                f"Account {item.account.code}: expected 12 monthly amounts, got "
                f"{len(item.monthly_amounts or [])}."
            )

        if abs(monthly_sum - annual) > tolerance:
            errors.append(
                f"Account {item.account.code}: monthly total ({monthly_sum:.2f}) "
                f"does not reconcile with annual amount ({annual:.2f})."
            )

        if annual < 0:
            errors.append(f"Account {item.account.code}: annual amount is negative.")
        if any(float(a) < 0 for a in (item.monthly_amounts or [])):
            errors.append(f"Account {item.account.code}: a monthly amount is negative.")
        if float(item.balance) < 0:
            errors.append(
                f"Account {item.account.code}: balance is negative "
                f"(spent/planned exceeds budgeted amount)."
            )

    return errors


def submit(user, submission: BudgetSubmission) -> BudgetSubmission:
    if not user_has_permission(user, Permission.SUBMIT_OWN_BUDGET):
        raise BudgetError("Not permitted to submit budgets.", status_code=403)
    if not _is_branch_authority(user, submission.branch_id):
        raise BudgetError("Cannot submit a budget for another branch.", status_code=403)
    if not submission.can_transition_to(BudgetState.SUBMITTED):
        raise BudgetError(
            f"Cannot submit from state '{submission.state}'.", status_code=409
        )

    errors = validate_submission(submission, lock_reference=True)
    if errors:
        raise BudgetError("Validation failed.", status_code=422, errors=errors)

    from_state = submission.state
    submission.state = BudgetState.SUBMITTED.value
    db.session.flush()

    decision = DecisionHistory(
        submission_id=submission.id,
        actor_id=user.id,
        from_state=from_state,
        to_state=submission.state,
        comment=None,
    )
    db.session.add(decision)
    record_audit(
        user, "BUDGET_SUBMITTED", "BudgetSubmission", submission.id,
        before={"state": from_state}, after={"state": submission.state},
    )

    for finance_user in _finance_directors():
        notify(
            finance_user, "submission",
            f"Budget submission #{submission.id} for {submission.branch.name} "
            f"is awaiting review.",
            related_entity_type="BudgetSubmission", related_entity_id=submission.id,
        )

    db.session.commit()
    return submission


def start_review(user, submission: BudgetSubmission) -> BudgetSubmission:
    if not user_has_permission(user, Permission.REVIEW_DECIDE_BUDGET):
        raise BudgetError("Not permitted to review budgets.", status_code=403)
    if not submission.can_transition_to(BudgetState.UNDER_REVIEW):
        raise BudgetError(f"Cannot review from state '{submission.state}'.", status_code=409)

    from_state = submission.state
    submission.state = BudgetState.UNDER_REVIEW.value
    db.session.flush()
    db.session.add(DecisionHistory(
        submission_id=submission.id, actor_id=user.id,
        from_state=from_state, to_state=submission.state,
    ))
    record_audit(user, "BUDGET_REVIEW_STARTED", "BudgetSubmission", submission.id,
                 before={"state": from_state}, after={"state": submission.state})
    db.session.commit()
    return submission


def decide(user, submission: BudgetSubmission, decision: str, comment: str | None = None) -> BudgetSubmission:
    """`decision` is one of 'approve', 'deny', 'return'."""
    if not user_has_permission(user, Permission.REVIEW_DECIDE_BUDGET):
        raise BudgetError("Not permitted to decide on budgets.", status_code=403)

    target_state = {
        "approve": BudgetState.APPROVED,
        "deny": BudgetState.DENIED,
        "return": BudgetState.RETURNED_FOR_REVISION,
    }.get(decision)
    if target_state is None:
        raise BudgetError("Unknown decision type.", status_code=400)
    if not submission.can_transition_to(target_state):
        raise BudgetError(
            f"Cannot {decision} from state '{submission.state}'.", status_code=409
        )
    if decision in ("deny", "return") and not comment:
        raise BudgetError(f"A comment is required to {decision} a submission.", status_code=422)

    from_state = submission.state
    submission.state = target_state.value
    db.session.flush()
    db.session.add(DecisionHistory(
        submission_id=submission.id, actor_id=user.id,
        from_state=from_state, to_state=submission.state, comment=comment,
    ))
    record_audit(
        user, f"BUDGET_{decision.upper()}D" if decision != "return" else "BUDGET_RETURNED",
        "BudgetSubmission", submission.id,
        before={"state": from_state}, after={"state": submission.state, "comment": comment},
    )

    notif_type = {"approve": "approved", "deny": "denied", "return": "returned"}[decision]
    notify(
        submission.submitted_by, notif_type,
        f"Budget submission #{submission.id} was {notif_type}."
        + (f" Comment: {comment}" if comment else ""),
        related_entity_type="BudgetSubmission", related_entity_id=submission.id,
    )

    db.session.commit()
    return submission


def _finance_directors():
    from ..models import User
    return User.query.filter_by(role=Role.DIRECTOR_FINANCE.value, active=True).all()
