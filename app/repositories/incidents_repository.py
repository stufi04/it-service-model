"""Incidents from every ticket source. The connection must be tenant-scoped
(tenant_transaction). An incident is identified by (source, external_id)."""

from sqlalchemy import Connection, text

from app.models.incident import Incident, IncidentFields, IncidentStatus, Priority
from app.models.upload import SourceSystem

_FIELDS = (
    "source, external_id, title, description, closing_note, status, status_raw, priority, "
    "priority_raw, assigned_team_id, channel, opened_at, closed_at, raw_record_id"
)
_COLUMNS = f"id, {_FIELDS}, created_at, updated_at, deleted_at"


def find_by_external_id(
    connection: Connection, source: SourceSystem, external_id: str
) -> Incident | None:
    query = text(
        f"SELECT {_COLUMNS} FROM incident WHERE source = :source AND external_id = :external_id"
    )
    row = (
        connection.execute(query, {"source": source, "external_id": external_id})
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    status = IncidentStatus(row["status"]) if row["status"] is not None else None
    priority = Priority(row["priority"]) if row["priority"] is not None else None
    return Incident(
        **{**row, "source": SourceSystem(row["source"]), "status": status, "priority": priority}
    )


def insert_incident(connection: Connection, fields: IncidentFields) -> int:
    values = ", ".join(f":{name.strip()}" for name in _FIELDS.split(","))
    query = text(f"INSERT INTO incident ({_FIELDS}) VALUES ({values}) RETURNING id")
    return connection.execute(query, vars(fields)).scalar_one()


def update_incident(connection: Connection, incident_id: int, fields: IncidentFields) -> None:
    assignments = ", ".join(f"{name.strip()} = :{name.strip()}" for name in _FIELDS.split(","))
    query = text(f"UPDATE incident SET {assignments}, updated_at = now() WHERE id = :id")
    connection.execute(query, {**vars(fields), "id": incident_id})
