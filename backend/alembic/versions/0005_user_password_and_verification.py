"""add password hash and email verification to users

Revision ID: 0005_user_password_verified
Revises: 0004_users_and_auth_tokens
Create Date: 2026-12-11 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_user_password_verified"
down_revision: Union[str, Sequence[str], None] = "0004_users_and_auth_tokens"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(), nullable=True))
    op.add_column(
        "users",
        sa.Column("email_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "email_verified")
    op.drop_column("users", "password_hash")