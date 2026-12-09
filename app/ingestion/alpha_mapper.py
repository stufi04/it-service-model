"""Alpha incident tool export (team_alpha_incidents.csv).

Tenants run differently configured alpha tools, so the same fields come under
different column names. The header decides which known format a file has.

Rules (agreed per data decision, see the README's data problems):
- The file is rejected if it isn't UTF-8 or its header matches no known
  format. Extra columns are ignored and column order doesn't matter.
- Values are trimmed. An incident is identified by its id; a known id is
  updated (its CI link replaced). The same id twice in one file rejects the
  later row.
- Rejected rows: wrong number of values; missing id, summary or host.
- Times are local to the tenant's timezone. A missing, unreadable or
  non-existent (DST gap) time is stored as NULL and flagged; an ambiguous one
  (DST fall-back) takes the earlier reading and is flagged.
- Priority P1..P4 (our internal scale) and the four known statuses are mapped; anything
  else (including P0) is stored as NULL, the raw value kept, and flagged.
- Also flagged: a missing priority, status or team; a host that isn't in the
  CMDB (linked automatically once it is); resolved before opened; a resolved
  or closed incident without a resolved time, or an open one with it.
- The service column isn't stored (the CI's service is the reference).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.ingestion.base import FileFormatError, IngestionContext, Mapper, RowOutcome
from app.ingestion.csv_utils import read_csv, width_problem
from app.models.ci import NamedEntity
from app.models.incident import IncidentFields, IncidentStatus, Priority
from app.models.upload import RecordType, SourceSystem
from app.repositories import (
    cis_repository,
    incident_cis_repository,
    incidents_repository,
    named_entities_repository,
    raw_records_repository,
)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class AlphaFormat:
    """Column names of one alpha export format, per field."""

    name: str
    id: str
    opened_at: str
    priority: str
    status: str
    host: str
    service: str
    summary: str
    resolution: str
    team: str
    resolved_at: str
    channel: str | None = None

    @property
    def columns(self) -> list[str]:
        return [column for column in vars(self).values() if column and column != self.name]


FORMATS = (
    AlphaFormat(
        name="alpha (incident_id, opened_at, ...)",
        id="incident_id",
        opened_at="opened_at",
        priority="priority",
        status="status",
        host="host",
        service="service",
        summary="summary",
        resolution="resolution",
        team="assignment_group",
        resolved_at="resolved_at",
    ),
    AlphaFormat(
        name="alpha (number, created, ...)",
        id="number",
        opened_at="created",
        priority="prio",
        status="state",
        host="ci",
        service="business_service",
        summary="short_description",
        resolution="close_notes",
        team="group",
        resolved_at="closed",
        channel="channel",
    ),
)

PRIORITIES = {priority.value: priority for priority in Priority}  # alpha uses our labels
STATUSES = {
    "open": IncidentStatus.OPEN,
    "in progress": IncidentStatus.IN_PROGRESS,
    "resolved": IncidentStatus.RESOLVED,
    "closed": IncidentStatus.CLOSED,
}
_DONE = {IncidentStatus.RESOLVED, IncidentStatus.CLOSED}


def detect_format(columns: list[str] | set[str]) -> AlphaFormat | None:
    """The first known format whose columns are all present."""
    present = set(columns)
    return next((f for f in FORMATS if set(f.columns) <= present), None)


def parse_local_time(value: str, timezone: ZoneInfo) -> tuple[datetime | None, str | None]:
    """(time, problem) for a local `YYYY-MM-DD HH:MM:SS` in the given timezone.

    Unreadable or non-existent (skipped by a DST change) -> (None, problem).
    Ambiguous (repeated by a DST change) -> (earlier reading, problem).
    """
    try:
        naive = datetime.strptime(value, TIME_FORMAT)
    except ValueError:
        return None, "is not a valid time (expected YYYY-MM-DD HH:MM:SS)"
    earlier = naive.replace(tzinfo=timezone, fold=0)
    if earlier.astimezone(UTC).astimezone(timezone).replace(tzinfo=None) != naive:
        return None, f"doesn't exist in {timezone.key} (skipped by a DST change)"
    if earlier.utcoffset() != naive.replace(tzinfo=timezone, fold=1).utcoffset():
        return earlier, (
            f"is ambiguous in {timezone.key} (repeated by a DST change), read as the earlier time"
        )
    return earlier, None


class AlphaMapper(Mapper):
    source_system = SourceSystem.ALPHA
    record_type = RecordType.INCIDENT

    def read_rows(self, content: bytes) -> list[dict[str, Any]]:
        header, rows = read_csv(content)
        if detect_format(header) is None:
            expected = " or ".join(f"[{', '.join(f.columns)}]" for f in FORMATS)
            raise FileFormatError(f"Header matches no known alpha format; expected {expected}")
        return rows  # stored as received; the format is detected again per row

    def process_row(
        self, context: IngestionContext, raw_record_id: int, row: dict[str, Any]
    ) -> RowOutcome:
        connection = context.connection

        if problem := width_problem(row):
            return RowOutcome.rejected(problem)

        fmt = detect_format(row.keys())
        if fmt is None:  # read_rows checked the header, so this can't happen
            return RowOutcome.rejected("row matches no known alpha format")

        def value(column: str | None) -> str:
            return (row.get(column) or "").strip() if column else ""

        external_id, summary, host = value(fmt.id), value(fmt.summary), value(fmt.host)
        missing_required = [
            column
            for column, given in ((fmt.id, external_id), (fmt.summary, summary), (fmt.host, host))
            if not given
        ]
        if missing_required:
            return RowOutcome.rejected(f"missing {', '.join(missing_required)}")

        existing = incidents_repository.find_by_external_id(
            connection, SourceSystem.ALPHA, external_id
        )
        if existing is not None:
            upload_id, row_number = raw_records_repository.get_position(
                connection, existing.raw_record_id
            )
            if upload_id == context.upload_id:
                return RowOutcome.rejected(f"duplicate of row {row_number} ({external_id})")

        flags: list[str] = []
        missing_optional = [
            column
            for column in (fmt.opened_at, fmt.priority, fmt.status, fmt.team)
            if not value(column)
        ]
        if missing_optional:
            flags.append(f"missing {', '.join(missing_optional)}")

        timezone = context.tenant.timezone
        times: dict[str, datetime | None] = {}
        for column in (fmt.opened_at, fmt.resolved_at):
            raw = value(column)
            times[column], problem = parse_local_time(raw, timezone) if raw else (None, None)
            if problem:
                flags.append(f"{column} {raw} {problem}")
        opened_at, closed_at = times[fmt.opened_at], times[fmt.resolved_at]

        priority_raw = value(fmt.priority)
        priority = PRIORITIES.get(priority_raw.upper())
        if priority_raw and priority is None:
            flags.append(f"{fmt.priority} {priority_raw} is not one of P1..P4")

        status_raw = value(fmt.status)
        status = STATUSES.get(" ".join(status_raw.lower().split()))
        if status_raw and status is None:
            flags.append(f"unknown {fmt.status} '{status_raw}'")

        if opened_at and closed_at and closed_at < opened_at:
            flags.append(f"{fmt.resolved_at} is before {fmt.opened_at}")
        if status in _DONE and not value(fmt.resolved_at):
            flags.append(f"{fmt.status} {status_raw} but no {fmt.resolved_at}")
        if status is not None and status not in _DONE and value(fmt.resolved_at):
            flags.append(f"{fmt.status} {status_raw} but {fmt.resolved_at} is set")

        team = value(fmt.team)
        fields = IncidentFields(
            source=SourceSystem.ALPHA,
            external_id=external_id,
            title=summary,
            description=None,  # alpha has only a summary
            closing_note=value(fmt.resolution) or None,
            status=status,
            status_raw=status_raw or None,
            priority=priority,
            priority_raw=priority_raw or None,
            assigned_team_id=named_entities_repository.get_or_create_id(
                connection, NamedEntity.TEAM, team
            )
            if team
            else None,
            channel=value(fmt.channel) or None,
            opened_at=opened_at,
            closed_at=closed_at,
            raw_record_id=raw_record_id,
        )
        if existing is None:
            incident_id = incidents_repository.insert_incident(connection, fields)
        else:
            incident_id = existing.id
            incidents_repository.update_incident(connection, existing.id, fields)

        if cis_repository.find_by_name(connection, host) is None:
            flags.append(f"{fmt.host} {host} is not in the CMDB")
        incident_cis_repository.replace_for_incident(connection, incident_id, [host])

        return RowOutcome.flagged(*flags) if flags else RowOutcome.ok()
