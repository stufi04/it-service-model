"""Reading CSV exports, shared by the CSV mappers."""

import csv
import io
from typing import Any

from app.ingestion.base import FileFormatError

# csv.DictReader puts values beyond the header under this key.
EXTRA_VALUES = "_extra_values"


def read_csv(content: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    """(header, rows) of a UTF-8 CSV file (a byte order mark is allowed)."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise FileFormatError(f"File is not valid UTF-8: {error}") from None
    return parse_csv(text)


def parse_csv(text: str, delimiter: str = ",") -> tuple[list[str], list[dict[str, Any]]]:
    """(header, rows) of decoded CSV text.

    Each row maps header -> value. A row with more values than the header keeps
    the extra ones under EXTRA_VALUES; a row with fewer has None for the rest.
    """
    reader = csv.DictReader(
        io.StringIO(text, newline=""), delimiter=delimiter, restkey=EXTRA_VALUES
    )
    try:
        header = list(reader.fieldnames or [])
        return header, list(reader)
    except csv.Error as error:
        raise FileFormatError(f"Invalid CSV: {error}") from None


def width_problem(row: dict[str, Any]) -> str | None:
    """A row with more or fewer values than the header has columns."""
    extra = row.get(EXTRA_VALUES) or []
    columns = len(row) - (1 if EXTRA_VALUES in row else 0)
    missing = sum(1 for key, value in row.items() if key != EXTRA_VALUES and value is None)
    if extra or missing:
        return f"row has {columns - missing + len(extra)} values, expected {columns}"
    return None
