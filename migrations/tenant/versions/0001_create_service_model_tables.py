"""Create the service model tables inside a tenant's schema.

Follows the data model in DESIGN_NOTES.md. Tables are created without a
schema prefix; env.py sets the search_path to the tenant's schema.

Revision ID: 0001
Revises:
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMPTZ = sa.TIMESTAMP(timezone=True)


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", TIMESTAMPTZ, nullable=False, server_default=sa.func.now())


def _audit_columns() -> list[sa.Column]:
    """created_at / updated_at / deleted_at (soft delete)."""
    return [
        _created_at(),
        sa.Column("updated_at", TIMESTAMPTZ, nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", TIMESTAMPTZ),
    ]


def _one_of(column: str, values: list[str], name: str) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return sa.CheckConstraint(f"{column} IN ({allowed})", name=name)


def upgrade() -> None:
    # --- Ingestion -------------------------------------------------------
    op.create_table(
        "upload",
        _id(),
        sa.Column("source_system", sa.Text, nullable=False),
        sa.Column("filename", sa.Text, nullable=False),
        sa.Column("content_hash", sa.Text, nullable=False, unique=True),
        sa.Column("status", sa.Text, nullable=False, server_default="received"),
        sa.Column("error", sa.Text),
        _created_at(),
        sa.Column("completed_at", TIMESTAMPTZ),
        _one_of("source_system", ["cmdb", "alpha", "beta", "legacy"], "upload_source_system_valid"),
        _one_of("status", ["received", "processing", "completed", "failed"], "upload_status_valid"),
    )

    op.create_table(
        "raw_record",
        _id(),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("upload_id", sa.BigInteger, sa.ForeignKey("upload.id"), nullable=False),
        sa.Column("row_number", sa.Integer, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("reason", sa.Text),
        sa.UniqueConstraint("upload_id", "row_number", name="raw_record_upload_row_unique"),
        _one_of("type", ["ci", "incident"], "raw_record_type_valid"),
        _one_of("status", ["ok", "flagged", "rejected"], "raw_record_status_valid"),
    )

    # --- Service model ---------------------------------------------------
    for table in ("environment", "service", "team"):
        op.create_table(
            table,
            _id(),
            sa.Column("name", sa.Text, nullable=False, unique=True),
            *_audit_columns(),
        )

    op.create_table(
        "ci",
        _id(),
        sa.Column("raw_record_id", sa.BigInteger, sa.ForeignKey("raw_record.id"), nullable=False),
        sa.Column("external_id", sa.Text, nullable=False, unique=True),
        sa.Column("name", sa.Text, nullable=False, unique=True),
        sa.Column("fqdn", sa.Text, unique=True),
        sa.Column("type", sa.Text),
        sa.Column("env_id", sa.BigInteger, sa.ForeignKey("environment.id")),
        sa.Column("service_id", sa.BigInteger, sa.ForeignKey("service.id")),
        sa.Column("team_id", sa.BigInteger, sa.ForeignKey("team.id"), comment="owning team"),
        *_audit_columns(),
    )
    op.create_index("ci_env_id_idx", "ci", ["env_id"])
    op.create_index("ci_service_id_idx", "ci", ["service_id"])
    op.create_index("ci_team_id_idx", "ci", ["team_id"])

    op.create_table(
        "ci_dependency",
        _id(),
        sa.Column("ci_id", sa.BigInteger, sa.ForeignKey("ci.id"), nullable=False),
        sa.Column(
            "depends_on_ci_id",
            sa.BigInteger,
            sa.ForeignKey("ci.id"),
            comment="NULL when the target is not in the CMDB",
        ),
        sa.Column("depends_on_raw", sa.Text, nullable=False),
        _created_at(),
        sa.UniqueConstraint("ci_id", "depends_on_raw", name="ci_dependency_unique"),
    )
    op.create_index("ci_dependency_depends_on_idx", "ci_dependency", ["depends_on_ci_id"])

    # --- Tickets ---------------------------------------------------------
    op.create_table(
        "incident",
        _id(),
        sa.Column("raw_record_id", sa.BigInteger, sa.ForeignKey("raw_record.id"), nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("external_id", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("closing_note", sa.Text),
        sa.Column("status", sa.Text),
        sa.Column("status_raw", sa.Text),
        sa.Column("priority", sa.SmallInteger, comment="0-4, i.e. P0-P4"),
        sa.Column("priority_raw", sa.Text),
        sa.Column("assigned_team_id", sa.BigInteger, sa.ForeignKey("team.id")),
        sa.Column("channel", sa.Text),
        sa.Column("opened_at", TIMESTAMPTZ, nullable=False, comment="when the ticket was opened"),
        sa.Column("closed_at", TIMESTAMPTZ),
        *_audit_columns(),
        sa.UniqueConstraint("source", "external_id", name="incident_source_external_id_unique"),
        _one_of("source", ["alpha", "beta", "legacy"], "incident_source_valid"),
        _one_of("status", ["open", "in_progress", "resolved", "closed"], "incident_status_valid"),
        sa.CheckConstraint("priority BETWEEN 0 AND 4", name="incident_priority_valid"),
    )
    op.create_index("incident_assigned_team_id_idx", "incident", ["assigned_team_id"])

    op.create_table(
        "incident_ci",
        _id(),
        sa.Column("incident_id", sa.BigInteger, sa.ForeignKey("incident.id"), nullable=False),
        sa.Column(
            "ci_id",
            sa.BigInteger,
            sa.ForeignKey("ci.id"),
            comment="NULL when the host could not be resolved",
        ),
        sa.Column("host_raw", sa.Text, nullable=False),
        sa.Column("match_method", sa.Text, nullable=False),
        _created_at(),
        sa.UniqueConstraint("incident_id", "host_raw", name="incident_ci_unique"),
        _one_of(
            "match_method",
            ["exact", "alias", "normalized", "unresolved"],
            "incident_ci_match_method_valid",
        ),
        # A link has a CI exactly when it was resolved.
        sa.CheckConstraint(
            "(ci_id IS NULL) = (match_method = 'unresolved')",
            name="incident_ci_resolved_consistent",
        ),
    )
    op.create_index("incident_ci_ci_id_idx", "incident_ci", ["ci_id"])

    # --- Aliases ---------------------------------------------------------
    op.create_table(
        "alias",
        _id(),
        sa.Column("entity_type", sa.Text, nullable=False),
        sa.Column(
            "entity_id",
            sa.BigInteger,
            nullable=False,
            comment="id in the table named by entity_type (not a real foreign key)",
        ),
        sa.Column("alias", sa.Text, nullable=False),
        sa.Column("origin", sa.Text, nullable=False),
        *_audit_columns(),
        sa.UniqueConstraint("entity_type", "alias", name="alias_entity_type_alias_unique"),
        _one_of("entity_type", ["ci", "service", "team", "environment"], "alias_entity_type_valid"),
        _one_of("origin", ["cmdb", "inferred", "manual"], "alias_origin_valid"),
    )
    op.create_index("alias_entity_idx", "alias", ["entity_type", "entity_id"])


def downgrade() -> None:
    for table in (
        "alias",
        "incident_ci",
        "incident",
        "ci_dependency",
        "ci",
        "team",
        "service",
        "environment",
        "raw_record",
        "upload",
    ):
        op.drop_table(table)
