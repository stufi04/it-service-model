"""Incidents from every ticket source. The connection must be tenant-scoped
(tenant_transaction). An incident is identified by (source, external_id)."""

from sqlalchemy import Connection, text

from app.models.incident import Incident, IncidentText
from app.models.upload import SourceSystem

# The incident table's columns that an upload sets.
_COLUMNS = (
    "source",
    "external_id",
    "title",
    "description",
    "closing_note",
    "status",
    "status_raw",
    "priority",
    "priority_raw",
    "assigned_team_id",
    "channel",
    "opened_at",
    "closed_at",
    "raw_record_id",
)


def find_source_row(
    connection: Connection, source: SourceSystem, external_id: str
) -> tuple[int, int] | None:
    """(upload_id, row_number) of the row a stored incident was last built from."""
    query = text(
        "SELECT r.upload_id, r.row_number FROM incident i "
        "JOIN raw_record r ON r.id = i.raw_record_id "
        "WHERE i.source = :source AND i.external_id = :external_id"
    )
    row = connection.execute(query, {"source": source, "external_id": external_id}).one_or_none()
    return (row.upload_id, row.row_number) if row is not None else None


def upsert_incident(
    connection: Connection, incident: Incident, *, team_id: int | None, raw_record_id: int
) -> int:
    """Insert the incident, or update it if its (source, external_id) is known.
    Its team and CI links are stored separately. Returns the incident's id."""
    columns = ", ".join(_COLUMNS)
    values = ", ".join(f":{column}" for column in _COLUMNS)
    updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in _COLUMNS)
    query = text(
        f"INSERT INTO incident ({columns}) VALUES ({values}) "
        f"ON CONFLICT (source, external_id) DO UPDATE SET {updates}, updated_at = now() "
        "RETURNING id"
    )
    params = {**vars(incident), "assigned_team_id": team_id, "raw_record_id": raw_record_id}
    return connection.execute(query, params).scalar_one()


def find_texts_for_upload(connection: Connection, upload_id: int) -> list[IncidentText]:
    """The incidents last built from rows of this upload, with their hosts."""
    query = text(
        "SELECT i.id, i.title, i.description, "
        "COALESCE(array_agg(l.host_raw) FILTER (WHERE l.host_raw IS NOT NULL), '{}') AS hosts "
        "FROM incident i JOIN raw_record r ON r.id = i.raw_record_id "
        "LEFT JOIN incident_ci l ON l.incident_id = i.id "
        "WHERE r.upload_id = :upload_id GROUP BY i.id ORDER BY i.id"
    )
    rows = connection.execute(query, {"upload_id": upload_id}).mappings()
    return [IncidentText(**{**row, "hosts": tuple(row["hosts"])}) for row in rows]
