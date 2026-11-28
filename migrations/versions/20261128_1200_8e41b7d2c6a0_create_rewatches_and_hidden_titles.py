"""create rewatches and hidden titles

Revision ID: 8e41b7d2c6a0
Revises: c3d91a7e5f28
Create Date: 2026-11-28 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e41b7d2c6a0"
down_revision: str | Sequence[str] | None = "c3d91a7e5f28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rewatches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_title_id", sa.BigInteger(), nullable=False),
        sa.Column("watched_on", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_title_id"],
            ["user_titles.id"],
            name=op.f("fk_rewatches_user_title_id_user_titles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rewatches")),
    )
    op.create_index(
        op.f("ix_rewatches_user_title_id"), "rewatches", ["user_title_id"], unique=False
    )
    op.create_table(
        "hidden_titles",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=10), nullable=False),
        sa.Column("tmdb_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("poster_path", sa.String(length=255), nullable=True),
        sa.Column("subtitle", sa.String(length=100), nullable=False),
        sa.Column(
            "hidden_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "media_type IN ('tv', 'movie')", name=op.f("ck_hidden_titles_media_type_valid")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_hidden_titles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "media_type", "tmdb_id", name=op.f("pk_hidden_titles")),
    )
    op.create_index(
        "ix_hidden_titles_user_id_hidden_at",
        "hidden_titles",
        ["user_id", "hidden_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_hidden_titles_user_id_hidden_at", table_name="hidden_titles")
    op.drop_table("hidden_titles")
    op.drop_index(op.f("ix_rewatches_user_title_id"), table_name="rewatches")
    op.drop_table("rewatches")
