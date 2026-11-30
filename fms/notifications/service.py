from ..extensions import db
from ..models import Notification


def notify(recipient, type_: str, message: str, related_entity_type=None, related_entity_id=None):
    note = Notification(
        recipient_id=recipient.id,
        type=type_,
        message=message,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
    )
    db.session.add(note)
    return note


def mark_read(notification: Notification) -> None:
    from datetime import datetime, timezone

    if notification.read_at is None:
        notification.read_at = datetime.now(timezone.utc)
