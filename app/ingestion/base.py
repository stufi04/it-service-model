from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy import Connection

from app.models.tenant import Tenant
from app.models.upload import RecordType, RowStatus, SourceSystem


class FileFormatError(Exception):
    """The file as a whole can't be read as this source, e.g. wrong encoding,
    invalid JSON or missing columns. Nothing from the file is stored."""


@dataclass(frozen=True)
class RowOutcome:
    """What happened to one row, with the reasons if it wasn't ok."""

    status: RowStatus
    reasons: tuple[str, ...] = ()

    @classmethod
    def ok(cls) -> "RowOutcome":
        return cls(RowStatus.OK)

    @classmethod
    def flagged(cls, *reasons: str) -> "RowOutcome":
        return cls(RowStatus.FLAGGED, reasons)

    @classmethod
    def rejected(cls, *reasons: str) -> "RowOutcome":
        return cls(RowStatus.REJECTED, reasons)

    @property
    def reason(self) -> str | None:
        return "; ".join(self.reasons) or None


@dataclass(frozen=True)
class IngestionContext:
    """Passed to mappers while a file is processed.

    The connection is inside a transaction whose search_path is the tenant's
    schema, so mappers use unqualified table names and can only reach this
    tenant's data.
    """

    connection: Connection
    tenant: Tenant
    upload_id: int


class Mapper(ABC):
    """Turns one source system's export into service model rows.

    To support a new source (or a new export format of an existing one),
    implement this class and register it in registry.py.
    """

    source_system: ClassVar[SourceSystem]
    record_type: ClassVar[RecordType]

    @abstractmethod
    def read_rows(self, content: bytes) -> list[Any]:
        """Decode and parse the whole file into one value per record (usually a
        dict; a JSON source may contain anything, which process_row rejects).

        Each record is stored unchanged as a raw record, so it must be
        JSON-serializable. Raise FileFormatError if the file can't be used.
        """

    @abstractmethod
    def process_row(self, context: IngestionContext, raw_record_id: int, row: Any) -> RowOutcome:
        """Validate and normalize one row and upsert it into the service model."""

    def finalize(self, context: IngestionContext) -> None:  # noqa: B027 - optional hook
        """Optional step after all rows, e.g. resolving references between rows."""
