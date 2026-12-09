"""Store a vector per incident for the similar-incidents search.

Kept apart from incident so the embedding model can change, or embeddings be
recomputed, without touching the ingested data. model and text_hash say what
the vector was computed from; an upload re-embeds an incident only when they
change. The dimension (384) is the configured model's (all-MiniLM-L6-v2).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMPTZ = sa.TIMESTAMP(timezone=True)


def upgrade() -> None:
    op.create_table(
        "incident_embedding",
        sa.Column(
            "incident_id",
            sa.BigInteger,
            sa.ForeignKey("incident.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("model", sa.Text, nullable=False, comment="embedding model that made the vector"),
        sa.Column("text_hash", sa.Text, nullable=False, comment="sha256 of the text embedded"),
        sa.Column("created_at", TIMESTAMPTZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TIMESTAMPTZ, nullable=False, server_default=sa.func.now()),
    )
    # SQLAlchemy has no vector type; the type comes from the pgvector extension.
    op.execute("ALTER TABLE incident_embedding ADD COLUMN embedding vector(384) NOT NULL")


def downgrade() -> None:
    op.drop_table("incident_embedding")
