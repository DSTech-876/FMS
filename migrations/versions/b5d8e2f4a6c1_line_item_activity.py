"""Add budget_line_items.activity

Revision ID: b5d8e2f4a6c1
Revises: 9b3f2c8a1d04
Create Date: 2026-12-08 15:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b5d8e2f4a6c1'
down_revision = '9b3f2c8a1d04'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('budget_line_items', schema=None) as batch_op:
        batch_op.add_column(sa.Column('activity', sa.String(length=120), nullable=True))
        batch_op.create_index(batch_op.f('ix_budget_line_items_activity'), ['activity'], unique=False)


def downgrade():
    with op.batch_alter_table('budget_line_items', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_budget_line_items_activity'))
        batch_op.drop_column('activity')
