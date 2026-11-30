from datetime import datetime, timezone
from enum import Enum

from ..extensions import db


class NotificationType(str, Enum):
    SUBMISSION = "submission"
    RETURNED = "returned"
    APPROVED = "approved"
    DENIED = "denied"
    DEADLINE_APPROACHING = "deadline_approaching"
    ADMIN_CHANGE = "admin_change"


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    type = db.Column(db.String(40), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    related_entity_type = db.Column(db.String(60), nullable=True)
    related_entity_id = db.Column(db.Integer, nullable=True)
    read_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    recipient = db.relationship("User")

    @property
    def is_read(self) -> bool:
        return self.read_at is not None
