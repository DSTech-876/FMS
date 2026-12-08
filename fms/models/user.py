from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db


class User(db.Model, UserMixin):
    __tablename__ = "users"
    # On SQLite, plain "INTEGER PRIMARY KEY" reuses the highest deleted
    # rowid; sqlite_autoincrement forces real AUTOINCREMENT semantics so a
    # deleted user's id is never reassigned to a later account (a stale
    # session/remember cookie must not resolve to a different user, and
    # audit entries must stay tied to one identity). PostgreSQL's serial/
    # identity sequences already behave this way by default.
    __table_args__ = {"sqlite_autoincrement": True}

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(40), nullable=False)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    # Set when an administrator disables an approved account; distinguishes
    # disabled accounts from sign-ups still awaiting approval.
    disabled_at = db.Column(db.DateTime, nullable=True)
    # Bumped whenever this account is disabled, so any session/remember-me
    # cookie issued before the disable is rejected even after re-enabling.
    session_generation = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    branch = db.relationship(
        "Branch", back_populates="members", foreign_keys=[branch_id]
    )

    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)

    def get_id(self) -> str:  # overrides UserMixin: binds the session/remember
        # cookie to the current generation, so rotating it invalidates
        # cookies issued under an earlier generation.
        return f"{self.id}.{self.session_generation}"

    @property
    def is_active(self) -> bool:  # overrides UserMixin default
        return self.active

    @property
    def is_pending(self) -> bool:
        return not self.active and self.disabled_at is None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User {self.username} role={self.role}>"
