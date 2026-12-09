"""Beta tracker export (team_beta_tickets.json):
{"exportedAt": ..., "source": ..., "tickets": [{...}, ...]}.

Rules (agreed per data decision, see the README's data problems; the rules
shared by all ticket sources are in incident_mapper.py):
- The file is rejected if it isn't UTF-8 or JSON, or has no "tickets" list.
  Other top-level keys are ignored. Each ticket is one raw record.
- Rejected tickets: not a JSON object; missing ticketId or title.
- Values are never converted: a field of the wrong type is stored as NULL and
  flagged (e.g. "severity": "3").
- Times are epoch milliseconds (UTC). A date before 2000 or after the upload is
  kept but flagged as implausible.
- Severity 1..4 -> P1..P4 and 5 -> P4 (the lowest); anything else is NULL and
  flagged. States: new -> open, working -> in_progress, done -> resolved.
- Affected CIs are FQDNs, matched ignoring case. Entries without a ciName are
  skipped and a repeated CI is stored once, both flagged. A ticket without
  affected CIs is kept without links and flagged.
- Also flagged: a missing createdEpochMs, severity, state or team.
"""

import json
from datetime import UTC, datetime
from typing import Any

from app.ingestion.base import FileFormatError, IngestionContext, RowOutcome
from app.ingestion.incident_mapper import FieldLabels, IncidentMapper, ParsedIncident
from app.models.incident import Incident, IncidentStatus, MatchKey, Priority
from app.models.upload import SourceSystem

SEVERITIES = {1: Priority.P1, 2: Priority.P2, 3: Priority.P3, 4: Priority.P4, 5: Priority.P4}
STATES = {
    "new": IncidentStatus.OPEN,
    "working": IncidentStatus.IN_PROGRESS,
    "done": IncidentStatus.RESOLVED,
}
EARLIEST_PLAUSIBLE = datetime(2000, 1, 1, tzinfo=UTC)
LABELS = FieldLabels(
    opened_at="createdEpochMs", closed_at="resolvedEpochMs", status="state", host="ciName"
)


class BetaMapper(IncidentMapper):
    source_system = SourceSystem.BETA
    host_key = MatchKey.FQDN  # affected CIs are FQDNs

    def read_rows(self, content: bytes) -> list[Any]:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise FileFormatError(f"File is not valid UTF-8: {error}") from None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise FileFormatError(f"Invalid JSON: {error}") from None
        tickets = data.get("tickets") if isinstance(data, dict) else None
        if not isinstance(tickets, list):
            raise FileFormatError('Expected a JSON object with a "tickets" list')
        return tickets  # each stored as received, even if it isn't an object

    def parse(self, context: IngestionContext, row: Any) -> ParsedIncident | RowOutcome:
        if not isinstance(row, dict):
            return RowOutcome.rejected("ticket is not a JSON object")

        flags: list[str] = []
        fields = _Fields(row, flags)

        required = ("ticketId", "title")
        missing = [key for key in required if fields.absent(key)]
        reasons = [f"missing {', '.join(missing)}"] if missing else []
        reasons += [
            f"{key} {json.dumps(row[key])} is not text"
            for key in required
            if key not in missing and not isinstance(row[key], str)
        ]
        if reasons:
            return RowOutcome.rejected(*reasons)
        external_id, title = row["ticketId"].strip(), row["title"].strip()

        now = datetime.now(UTC)
        opened_at = fields.time("createdEpochMs", now)
        closed_at = fields.time("resolvedEpochMs", now)

        severity = fields.integer("severity")
        priority = SEVERITIES.get(severity) if severity is not None else None
        if severity is not None and priority is None:
            flags.append(f"severity {severity} is not one of 1..5")

        state = fields.text("state")
        status = STATES.get(" ".join(state.lower().split())) if state else None
        if state and status is None:
            flags.append(f"unknown state '{state}'")

        team = fields.text("team")
        description = fields.text("details")
        closing_note = fields.text("resolutionNote")
        hosts = _affected_hosts(row.get("affected"), flags)

        missing_optional = [
            key for key in ("createdEpochMs", "severity", "state", "team") if fields.absent(key)
        ]
        if missing_optional:
            flags.insert(0, f"missing {', '.join(missing_optional)}")

        incident = Incident(
            source=self.source_system,
            external_id=external_id,
            title=title,
            description=description,
            closing_note=closing_note,
            status=status,
            status_raw=state,
            priority=priority,
            priority_raw=str(severity) if severity is not None else None,
            team=team,
            opened_at=opened_at,
            closed_at=closed_at,
            hosts=tuple(hosts),
        )
        return ParsedIncident(
            incident=incident,
            labels=LABELS,
            closed_at_given=not fields.absent("resolvedEpochMs"),
            flags=tuple(flags),
        )


class _Fields:
    """Typed access to a ticket's fields; problems are added to flags."""

    def __init__(self, row: dict[str, Any], flags: list[str]) -> None:
        self.row, self.flags = row, flags

    def absent(self, key: str) -> bool:
        value = self.row.get(key)
        return value is None or (isinstance(value, str) and not value.strip())

    def _wrong_type(self, key: str, expected: str) -> None:
        self.flags.append(f"{key} {json.dumps(self.row[key])} is not {expected}")

    def text(self, key: str) -> str | None:
        if self.absent(key):
            return None
        value = self.row[key]
        if not isinstance(value, str):
            self._wrong_type(key, "text")
            return None
        return value.strip()

    def integer(self, key: str) -> int | None:
        if self.absent(key):
            return None
        value = self.row[key]
        if isinstance(value, bool) or not isinstance(value, int):
            self._wrong_type(key, "a whole number")
            return None
        return value

    def time(self, key: str, now: datetime) -> datetime | None:
        """Epoch milliseconds (UTC). Implausible dates are kept but flagged."""
        millis = self.integer(key)
        if millis is None:
            return None
        try:
            value = datetime.fromtimestamp(millis / 1000, UTC)
        except (OverflowError, OSError, ValueError):
            self.flags.append(f"{key} {millis} is not a valid time")
            return None
        if not EARLIEST_PLAUSIBLE <= value <= now:
            self.flags.append(
                f"{key} {millis} ({value:%Y-%m-%d %H:%M:%S} UTC) is implausible "
                "(before 2000 or after the upload)"
            )
        return value


def _affected_hosts(affected: Any, flags: list[str]) -> list[str]:
    """The affected CIs' names, once each (ignoring case)."""
    if affected is None:
        affected = []
    if not isinstance(affected, list):
        flags.append(f"affected {json.dumps(affected)} is not a list")
        affected = []
    hosts: list[str] = []
    seen: set[str] = set()
    for entry in affected:
        name = entry.get("ciName") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.strip():
            flags.append("affected entry without ciName (skipped)")
            continue
        name = name.strip()
        if name.lower() in seen:
            flags.append(f"affects {name} more than once (stored once)")
            continue
        seen.add(name.lower())
        hosts.append(name)
    if not hosts:
        flags.append("no affected CIs")
    return hosts
