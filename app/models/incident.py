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


# One way to look a ticket's host up: the CI attribute and the value to match.
type HostLookup = tuple[MatchKey, str]


class MatchMethod(StrEnum):
    """How an incident's host was matched to a CI."""

    EXACT = "exact"  # the host as written, ignoring case
    NORMALIZED = "normalized"  # a normalized form of the host (e.g. legacy "DB01")
    ALIAS = "alias"
    UNRESOLVED = "unresolved"  # no CI found (yet)


@dataclass(frozen=True)
class Incident:
    """A ticket from any source, mapped to the internal model.

    Related entities are referenced the way tickets refer to them (the team by
    name, CIs by host), not by database id: the repository resolves them when
    the incident is stored.
    """

    source: SourceSystem
    external_id: str  # the source's ticket id, e.g. INC-1001
    title: str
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
    hosts: tuple[str, ...] = ()  # affected CIs as the ticket wrote them, once each


@dataclass(frozen=True)
class IncidentText:
    """What the similarity search embeds for a stored incident."""

    id: int
    title: str
    description: str | None
    hosts: tuple[str, ...]  # its hosts as the ticket wrote them, to mask
