"""Create the tenant registry.

Every tenant gets a row here and its own Postgres schema (schema_name) that
holds all of its data. This table is the only shared table.

Revision ID: 0001
Revises:
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("slug", sa.Text, nullable=False, unique=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("schema_name", sa.Text, nullable=False, unique=True),
        sa.Column(
            "timezone",
            sa.Text,
            nullable=False,
            comment="IANA zone used to interpret the tenant's local timestamps",
        ),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("tenant", schema="public")
