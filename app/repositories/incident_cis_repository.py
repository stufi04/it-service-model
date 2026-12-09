"""Which CIs an incident affects. The connection must be tenant-scoped
(tenant_transaction).

host_raw keeps the host as the ticket wrote it. host_lookup is the value it
was matched by, against the CI attribute named by match_key (name or fqdn):
the host itself, or a normalized form of it (legacy "DB01" -> srv-db01). The
link is 'exact' when the two are equal ignoring case, else 'normalized'.
ci_id is NULL (match_method 'unresolved') while no CI matches.
"""

from sqlalchemy import Connection, text

from app.models.incident import HostLookup, MatchKey, MatchMethod

# The method a match gets: exact if the host as written matched.
_METHOD = "CASE WHEN lower(host_raw) = lower(host_lookup) THEN :exact ELSE :normalized END"


def replace_for_incident(
    connection: Connection, incident_id: int, hosts: list[tuple[str, list[HostLookup]]]
) -> list[str]:
    """Make the incident's CI links exactly these hosts. Each host comes with
    the lookups to try, in order; the first one that finds a CI links it.
    Returns the hosts that matched no CI (stored with their last lookup)."""
    connection.execute(
        text("DELETE FROM incident_ci WHERE incident_id = :incident_id"),
        {"incident_id": incident_id},
    )
    unresolved = []
    for host, lookups in hosts:
        found = None
        for key, value in lookups:
            found = _find_ci(connection, key, value)
            if found is not None:
                break
        # Matched: the lookup that found the CI. Unresolved: the last (most
        # normalized) one, so a later CMDB upload can still link it.
        key, value = lookups[-1] if found is None else (key, value)
        connection.execute(
            text(
                "INSERT INTO incident_ci "
                "(incident_id, ci_id, host_raw, host_lookup, match_key, match_method) "
                "VALUES (:incident_id, :ci_id, :host_raw, :host_lookup, :match_key, "
                "CASE WHEN CAST(:ci_id AS bigint) IS NULL THEN :unresolved "
                "WHEN lower(:host_raw) = lower(:host_lookup) THEN :exact ELSE :normalized END)"
            ),
            {
                "incident_id": incident_id,
                "ci_id": found,
                "host_raw": host,
                "host_lookup": value,
                "match_key": key,
                "exact": MatchMethod.EXACT,
                "normalized": MatchMethod.NORMALIZED,
                "unresolved": MatchMethod.UNRESOLVED,
            },
        )
        if found is None:
            unresolved.append(host)
    return unresolved


def resolve_unresolved(connection: Connection) -> None:
    """Link incidents whose CI now exists (e.g. the CMDB was uploaded later),
    each by its own lookup value and key."""
    for key in MatchKey:
        # The column name comes from the MatchKey enum, never from input.
        connection.execute(
            text(
                f"UPDATE incident_ci l SET ci_id = ci.id, match_method = {_METHOD} FROM ci "
                "WHERE l.ci_id IS NULL AND l.match_key = :key "
                f"AND lower(ci.{key.value}) = lower(l.host_lookup)"
            ),
            {"exact": MatchMethod.EXACT, "normalized": MatchMethod.NORMALIZED, "key": key},
        )


def _find_ci(connection: Connection, key: MatchKey, value: str) -> int | None:
    column = MatchKey(key).value  # from the enum, never from input
    query = text(f"SELECT id FROM ci WHERE lower({column}) = lower(:value)")
    return connection.execute(query, {"value": value}).scalar_one_or_none()
