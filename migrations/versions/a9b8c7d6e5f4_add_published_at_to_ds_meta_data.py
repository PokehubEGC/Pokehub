"""Add ds_meta_data.published_at (real publication date, distinct from creation)."""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a9b8c7d6e5f4"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ds_meta_data", sa.Column("published_at", sa.DateTime(), nullable=True))
    # Datasets that already have a DOI were published when they were created
    # (the best information available); drafts stay NULL.
    op.execute(
        "UPDATE ds_meta_data SET published_at = "
        "(SELECT created_at FROM datasets WHERE datasets.ds_meta_data_id = ds_meta_data.id) "
        "WHERE dataset_doi IS NOT NULL AND dataset_doi != ''"
    )


def downgrade():
    op.drop_column("ds_meta_data", "published_at")
