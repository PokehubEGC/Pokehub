"""Add fakenodo deposition table.

Revision ID: f4c8e2a1b9d0
Revises: 8d5f2a9c7e41
"""

import sqlalchemy as sa
from alembic import op

revision = "f4c8e2a1b9d0"
down_revision = "8d5f2a9c7e41"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("deposition"):
        op.create_table(
            "deposition",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("doi", sa.String(length=50), nullable=True),
            sa.Column("conceptdoi", sa.String(length=100), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("files_changed", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )


def downgrade():
    bind = op.get_bind()
    if sa.inspect(bind).has_table("deposition"):
        op.drop_table("deposition")

