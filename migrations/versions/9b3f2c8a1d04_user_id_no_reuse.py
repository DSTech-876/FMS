"""Prevent SQLite user-id reuse (sqlite_autoincrement)

On SQLite, a plain "INTEGER PRIMARY KEY" reuses the highest deleted rowid.
Recreating the table with AUTOINCREMENT (via sqlite_autoincrement) ensures a
deleted user's id is never reassigned, so an old session/remember cookie
can't resolve to a different, later account. This is a no-op on other
backends (e.g. PostgreSQL), whose sequences already behave this way.

Revision ID: 9b3f2c8a1d04
Revises: 4a1f6d7e9c21
Create Date: 2026-12-08 02:05:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = '9b3f2c8a1d04'
down_revision = '4a1f6d7e9c21'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    with op.batch_alter_table(
        "users", schema=None, recreate="always",
        table_kwargs={"sqlite_autoincrement": True},
    ) as batch_op:
        pass


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    with op.batch_alter_table("users", schema=None, recreate="always") as batch_op:
        pass
