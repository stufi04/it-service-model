"""Record the value a ticket's host was looked up by.

Some sources write hosts that only match a CI after normalization (legacy:
"DB01" is srv-db01). host_lookup keeps the value that was (or, while
unresolved, will be) matched against the CI attribute named by match_key, so
a later CMDB upload can still link the ticket. host_raw keeps what the ticket
wrote.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "incident_ci",
        sa.Column(
            "host_lookup",
            sa.Text,
            comment="the value matched against the CI's match_key, e.g. srv-db01 for DB01",
        ),
    )
    # Links so far (alpha, beta) were looked up by the host as written.
    op.execute("UPDATE incident_ci SET host_lookup = host_raw")
    op.alter_column("incident_ci", "host_lookup", nullable=False)


def downgrade() -> None:
    op.drop_column("incident_ci", "host_lookup")
