"""Store incident priority as its label, P1 (highest) to P4.

A bare number leaves it unclear which way the scale runs, so the internal
scale is the label itself. As text, 'P1' < 'P2' < ... still sorts by urgency.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "incident_priority_valid"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "incident", type_="check")
    op.alter_column(
        "incident",
        "priority",
        type_=sa.Text,
        postgresql_using="'P' || priority",  # NULL stays NULL
        comment="P1 (highest) to P4",
        existing_comment="0-4, i.e. P0-P4",
    )
    op.create_check_constraint(_CONSTRAINT, "incident", "priority IN ('P1', 'P2', 'P3', 'P4')")


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "incident", type_="check")
    op.alter_column(
        "incident",
        "priority",
        type_=sa.SmallInteger,
        postgresql_using="CAST(substr(priority, 2) AS smallint)",
        comment="0-4, i.e. P0-P4",
        existing_comment="P1 (highest) to P4",
    )
    op.create_check_constraint(_CONSTRAINT, "incident", "priority BETWEEN 0 AND 4")
