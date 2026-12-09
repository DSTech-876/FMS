"""Rewrite chart_of_accounts.code as ObjS1.S2.S3 (2.1.1.5 -> 21.1.5)

Revision ID: c7e9a3b5d2f4
Revises: b5d8e2f4a6c1
Create Date: 2026-12-09 17:45:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7e9a3b5d2f4'
down_revision = 'b5d8e2f4a6c1'
branch_labels = None
depends_on = None


accounts = sa.table(
    'chart_of_accounts',
    sa.column('id', sa.Integer),
    sa.column('code', sa.String),
    sa.column('obj', sa.Integer),
    sa.column('s1', sa.Integer),
    sa.column('s2', sa.Integer),
    sa.column('s3', sa.Integer),
)


def _rewrite(fmt):
    conn = op.get_bind()
    rows = conn.execute(sa.select(accounts.c.id, accounts.c.obj, accounts.c.s1,
                                  accounts.c.s2, accounts.c.s3)).fetchall()
    for row in rows:
        conn.execute(
            accounts.update()
            .where(accounts.c.id == row.id)
            .values(code=fmt(row.obj, row.s1, row.s2, row.s3))
        )


def upgrade():
    _rewrite(lambda obj, s1, s2, s3: f"{obj}{s1}.{s2}.{s3}")


def downgrade():
    _rewrite(lambda obj, s1, s2, s3: f"{obj}.{s1}.{s2}.{s3}")
