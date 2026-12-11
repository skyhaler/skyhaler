"""drop phone number and notification channel columns from users

Revision ID: 0007_drop_phone_channels
Revises: 0006_roles_and_reports
Create Date: 2026-12-11 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_drop_phone_channels"
down_revision: Union[str, Sequence[str], None] = "0006_roles_and_reports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("users", "phone")
    op.drop_column("users", "notify_sms")
    op.drop_column("users", "notify_email")


def downgrade() -> None:
    op.add_column(
        "users",
        sa.Column("notify_email", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "users",
        sa.Column("notify_sms", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("users", sa.Column("phone", sa.String(), nullable=True))