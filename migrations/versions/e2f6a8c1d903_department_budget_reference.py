"""Add yearly department budget references

Revision ID: e2f6a8c1d903
Revises: c7e9a3b5d2f4
Create Date: 2026-12-29 18:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "e2f6a8c1d903"
down_revision = "c7e9a3b5d2f4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "department_budget_references",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.String(length=9), nullable=False),
        sa.Column("source_filename", sa.String(length=255), nullable=False),
        sa.Column("document_title", sa.String(length=255), nullable=False),
        sa.Column("head_number", sa.String(length=30), nullable=True),
        sa.Column("imported_by_id", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["imported_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fiscal_year"),
    )
    op.create_index(
        op.f("ix_department_budget_references_fiscal_year"),
        "department_budget_references",
        ["fiscal_year"],
        unique=True,
    )
    op.create_table(
        "department_budget_reference_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reference_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("annual_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("monthly_amounts", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["chart_of_accounts.id"]),
        sa.ForeignKeyConstraint(
            ["reference_id"], ["department_budget_references.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reference_id",
            "account_id",
            name="uq_department_budget_reference_account",
        ),
    )
    op.create_index(
        op.f("ix_department_budget_reference_lines_reference_id"),
        "department_budget_reference_lines",
        ["reference_id"],
        unique=False,
    )


def downgrade():
    op.drop_index(
        op.f("ix_department_budget_reference_lines_reference_id"),
        table_name="department_budget_reference_lines",
    )
    op.drop_table("department_budget_reference_lines")
    op.drop_index(
        op.f("ix_department_budget_references_fiscal_year"),
        table_name="department_budget_references",
    )
    op.drop_table("department_budget_references")
