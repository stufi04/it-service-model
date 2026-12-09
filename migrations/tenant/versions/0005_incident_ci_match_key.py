"""Record which CI attribute a ticket's host refers to.

Sources name affected CIs differently (alpha by name, beta by FQDN). A link
keeps its match key so that, when a later CMDB upload adds the CI, an
unresolved link is matched by the same rule it was created with.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Links stored so far all came from alpha, which matches by name.
    op.add_column(
        "incident_ci",
        sa.Column(
            "match_key",
            sa.Text,
            nullable=False,
            server_default="name",
            comment="the CI attribute host_raw refers to: name | fqdn",
        ),
    )
    op.alter_column("incident_ci", "match_key", server_default=None)
    op.create_check_constraint(
        "incident_ci_match_key_valid", "incident_ci", "match_key IN ('name', 'fqdn')"
    )


def downgrade() -> None:
    op.drop_constraint("incident_ci_match_key_valid", "incident_ci", type_="check")
    op.drop_column("incident_ci", "match_key")
