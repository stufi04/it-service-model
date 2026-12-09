"""Incidents (tickets from any source) and the CIs they affect."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.models.upload import SourceSystem


class IncidentStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Priority(StrEnum):
    """Internal priority scale, P1 (highest) to P4. Sources map onto it."""

    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class MatchKey(StrEnum):
    """Which CI attribute a ticket's host refers to. The value is the ci column."""

    NAME = "name"
    FQDN = "fqdn"


class MatchMethod(StrEnum):
    """How an incident's host was matched to a CI."""

    EXACT = "exact"  # the CI's name, ignoring case
    ALIAS = "alias"
    NORMALIZED = "normalized"
    UNRESOLVED = "unresolved"  # no CI found (yet)


@dataclass(frozen=True)
class IncidentFields:
    """The values an upload sets on an incident (new or existing)."""

    source: SourceSystem
    external_id: str  # the source's ticket id, e.g. INC-1001
    title: str
    description: str | None
    closing_note: str | None
    status: IncidentStatus | None
    status_raw: str | None
    priority: Priority | None
    priority_raw: str | None
    assigned_team_id: int | None
    channel: str | None
    opened_at: datetime | None
    closed_at: datetime | None
    raw_record_id: int  # the row it was last built from


@dataclass(frozen=True)
class Incident(IncidentFields):
    id: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
