"""Shared base for ticket sources (alpha, beta, legacy).

Each source only parses its own format into an Incident (the internal model),
plus the problems found while parsing. The rest is the same for every source
and lives here:

- the same id twice in one file rejects the later row;
- status and resolution time are checked against each other;
- the incident is stored: its team created if new, the incident inserted or
  updated, its CI links replaced;
- hosts matching no CI are flagged (they're linked automatically when a CMDB
  upload adds the CI);
- after all rows, the incidents the upload created or changed are embedded
  for the similarity search.
"""

from abc import abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from app.ingestion.base import IngestionContext, Mapper, RowOutcome
from app.models.ci import NamedEntity
from app.models.incident import HostLookup, Incident, IncidentStatus, MatchKey
from app.models.upload import RecordType
from app.repositories import (
    incident_cis_repository,
    incidents_repository,
    named_entities_repository,
)
from app.similarity.indexing import embed_upload_incidents

_DONE = {IncidentStatus.RESOLVED, IncidentStatus.CLOSED}


@dataclass(frozen=True)
class FieldLabels:
    """The source's own names for fields, so messages point at the file."""

    opened_at: str
    closed_at: str | None  # None: the source has no resolution time
    status: str
    host: str


@dataclass(frozen=True)
class ParsedIncident:
    """A parsed row: the incident, plus what the shared checks need to know
    about the file it came from."""

    incident: Incident
    labels: FieldLabels
    closed_at_given: bool  # the source had a resolution time, even if unreadable
    flags: tuple[str, ...] = ()  # problems found while parsing


class IncidentMapper(Mapper):
    record_type = RecordType.INCIDENT
    host_key: ClassVar[MatchKey]  # which CI attribute the source's hosts refer to

    def lookups(self, host: str) -> list[HostLookup]:
        """How to find the CI a host refers to, tried in order. By default the
        host as written, against the source's host_key."""
        return [(self.host_key, host)]

    @abstractmethod
    def parse(self, context: IngestionContext, row: Any) -> ParsedIncident | RowOutcome:
        """Map one row, or return a rejection. Must not touch the database."""

    def process_row(self, context: IngestionContext, raw_record_id: int, row: Any) -> RowOutcome:
        parsed = self.parse(context, row)
        if isinstance(parsed, RowOutcome):
            return parsed
        incident, connection = parsed.incident, context.connection

        source_row = incidents_repository.find_source_row(
            connection, incident.source, incident.external_id
        )
        if source_row is not None:
            upload_id, row_number = source_row
            if upload_id == context.upload_id:
                return RowOutcome.rejected(
                    f"duplicate of row {row_number} ({incident.external_id})"
                )

        flags = [*parsed.flags, *_consistency_flags(parsed)]

        team_id = (
            named_entities_repository.get_or_create_id(connection, NamedEntity.TEAM, incident.team)
            if incident.team
            else None
        )
        incident_id = incidents_repository.upsert_incident(
            connection, incident, team_id=team_id, raw_record_id=raw_record_id
        )
        unresolved = incident_cis_repository.replace_for_incident(
            connection, incident_id, [(host, self.lookups(host)) for host in incident.hosts]
        )
        flags.extend(f"{parsed.labels.host} {host} is not in the CMDB" for host in unresolved)

        return RowOutcome.flagged(*flags) if flags else RowOutcome.ok()

    def finalize(self, context: IngestionContext) -> None:
        embed_upload_incidents(context.connection, context.upload_id)


def _consistency_flags(parsed: ParsedIncident) -> list[str]:
    incident, labels, flags = parsed.incident, parsed.labels, []
    if labels.closed_at is None:  # the source has no resolution time
        return flags
    if incident.opened_at and incident.closed_at and incident.closed_at < incident.opened_at:
        flags.append(f"{labels.closed_at} is before {labels.opened_at}")
    if incident.status in _DONE and not parsed.closed_at_given:
        flags.append(f"{labels.status} {incident.status_raw} but no {labels.closed_at}")
    if incident.status is not None and incident.status not in _DONE and parsed.closed_at_given:
        flags.append(f"{labels.status} {incident.status_raw} but {labels.closed_at} is set")
    return flags
