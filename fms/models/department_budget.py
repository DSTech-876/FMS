from datetime import datetime, timezone

from ..extensions import db


class DepartmentBudgetReference(db.Model):
    __tablename__ = "department_budget_references"

    id = db.Column(db.Integer, primary_key=True)
    fiscal_year = db.Column(db.String(9), unique=True, nullable=False, index=True)
    source_filename = db.Column(db.String(255), nullable=False)
    document_title = db.Column(db.String(255), nullable=False, default="")
    head_number = db.Column(db.String(30), nullable=True)
    imported_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    imported_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    imported_by = db.relationship("User")
    line_items = db.relationship(
        "DepartmentBudgetReferenceLine",
        back_populates="reference",
        cascade="all, delete-orphan",
    )


class DepartmentBudgetReferenceLine(db.Model):
    __tablename__ = "department_budget_reference_lines"
    __table_args__ = (
        db.UniqueConstraint(
            "reference_id", "account_id", name="uq_department_budget_reference_account"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    reference_id = db.Column(
        db.Integer,
        db.ForeignKey("department_budget_references.id"),
        nullable=False,
        index=True,
    )
    account_id = db.Column(
        db.Integer, db.ForeignKey("chart_of_accounts.id"), nullable=False
    )
    annual_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    monthly_amounts = db.Column(db.JSON, nullable=False, default=list)

    reference = db.relationship(
        "DepartmentBudgetReference", back_populates="line_items"
    )
    account = db.relationship("ChartOfAccount")
