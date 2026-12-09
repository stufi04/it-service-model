"""How hosts are written in tickets, and the CI name they most likely mean.

Used to link legacy tickets to CIs (legacy_mapper) and to mask host names in
text before it is embedded (app/similarity).
"""

import re

from app.models.incident import HostLookup, MatchKey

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
# The words those prefixes are made of (srv, db, app, web, ...).
_WORDS = "|".join(sorted({w for p in HOST_PREFIXES.values() for w in p.split("-")}, key=len)[::-1])

# A host written in that style inside free text ("DB01", "srv db10", "Srv-07").
# normalize_host decides whether a match really is one.
HOST_IN_TEXT = re.compile(
    rf"(?<![\w.-])(?:{_WORDS})(?:[-_ ]?(?:{_WORDS}))?[-_ ]?\d+(?![\w.-])", re.IGNORECASE
)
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


def host_lookups(host: str) -> list[HostLookup]:
    """How to find the CI a free-form host refers to, tried in order: by name,
    then by FQDN, as written; then by the normalized name. Used for legacy
    tickets and for the host given to the similarity search."""
    lookups: list[HostLookup] = [(MatchKey.NAME, host)]
    if "." in host:
        lookups.append((MatchKey.FQDN, host))
    normalized = normalize_host(host)
    if normalized is not None and normalized != host.lower():
        lookups.append((MatchKey.NAME, normalized))
    return lookups
