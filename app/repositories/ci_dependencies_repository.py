"""Dependencies between CIs. The connection must be tenant-scoped (tenant_transaction).

depends_on_raw keeps the target as the CMDB wrote it; depends_on_ci_id is NULL
while no CI with that name (ignoring case) exists.
"""

from sqlalchemy import Connection, text


def replace_for_ci(connection: Connection, ci_id: int, targets: list[str]) -> None:
    """Make the CI's dependencies exactly these targets, linking the ones that exist."""
    connection.execute(text("DELETE FROM ci_dependency WHERE ci_id = :ci_id"), {"ci_id": ci_id})
    query = text(
        "INSERT INTO ci_dependency (ci_id, depends_on_raw, depends_on_ci_id) "
        "VALUES (:ci_id, :raw, (SELECT id FROM ci WHERE lower(name) = lower(:raw)))"
    )
    for target in targets:
        connection.execute(query, {"ci_id": ci_id, "raw": target})


def resolve_unknown_targets(connection: Connection) -> None:
    """Link dependencies whose target CI now exists (e.g. it came later in the file)."""
    connection.execute(
        text(
            "UPDATE ci_dependency d SET depends_on_ci_id = ci.id FROM ci "
            "WHERE d.depends_on_ci_id IS NULL AND lower(ci.name) = lower(d.depends_on_raw)"
        )
    )


def list_unresolved_for_upload(connection: Connection, upload_id: int) -> list[tuple[int, str]]:
    """(raw_record_id, target) for unresolved dependencies of CIs built from this upload."""
    query = text(
        "SELECT ci.raw_record_id, d.depends_on_raw FROM ci_dependency d "
        "JOIN ci ON ci.id = d.ci_id "
        "JOIN raw_record r ON r.id = ci.raw_record_id "
        "WHERE d.depends_on_ci_id IS NULL AND r.upload_id = :upload_id "
        "ORDER BY r.row_number, d.id"
    )
    return [
        (raw_record_id, target)
        for raw_record_id, target in connection.execute(query, {"upload_id": upload_id})
    ]
