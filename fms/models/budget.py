from datetime import datetime, timezone
from enum import Enum

from ..extensions import db


class BudgetState(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    DENIED = "denied"
    RETURNED_FOR_REVISION = "returned_for_revision"


# Terminal states can only change via a new amendment submission.
TERMINAL_STATES = {BudgetState.APPROVED, BudgetState.DENIED}

# Non-terminal states block a duplicate submission for the same
# branch/period.
ACTIVE_STATES = {
    BudgetState.DRAFT,
    BudgetState.SUBMITTED,
    BudgetState.UNDER_REVIEW,
    BudgetState.RETURNED_FOR_REVISION,
}

ALLOWED_TRANSITIONS = {
    BudgetState.DRAFT: {BudgetState.SUBMITTED},
    BudgetState.SUBMITTED: {BudgetState.UNDER_REVIEW, BudgetState.RETURNED_FOR_REVISION, BudgetState.APPROVED, BudgetState.DENIED},
    BudgetState.UNDER_REVIEW: {BudgetState.APPROVED, BudgetState.DENIED, BudgetState.RETURNED_FOR_REVISION},
    BudgetState.RETURNED_FOR_REVISION: {BudgetState.SUBMITTED},
    BudgetState.APPROVED: set(),
    BudgetState.DENIED: set(),
}


class PeriodType(str, Enum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class BudgetSubmission(db.Model):
    __tablename__ = "budget_submissions"
    __table_args__ = (
        db.Index(
            "ix_budget_branch_period",
            "branch_id",
            "period_type",
            "fiscal_year",
            "period_index",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False)
    period_type = db.Column(db.String(20), nullable=False)
    fiscal_year = db.Column(db.String(9), nullable=False)  # e.g. "2027-2028"
    period_index = db.Column(db.Integer, nullable=False, default=0)  # 1-12, 1-4, or 0 for yearly
    state = db.Column(db.String(30), nullable=False, default=BudgetState.DRAFT.value)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    parent_submission_id = db.Column(
        db.Integer, db.ForeignKey("budget_submissions.id"), nullable=True
    )
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    branch = db.relationship("Branch")
    submitted_by = db.relationship("User")
    line_items = db.relationship(
        "BudgetLineItem", back_populates="submission", cascade="all, delete-orphan"
    )
    decisions = db.relationship(
        "DecisionHistory",
        back_populates="submission",
        order_by="DecisionHistory.decided_at",
        cascade="all, delete-orphan",
    )

    def can_transition_to(self, new_state: BudgetState) -> bool:
        current = BudgetState(self.state)
        return new_state in ALLOWED_TRANSITIONS.get(current, set())

    def is_terminal(self) -> bool:
        return BudgetState(self.state) in TERMINAL_STATES


class BudgetLineItem(db.Model):
    __tablename__ = "budget_line_items"

    id = db.Column(db.Integer, primary_key=True)
    submission_id = db.Column(
        db.Integer, db.ForeignKey("budget_submissions.id"), nullable=False
    )
    account_id = db.Column(
        db.Integer, db.ForeignKey("chart_of_accounts.id"), nullable=False
    )
    # The programme activity the spending supports (free text, e.g.
    # "Forensic analysis"); used to group the finance summary sheet.
    activity = db.Column(db.String(120), nullable=True, index=True)
    annual_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    # Twelve monthly figures stored as a JSON array of floats/decimals.
    monthly_amounts = db.Column(db.JSON, nullable=False, default=list)
    total_to_date = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    balance = db.Column(db.Numeric(14, 2), nullable=False, default=0)

    submission = db.relationship("BudgetSubmission", back_populates="line_items")
    account = db.relationship("ChartOfAccount")

    def recompute(self) -> None:
        """Recompute derived totals server-side; never trust client input."""
        amounts = self.monthly_amounts or []
        self.total_to_date = sum(float(a) for a in amounts)
        self.balance = float(self.annual_amount) - float(self.total_to_date)


class DecisionHistory(db.Model):
    """Immutable, append-only record of every lifecycle transition."""

    __tablename__ = "decision_history"

    id = db.Column(db.Integer, primary_key=True)
    submission_id = db.Column(
        db.Integer, db.ForeignKey("budget_submissions.id"), nullable=False
    )
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    from_state = db.Column(db.String(30), nullable=False)
    to_state = db.Column(db.String(30), nullable=False)
    comment = db.Column(db.Text, nullable=True)
    decided_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    submission = db.relationship("BudgetSubmission", back_populates="decisions")
    actor = db.relationship("User")
