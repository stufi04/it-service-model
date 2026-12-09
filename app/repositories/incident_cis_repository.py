"""Which CIs an incident affects. The connection must be tenant-scoped
(tenant_transaction).

host_raw keeps the host as the ticket wrote it; ci_id is NULL (match_method
'unresolved') while no CI with that name (ignoring case) exists.
"""

from sqlalchemy import Connection, text

from app.models.incident import MatchMethod


def replace_for_incident(connection: Connection, incident_id: int, hosts: list[str]) -> None:
    """Make the incident's CI links exactly these hosts, linking the ones that exist."""
    connection.execute(
        text("DELETE FROM incident_ci WHERE incident_id = :incident_id"),
        {"incident_id": incident_id},
    )
    query = text(
        "WITH target AS (SELECT (SELECT id FROM ci WHERE lower(name) = lower(:host)) AS ci_id) "
        "INSERT INTO incident_ci (incident_id, ci_id, host_raw, match_method) "
        "SELECT :incident_id, ci_id, :host, "
        "CASE WHEN ci_id IS NULL THEN :unresolved ELSE :exact END FROM target"
    )
    for host in hosts:
        connection.execute(
            query,
            {
                "incident_id": incident_id,
                "host": host,
                "exact": MatchMethod.EXACT,
                "unresolved": MatchMethod.UNRESOLVED,
            },
        )


def resolve_unresolved(connection: Connection) -> None:
    """Link incidents whose host CI now exists (e.g. the CMDB was uploaded later)."""
    connection.execute(
        text(
            "UPDATE incident_ci l SET ci_id = ci.id, match_method = :exact FROM ci "
            "WHERE l.ci_id IS NULL AND lower(ci.name) = lower(l.host_raw)"
        ),
        {"exact": MatchMethod.EXACT},
    )
