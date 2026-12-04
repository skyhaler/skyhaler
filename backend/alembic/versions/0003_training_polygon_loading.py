"""add training polygon loading provenance and indexes

Revision ID: 0003_training_polygon_loading
Revises: 0002_risk_cells_no2_nullable
Create Date: 2026-12-05 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_training_polygon_loading"
down_revision: Union[str, Sequence[str], None] = "0002_risk_cells_no2_nullable"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("training_polygons", sa.Column("block_id", sa.Text(), nullable=True))
    op.add_column("training_polygons", sa.Column("source_dataset", sa.Text(), nullable=True))
    op.add_column("training_polygons", sa.Column("source_feature_id", sa.Text(), nullable=True))
    op.create_unique_constraint(
        "uq_training_polygons_source_feature",
        "training_polygons",
        ["source_dataset", "source_feature_id"],
    )
    op.create_check_constraint(
        "ck_training_polygons_split",
        "training_polygons",
        "split IS NULL OR split IN ('train', 'test')",
    )
    op.create_index("ix_training_polygons_label", "training_polygons", ["label"])
    op.create_index("ix_training_polygons_split", "training_polygons", ["split"])
    op.create_index("ix_training_polygons_block_id", "training_polygons", ["block_id"])


def downgrade() -> None:
    op.drop_index("ix_training_polygons_block_id", table_name="training_polygons")
    op.drop_index("ix_training_polygons_split", table_name="training_polygons")
    op.drop_index("ix_training_polygons_label", table_name="training_polygons")
    op.drop_constraint("ck_training_polygons_split", "training_polygons", type_="check")
    op.drop_constraint("uq_training_polygons_source_feature", "training_polygons", type_="unique")
    op.drop_column("training_polygons", "source_feature_id")
    op.drop_column("training_polygons", "source_dataset")
    op.drop_column("training_polygons", "block_id")
