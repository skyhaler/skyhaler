"""make risk_cells.no2_normalized nullable

Cells that have an ambrosia score but no valid NO2 now store ``NULL`` instead of a
fake ``0.0`` (missing is not the same as clean air). ``no2_cells.no2_normalized``
stays NOT NULL because a row is only emitted when NO2 is valid.

Revision ID: 0002_risk_cells_no2_nullable
Revises: 0001_initial_schema
Create Date: 2026-11-29 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_risk_cells_no2_nullable"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "risk_cells",
        "no2_normalized",
        existing_type=sa.Float(),
        nullable=True,
    )


def downgrade() -> None:
    # Old rows cannot distinguish "no NO2" from "clean air"; use 0.0 so the column can
    # become NOT NULL again.
    op.execute("UPDATE risk_cells SET no2_normalized = 0.0 WHERE no2_normalized IS NULL;")
    op.alter_column(
        "risk_cells",
        "no2_normalized",
        existing_type=sa.Float(),
        nullable=False,
    )
