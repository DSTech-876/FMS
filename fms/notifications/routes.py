from flask import Blueprint, jsonify
from flask_login import login_required, current_user

from ..extensions import db
from ..models import Notification
from .service import mark_read

bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


def _serialize(n: Notification) -> dict:
    return {
        "id": n.id,
        "type": n.type,
        "message": n.message,
        "related_entity_type": n.related_entity_type,
        "related_entity_id": n.related_entity_id,
        "is_read": n.is_read,
        "created_at": n.created_at.isoformat(),
    }


@bp.get("")
@login_required
def list_my_notifications():
    notes = (
        Notification.query.filter_by(recipient_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .all()
    )
    return jsonify([_serialize(n) for n in notes])


@bp.post("/<int:notification_id>/read")
@login_required
def mark_notification_read(notification_id):
    note = Notification.query.get_or_404(notification_id)
    if note.recipient_id != current_user.id:
        from flask import abort
        abort(403)
    mark_read(note)
    db.session.commit()
    return jsonify(_serialize(note))
