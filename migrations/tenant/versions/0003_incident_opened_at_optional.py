"""Allow incidents without an opening time.

A ticket whose opening time is missing or unreadable is still worth keeping
(its text and resolution matter most), so opened_at becomes optional; the
row is flagged instead of rejected.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("incident", "opened_at", nullable=True)


def downgrade() -> None:
    op.alter_column("incident", "opened_at", nullable=False)
