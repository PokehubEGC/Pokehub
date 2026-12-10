"""Add Pokéhub JSON dataset support and decouple Hubfile from FeatureModel.

1. Adds ``dataset_kind`` discriminator column to ``datasets`` (default ``"uvl"``)
   for SQLAlchemy single-table inheritance (UVLDataset vs PokehubDataset).
2. Makes ``hubfiles.feature_model_id`` nullable so non-UVL files can exist without
   creating a dummy ``feature_model`` row.
3. Creates ``pokehub_model`` domain table referencing ``datasets.id`` and
   ``hubfiles.id`` (keeping ``hubfiles`` free of domain-specific foreign keys).

Revision ID: d4e5f6a7b8c9
Revises: e5f6a7b8c9d0
Create Date: 2026-11-19
"""

import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "datasets",
        sa.Column("dataset_kind", sa.String(length=32), nullable=False, server_default="uvl"),
    )

    op.alter_column(
        "hubfiles",
        "feature_model_id",
        existing_type=sa.Integer(),
        nullable=True,
    )

    op.create_table(
        "pokehub_model",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("hubfile_id", sa.Integer(), nullable=True),
        sa.Column("reglamento", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("generacion", sa.Integer(), nullable=True),
        sa.Column("monotype", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("modalidad", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("pokemon_count", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hubfile_id"], ["hubfiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hubfile_id", name="uq_pokehub_model_hubfile_id"),
    )
    op.create_index("ix_pokehub_model_dataset_id", "pokehub_model", ["dataset_id"])
    op.create_index("ix_pokehub_model_hubfile_id", "pokehub_model", ["hubfile_id"])


def downgrade():
    op.drop_table("pokehub_model")
    op.alter_column(
        "hubfiles",
        "feature_model_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.drop_column("datasets", "dataset_kind")
