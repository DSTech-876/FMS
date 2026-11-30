from flask import Blueprint, jsonify, request, abort
from flask_login import login_required, current_user

from ..models import AuditLog
from ..rbac import Permission, user_has_permission

bp = Blueprint("audit", __name__, url_prefix="/api/audit")


def _serialize(entry: AuditLog) -> dict:
    return {
        "id": entry.id,
        "actor_id": entry.actor_id,
        "action": entry.action,
        "entity_type": entry.entity_type,
        "entity_id": entry.entity_id,
        "before": entry.before,
        "after": entry.after,
        "created_at": entry.created_at.isoformat(),
    }


@bp.get("")
@login_required
def list_audit_log():
    if user_has_permission(current_user, Permission.VIEW_AUDIT_LOG):
        query = AuditLog.query
    elif user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_AUDIT_LOG):
        # Branch-scoped roles only see audit entries tied to their own branch's
        # budget submissions.
        from ..models import BudgetSubmission

        submission_ids = [
            s.id
            for s in BudgetSubmission.query.filter_by(
                branch_id=current_user.branch_id
            ).all()
        ]
        query = AuditLog.query.filter(
            AuditLog.entity_type == "BudgetSubmission",
            AuditLog.entity_id.in_(submission_ids) if submission_ids else False,
        )
    else:
        abort(403)

    entity_type = request.args.get("entity_type")
    if entity_type:
        query = query.filter_by(entity_type=entity_type)
    return jsonify([_serialize(e) for e in query.order_by(AuditLog.created_at.desc()).all()])
