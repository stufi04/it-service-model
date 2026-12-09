"""The text an incident is embedded from.

Host names are replaced by <host>: "High CPU on srv-db12" and "High CPU on
app-web03" describe the same problem, and the host is used as a separate
signal. Service names stay, since they carry meaning ("Login failures on Data
Warehouse").
"""

import hashlib
import re

from app.ingestion.hosts import HOST_IN_TEXT, normalize_host

HOST_PLACEHOLDER = "<host>"


def incident_text(title: str, description: str | None) -> str:
    """Title and description, the parts that describe the problem."""
    return f"{title}\n{description}" if description else title


def mask_hosts(text: str, hosts: list[str] | tuple[str, ...]) -> str:
    """Replace the given hosts (whole words, ignoring case), and anything that
    looks like a legacy host name, with <host>."""
    names = sorted({host.strip() for host in hosts if host and host.strip()}, key=len, reverse=True)
    if names:
        alternatives = "|".join(re.escape(name) for name in names)
        pattern = re.compile(rf"(?<![\w.-])(?:{alternatives})(?![\w.-])", re.IGNORECASE)
        text = pattern.sub(HOST_PLACEHOLDER, text)
    return HOST_IN_TEXT.sub(
        lambda match: HOST_PLACEHOLDER if normalize_host(match.group()) else match.group(), text
    )


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
