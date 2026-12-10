"""Add single-use 2FA recovery codes.

Revision ID: 8d5f2a9c7e41
Revises: 53f273216a3c
"""
from alembic import op
import sqlalchemy as sa

revision = "8d5f2a9c7e41"
down_revision = "53f273216a3c"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recovery_code",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_recovery_code_user_hash"),
    )


def downgrade():
    op.drop_table("recovery_code")
