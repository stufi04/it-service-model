"""Legacy helpdesk export (legacy_helpdesk_export.csv): a German, ;-separated
Windows-1252 CSV with Ticket-Nr, Datum, Rechner, Beschreibung, Status, Prio
(and an unused Bemerkung).

Rules (agreed per data decision, see the README's data problems; the rules
shared by all ticket sources are in incident_mapper.py):
- The file must be Windows-1252. A file that is valid UTF-8 with non-ASCII
  characters is rejected rather than misread. A missing column (other than
  Bemerkung, which is ignored) rejects the file.
- Rejected rows: wrong number of values; missing Ticket-Nr; nothing left of
  Beschreibung once the "Störung:" prefix and "(siehe INC-...)" are removed.
- title = Beschreibung without that prefix and reference. description = the
  reference as written (e.g. "(siehe INC-1112)"), else empty: the rest of
  Beschreibung would only repeat the title.
- Datum is the opening time, local to the tenant (same rules as alpha). There
  is no resolution time, so the checks that need one don't apply.
- Status offen / in Bearbeitung / gelöst / geschlossen -> open / in_progress /
  resolved / closed; Prio kritisch / hoch / mittel / niedrig -> P1..P4.
  Anything else is stored as NULL with the raw value, and flagged.
- Rechner is matched to a CI by name or FQDN as written ('exact'), else by the
  normalization rule in normalize_host ('normalized'). An empty Rechner leaves
  the ticket without a CI link (flagged).
"""

import re
from typing import Any

from app.ingestion.base import FileFormatError, IngestionContext, RowOutcome
from app.ingestion.csv_utils import parse_csv, width_problem
from app.ingestion.incident_mapper import FieldLabels, IncidentMapper, ParsedIncident
from app.ingestion.times import parse_local_time
from app.models.incident import HostLookup, Incident, IncidentStatus, MatchKey, Priority
from app.models.upload import SourceSystem

ENCODING = "cp1252"
DELIMITER = ";"
COLUMNS = ("Ticket-Nr", "Datum", "Rechner", "Beschreibung", "Status", "Prio")
TIME_FORMAT = "%d.%m.%Y %H:%M"
TIME_FORMAT_TEXT = "DD.MM.YYYY HH:MM"

STATUSES = {
    "offen": IncidentStatus.OPEN,
    "in bearbeitung": IncidentStatus.IN_PROGRESS,
    "gelöst": IncidentStatus.RESOLVED,
    "geschlossen": IncidentStatus.CLOSED,
}
PRIORITIES = {
    "kritisch": Priority.P1,
    "hoch": Priority.P2,
    "mittel": Priority.P3,
    "niedrig": Priority.P4,
}
LABELS = FieldLabels(opened_at="Datum", closed_at=None, status="Status", host="Rechner")

_PREFIX = re.compile(r"^\s*störung\s*:\s*", re.IGNORECASE)
_REFERENCE = re.compile(r"\s*\(siehe [^)]*\)\s*$", re.IGNORECASE)

# Abbreviations used for CI name prefixes. Assumes today's naming, where e.g.
# "srv" only ever means a database server (see the README).
HOST_PREFIXES = {
    "srv": "srv-db",
    "db": "srv-db",
    "srvdb": "srv-db",
    "app": "app-web",
    "web": "app-web",
    "appweb": "app-web",
    "net": "net-sw",
    "sw": "net-sw",
    "netsw": "net-sw",
    "mq": "mq-broker",
    "broker": "mq-broker",
    "mqbroker": "mq-broker",
    "nas": "stor-nas",
    "stor": "stor-nas",
    "stornas": "stor-nas",
}
_HOST = re.compile(r"([a-z]+)[-_ ]?([a-z]*)[-_ ]?(\d+)")


def normalize_host(host: str) -> str | None:
    """The CI name a legacy host most likely means, e.g. "DB01", "Srv-01",
    "srv_db01" and "srv db01" -> "srv-db01". None if the host doesn't follow
    the pattern, or looks like an FQDN (those must match a CI's FQDN exactly)."""
    match = _HOST.fullmatch(host.strip().lower())
    if match is None:
        return None
    letters, digits = match.group(1) + match.group(2), match.group(3)
    prefix = HOST_PREFIXES.get(letters)
    return f"{prefix}{int(digits):02d}" if prefix else None


def decode(content: bytes) -> str:
    """Windows-1252 text. A UTF-8 file with non-ASCII characters would decode
    to garbage ("Ã¶" for "ö") without an error, so it is rejected instead."""
    if not content.isascii():
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            raise FileFormatError(
                "File looks like UTF-8; legacy exports are expected in Windows-1252"
            )
    try:
        return content.decode(ENCODING)
    except UnicodeDecodeError as error:
        raise FileFormatError(f"File is not valid Windows-1252: {error}") from None


class LegacyMapper(IncidentMapper):
    source_system = SourceSystem.LEGACY
    host_key = MatchKey.NAME

    def read_rows(self, content: bytes) -> list[dict[str, Any]]:
        header, rows = parse_csv(decode(content), DELIMITER)
        missing = [column for column in COLUMNS if column not in header]
        if missing:
            raise FileFormatError(f"Missing column(s): {', '.join(missing)}")
        return rows

    def lookups(self, host: str) -> list[HostLookup]:
        """By name, then by FQDN, as written; then by the normalized name."""
        lookups: list[HostLookup] = [(MatchKey.NAME, host)]
        if "." in host:
            lookups.append((MatchKey.FQDN, host))
        normalized = normalize_host(host)
        if normalized is not None and normalized != host.lower():
            lookups.append((MatchKey.NAME, normalized))
        return lookups

    def parse(self, context: IngestionContext, row: dict[str, Any]) -> ParsedIncident | RowOutcome:
        if problem := width_problem(row):
            return RowOutcome.rejected(problem)

        def value(column: str) -> str:
            return (row.get(column) or "").strip()

        external_id = value("Ticket-Nr")
        text = _PREFIX.sub("", value("Beschreibung"))
        reference = _REFERENCE.search(text)
        title = _REFERENCE.sub("", text).strip()
        missing_required = [
            column for column, given in (("Ticket-Nr", external_id), ("title", title)) if not given
        ]
        if missing_required:
            return RowOutcome.rejected(f"missing {', '.join(missing_required)}")

        flags: list[str] = []
        missing_optional = [c for c in ("Datum", "Rechner", "Status", "Prio") if not value(c)]
        if missing_optional:
            flags.append(f"missing {', '.join(missing_optional)}")

        opened_at, problem = (
            parse_local_time(value("Datum"), context.tenant.timezone, TIME_FORMAT, TIME_FORMAT_TEXT)
            if value("Datum")
            else (None, None)
        )
        if problem:
            flags.append(f"Datum {value('Datum')} {problem}")

        status_raw = value("Status")
        status = STATUSES.get(" ".join(status_raw.lower().split()))
        if status_raw and status is None:
            flags.append(f"unknown Status '{status_raw}'")

        priority_raw = value("Prio")
        priority = PRIORITIES.get(priority_raw.lower())
        if priority_raw and priority is None:
            flags.append(f"unknown Prio '{priority_raw}'")

        host = value("Rechner")
        incident = Incident(
            source=self.source_system,
            external_id=external_id,
            title=title,
            description=reference.group().strip() if reference else None,
            status=status,
            status_raw=status_raw or None,
            priority=priority,
            priority_raw=priority_raw or None,
            opened_at=opened_at,
            hosts=(host,) if host else (),
        )
        return ParsedIncident(
            incident=incident, labels=LABELS, closed_at_given=False, flags=tuple(flags)
        )
