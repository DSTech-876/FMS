from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user

from ..extensions import db
from ..models import Branch, User
from ..rbac import Permission, requires_permission
from ..audit import record_audit
from ..notifications import notify

bp = Blueprint("branches", __name__, url_prefix="/api/branches")


@bp.get("")
@login_required
def list_branches():
    branches = Branch.query.all()
    return jsonify([
        {
            "id": b.id,
            "name": b.name,
            "code": b.code,
            "head_user_id": b.head_user_id,
        }
        for b in branches
    ])


@bp.post("/<int:branch_id>/head")
@requires_permission(Permission.MANAGE_BRANCH_HEADS)
def assign_head(branch_id):
    branch = Branch.query.get_or_404(branch_id)
    data = request.get_json(silent=True) or {}
    new_head_id = data.get("user_id")
    new_head = db.session.get(User, new_head_id) if new_head_id else None
    if new_head_id and (new_head is None or not new_head.active):
        return jsonify(error="user not found or not active"), 404

    before_head_id = branch.head_user_id
    branch.head_user_id = new_head_id
    released = []
    if new_head is not None:
        new_head.branch_id = branch.id
        # A user can only head one branch; clear any stale headship left
        # over from a previous assignment so the two don't fall out of sync.
        for other in Branch.query.filter(
            Branch.head_user_id == new_head.id, Branch.id != branch.id
        ).all():
            other.head_user_id = None
            record_audit(
                current_user, "BRANCH_HEAD_ASSIGNED", "Branch", other.id,
                before={"head_user_id": new_head.id}, after={"head_user_id": None},
            )
            released.append(other.name)

    record_audit(
        current_user, "BRANCH_HEAD_ASSIGNED", "Branch", branch.id,
        before={"head_user_id": before_head_id}, after={"head_user_id": new_head_id},
    )
    if new_head is not None:
        notify(
            new_head, "admin_change",
            f"You have been assigned as head of {branch.name}.",
            related_entity_type="Branch", related_entity_id=branch.id,
        )
    db.session.commit()
    return jsonify(id=branch.id, head_user_id=branch.head_user_id)
