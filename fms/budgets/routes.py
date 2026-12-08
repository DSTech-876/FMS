from flask import Blueprint, jsonify, request, abort
from flask_login import login_required, current_user

from ..models import BudgetLineItem, BudgetSubmission
from ..rbac import Permission, user_has_permission
from . import services
from .services import BudgetError

bp = Blueprint("budgets", __name__, url_prefix="/api/budgets")


def _can_view(submission: BudgetSubmission) -> bool:
    if user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS):
        return True
    if user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS):
        return current_user.branch_id == submission.branch_id
    return False


def _serialize(submission: BudgetSubmission) -> dict:
    return {
        "id": submission.id,
        "branch_id": submission.branch_id,
        "period_type": submission.period_type,
        "fiscal_year": submission.fiscal_year,
        "period_index": submission.period_index,
        "state": submission.state,
        "submitted_by_id": submission.submitted_by_id,
        "line_items": [
            {
                "id": li.id,
                "account_id": li.account_id,
                "account_code": li.account.code,
                "activity": li.activity,
                "annual_amount": float(li.annual_amount),
                "monthly_amounts": li.monthly_amounts,
                "total_to_date": float(li.total_to_date),
                "balance": float(li.balance),
            }
            for li in submission.line_items
        ],
        "decisions": [
            {
                "actor_id": d.actor_id,
                "from_state": d.from_state,
                "to_state": d.to_state,
                "comment": d.comment,
                "decided_at": d.decided_at.isoformat(),
            }
            for d in submission.decisions
        ],
    }


@bp.errorhandler(BudgetError)
def handle_budget_error(err: BudgetError):
    body = {"error": err.message}
    if err.errors:
        body["validation_errors"] = err.errors
    return jsonify(body), err.status_code


@bp.get("")
@login_required
def list_submissions():
    query = BudgetSubmission.query
    if not user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS):
        if user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS):
            query = query.filter_by(branch_id=current_user.branch_id)
        else:
            abort(403)
    branch_id = request.args.get("branch_id", type=int)
    if branch_id:
        query = query.filter_by(branch_id=branch_id)
    return jsonify([_serialize(s) for s in query.all()])


@bp.get("/<int:submission_id>")
@login_required
def get_submission(submission_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    if not _can_view(submission):
        abort(403)
    return jsonify(_serialize(submission))


@bp.post("")
@login_required
def create_submission():
    data = request.get_json(silent=True) or {}
    submission = services.create_submission(
        current_user,
        branch_id=data.get("branch_id"),
        period_type=data.get("period_type"),
        fiscal_year=data.get("fiscal_year"),
        period_index=data.get("period_index", 0),
    )
    return jsonify(_serialize(submission)), 201


@bp.post("/<int:submission_id>/line-items")
@login_required
def add_line_item(submission_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    data = request.get_json(silent=True) or {}
    services.add_line_item(
        current_user, submission,
        account_id=data.get("account_id"),
        annual_amount=data.get("annual_amount", 0),
        monthly_amounts=data.get("monthly_amounts", []),
        activity=data.get("activity"),
    )
    return jsonify(_serialize(submission)), 201


@bp.put("/<int:submission_id>/line-items/<int:item_id>")
@login_required
def update_line_item(submission_id, item_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    item = BudgetLineItem.query.get_or_404(item_id)
    data = request.get_json(silent=True) or {}
    services.update_line_item(
        current_user, submission, item,
        account_id=data.get("account_id", item.account_id),
        annual_amount=data.get("annual_amount", item.annual_amount),
        monthly_amounts=data.get("monthly_amounts", item.monthly_amounts),
        activity=data.get("activity", item.activity),
    )
    return jsonify(_serialize(submission))


@bp.post("/<int:submission_id>/submit")
@login_required
def submit_submission(submission_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    services.submit(current_user, submission)
    return jsonify(_serialize(submission))


@bp.post("/<int:submission_id>/start-review")
@login_required
def start_review(submission_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    services.start_review(current_user, submission)
    return jsonify(_serialize(submission))


@bp.post("/<int:submission_id>/decide")
@login_required
def decide_submission(submission_id):
    submission = BudgetSubmission.query.get_or_404(submission_id)
    data = request.get_json(silent=True) or {}
    services.decide(
        current_user, submission,
        decision=data.get("decision"),
        comment=data.get("comment"),
    )
    return jsonify(_serialize(submission))
