"""Install pgvector, used to search incidents by meaning.

The extension goes in its own schema, "extensions", which holds no tables.
Tenant connections put it on their search_path next to the tenant's schema
(app/db/engine.py), so the vector type and its operators resolve there
without letting a query fall back to another tenant-visible schema.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS extensions")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS vector")
    op.execute("DROP SCHEMA IF EXISTS extensions")
