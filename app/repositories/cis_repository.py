"""Configuration items. The connection must be tenant-scoped (tenant_transaction).

Names and FQDNs are matched ignoring case; external_id (the CMDB's ci_id) exactly.
"""

from sqlalchemy import Connection, RowMapping, text

from app.models.ci import Ci, CiFields

_COLUMNS = (
    "id, external_id, name, fqdn, type, env_id, service_id, team_id, raw_record_id, "
    "created_at, updated_at, deleted_at"
)


def _to_ci(row: RowMapping) -> Ci:
    return Ci(**row)


def _find_one(connection: Connection, where: str, value: str) -> Ci | None:
    query = text(f"SELECT {_COLUMNS} FROM ci WHERE {where}")
    row = connection.execute(query, {"value": value}).mappings().one_or_none()
    return _to_ci(row) if row is not None else None


def find_by_name(connection: Connection, name: str) -> Ci | None:
    return _find_one(connection, "lower(name) = lower(:value)", name)


def find_by_fqdn(connection: Connection, fqdn: str) -> Ci | None:
    return _find_one(connection, "lower(fqdn) = lower(:value)", fqdn)


def find_by_external_id(connection: Connection, external_id: str) -> Ci | None:
    return _find_one(connection, "external_id = :value", external_id)


def insert_ci(connection: Connection, fields: CiFields) -> int:
    query = text(
        "INSERT INTO ci (external_id, name, fqdn, type, env_id, service_id, team_id, "
        "raw_record_id) VALUES (:external_id, :name, :fqdn, :type, :env_id, :service_id, "
        ":team_id, :raw_record_id) RETURNING id"
    )
    return connection.execute(query, vars(fields)).scalar_one()


def update_ci(connection: Connection, ci_id: int, fields: CiFields) -> None:
    query = text(
        "UPDATE ci SET external_id = :external_id, name = :name, fqdn = :fqdn, type = :type, "
        "env_id = :env_id, service_id = :service_id, team_id = :team_id, "
        "raw_record_id = :raw_record_id, updated_at = now() WHERE id = :id"
    )
    connection.execute(query, {**vars(fields), "id": ci_id})


def list_host_names(connection: Connection) -> list[str]:
    """Every CI name and FQDN: the ways a ticket can name a host."""
    query = text("SELECT name FROM ci UNION SELECT fqdn FROM ci WHERE fqdn IS NOT NULL")
    return list(connection.execute(query).scalars())
