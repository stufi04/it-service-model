"""Shared base for ticket sources (alpha, beta, legacy).

Each source only parses its own format into an IncidentDraft: the incident's
values already mapped to the internal model, plus the problems found while
parsing. Everything after that is the same for every source and lives here:

- the same id twice in one file rejects the later row;
- the assigned team is created if new;
- the incident is inserted, or updated if its (source, id) is known;
- its CI links are replaced, and hosts matching no CI are flagged (they're
  linked automatically when a CMDB upload adds the CI);
- status and resolution time are checked against each other.
"""

from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from app.ingestion.base import IngestionContext, Mapper, RowOutcome
from app.models.ci import NamedEntity
from app.models.incident import IncidentFields, IncidentStatus, MatchKey, Priority
from app.models.upload import RecordType
from app.repositories import (
    incident_cis_repository,
    incidents_repository,
    named_entities_repository,
    raw_records_repository,
)

_DONE = {IncidentStatus.RESOLVED, IncidentStatus.CLOSED}


@dataclass(frozen=True)
class FieldLabels:
    """The source's own names for fields, so messages point at the file."""

    opened_at: str
    closed_at: str
    status: str
    host: str


@dataclass(frozen=True)
class IncidentDraft:
    """One ticket parsed and mapped to the internal model, not yet stored."""

    external_id: str
    title: str
    labels: FieldLabels
    description: str | None = None
    closing_note: str | None = None
    status: IncidentStatus | None = None
    status_raw: str | None = None
    priority: Priority | None = None
    priority_raw: str | None = None
    team: str | None = None  # name of the assigned team
    channel: str | None = None
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    closed_at_given: bool = False  # the source had a resolution time, even if unreadable
    hosts: tuple[str, ...] = ()  # affected CIs as written, already de-duplicated
    flags: tuple[str, ...] = field(default=())  # problems found while parsing


class IncidentMapper(Mapper):
    record_type = RecordType.INCIDENT
    host_key: ClassVar[MatchKey]  # which CI attribute the source's hosts refer to

    @abstractmethod
    def parse(self, context: IngestionContext, row: Any) -> IncidentDraft | RowOutcome:
        """Map one row, or return a rejection. Must not touch the database."""

    def process_row(self, context: IngestionContext, raw_record_id: int, row: Any) -> RowOutcome:
        draft = self.parse(context, row)
        if isinstance(draft, RowOutcome):
            return draft
        connection = context.connection

        existing = incidents_repository.find_by_external_id(
            connection, self.source_system, draft.external_id
        )
        if existing is not None:
            upload_id, row_number = raw_records_repository.get_position(
                connection, existing.raw_record_id
            )
            if upload_id == context.upload_id:
                return RowOutcome.rejected(f"duplicate of row {row_number} ({draft.external_id})")

        flags = [*draft.flags, *_consistency_flags(draft)]

        fields = IncidentFields(
            source=self.source_system,
            external_id=draft.external_id,
            title=draft.title,
            description=draft.description,
            closing_note=draft.closing_note,
            status=draft.status,
            status_raw=draft.status_raw,
            priority=draft.priority,
            priority_raw=draft.priority_raw,
            assigned_team_id=named_entities_repository.get_or_create_id(
                connection, NamedEntity.TEAM, draft.team
            )
            if draft.team
            else None,
            channel=draft.channel,
            opened_at=draft.opened_at,
            closed_at=draft.closed_at,
            raw_record_id=raw_record_id,
        )
        if existing is None:
            incident_id = incidents_repository.insert_incident(connection, fields)
        else:
            incident_id = existing.id
            incidents_repository.update_incident(connection, existing.id, fields)

        unresolved = incident_cis_repository.replace_for_incident(
            connection, incident_id, list(draft.hosts), self.host_key
        )
        flags.extend(f"{draft.labels.host} {host} is not in the CMDB" for host in unresolved)

        return RowOutcome.flagged(*flags) if flags else RowOutcome.ok()


def _consistency_flags(draft: IncidentDraft) -> list[str]:
    labels, flags = draft.labels, []
    if draft.opened_at and draft.closed_at and draft.closed_at < draft.opened_at:
        flags.append(f"{labels.closed_at} is before {labels.opened_at}")
    if draft.status in _DONE and not draft.closed_at_given:
        flags.append(f"{labels.status} {draft.status_raw} but no {labels.closed_at}")
    if draft.status is not None and draft.status not in _DONE and draft.closed_at_given:
        flags.append(f"{labels.status} {draft.status_raw} but {labels.closed_at} is set")
    return flags
