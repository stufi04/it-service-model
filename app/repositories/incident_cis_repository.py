"""Which CIs an incident affects. The connection must be tenant-scoped
(tenant_transaction).

host_raw keeps the host as the ticket wrote it and match_key says which CI
attribute it refers to (name or fqdn). ci_id is NULL (match_method
'unresolved') while no CI with that value (ignoring case) exists.
"""

from sqlalchemy import Connection, text

from app.models.incident import MatchKey, MatchMethod


def replace_for_incident(
    connection: Connection, incident_id: int, hosts: list[str], match_key: MatchKey
) -> list[str]:
    """Make the incident's CI links exactly these hosts, linking the ones that
    exist. Returns the hosts that matched no CI."""
    connection.execute(
        text("DELETE FROM incident_ci WHERE incident_id = :incident_id"),
        {"incident_id": incident_id},
    )
    # The column name comes from the MatchKey enum, never from input.
    column = MatchKey(match_key).value
    query = text(
        "WITH target AS "
        f"(SELECT (SELECT id FROM ci WHERE lower({column}) = lower(:host)) AS ci_id) "
        "INSERT INTO incident_ci (incident_id, ci_id, host_raw, match_key, match_method) "
        "SELECT :incident_id, ci_id, :host, :match_key, "
        "CASE WHEN ci_id IS NULL THEN :unresolved ELSE :exact END FROM target "
        "RETURNING ci_id"
    )
    unresolved = []
    for host in hosts:
        ci_id = connection.execute(
            query,
            {
                "incident_id": incident_id,
                "host": host,
                "match_key": match_key,
                "exact": MatchMethod.EXACT,
                "unresolved": MatchMethod.UNRESOLVED,
            },
        ).scalar_one()
        if ci_id is None:
            unresolved.append(host)
    return unresolved


def resolve_unresolved(connection: Connection) -> None:
    """Link incidents whose CI now exists (e.g. the CMDB was uploaded later),
    each by its own match key."""
    for key in MatchKey:
        connection.execute(
            text(
                "UPDATE incident_ci l SET ci_id = ci.id, match_method = :exact FROM ci "
                f"WHERE l.ci_id IS NULL AND l.match_key = :key "
                f"AND lower(ci.{key.value}) = lower(l.host_raw)"
            ),
            {"exact": MatchMethod.EXACT, "key": key},
        )
