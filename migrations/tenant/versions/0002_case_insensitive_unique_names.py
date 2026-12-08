"""Make names and FQDNs unique regardless of case.

Lookups ignore case ("Partner API" and "partner api" are the same service), so
the database enforces the same rule: the plain unique constraints are replaced
by unique indexes on lower(...). ci.external_id stays case-sensitive.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, constraint created by 0001)
_UNIQUE_COLUMNS = [
    ("environment", "name", "environment_name_key"),
    ("service", "name", "service_name_key"),
    ("team", "name", "team_name_key"),
    ("ci", "name", "ci_name_key"),
    ("ci", "fqdn", "ci_fqdn_key"),
]


def upgrade() -> None:
    for table, column, constraint in _UNIQUE_COLUMNS:
        op.drop_constraint(constraint, table, type_="unique")
        op.create_index(
            f"{table}_{column}_lower_unique", table, [sa.text(f"lower({column})")], unique=True
        )


def downgrade() -> None:
    for table, column, constraint in _UNIQUE_COLUMNS:
        op.drop_index(f"{table}_{column}_lower_unique", table_name=table)
        op.create_unique_constraint(constraint, table, [column])
