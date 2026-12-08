"""Uploads, the raw records stored from them, and the ingestion report."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class SourceSystem(StrEnum):
    """The tool that exported a file."""

    CMDB = "cmdb"
    ALPHA = "alpha"
    BETA = "beta"
    LEGACY = "legacy"


class UploadStatus(StrEnum):
    RECEIVED = "received"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class RecordType(StrEnum):
    """What a raw record describes."""

    CI = "ci"
    INCIDENT = "incident"


class RowStatus(StrEnum):
    """What happened to one row of a file.

    ok:       mapped into the service model without issues
    flagged:  mapped, but with an issue worth reviewing (e.g. unresolved host)
    rejected: not mapped (e.g. impossible date); only the raw record is kept
    """

    OK = "ok"
    FLAGGED = "flagged"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Upload:
    """One file sent to the API and the state of its ingestion."""

    id: int
    source_system: SourceSystem
    filename: str
    content_hash: str
    status: UploadStatus
    error: str | None
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True)
class RowIssue:
    row_number: int
    status: RowStatus
    reason: str | None


@dataclass(frozen=True)
class RowCounts:
    ok: int = 0
    flagged: int = 0
    rejected: int = 0

    @property
    def total(self) -> int:
        return self.ok + self.flagged + self.rejected


@dataclass(frozen=True)
class UploadReport:
    upload: Upload
    rows: RowCounts
    issues: list[RowIssue]
