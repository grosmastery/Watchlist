"""add runtime to titles

Revision ID: c3d91a7e5f28
Revises: f0c2d339c10d
Create Date: 2026-11-22 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3d91a7e5f28"
down_revision: str | Sequence[str] | None = "f0c2d339c10d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("titles", sa.Column("runtime", sa.Integer(), nullable=True))
    op.execute("UPDATE titles SET last_synced_at = NULL WHERE type = 'movie'")


def downgrade() -> None:
    op.drop_column("titles", "runtime")
