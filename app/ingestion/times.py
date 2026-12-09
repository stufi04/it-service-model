"""Reading local timestamps, shared by sources that write times without a zone."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def parse_local_time(
    value: str, timezone: ZoneInfo, time_format: str, expected: str
) -> tuple[datetime | None, str | None]:
    """(time, problem) for a local time in the given timezone and strptime format.
    `expected` describes the format in messages, e.g. "YYYY-MM-DD HH:MM:SS".

    Unreadable or non-existent (skipped by a DST change) -> (None, problem).
    Ambiguous (repeated by a DST change) -> (earlier reading, problem).
    """
    try:
        naive = datetime.strptime(value, time_format)
    except ValueError:
        return None, f"is not a valid time (expected {expected})"
    earlier = naive.replace(tzinfo=timezone, fold=0)
    if earlier.astimezone(UTC).astimezone(timezone).replace(tzinfo=None) != naive:
        return None, f"doesn't exist in {timezone.key} (skipped by a DST change)"
    if earlier.utcoffset() != naive.replace(tzinfo=timezone, fold=1).utcoffset():
        return earlier, (
            f"is ambiguous in {timezone.key} (repeated by a DST change), read as the earlier time"
        )
    return earlier, None
