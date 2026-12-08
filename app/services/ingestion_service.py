"""Ingesting a file: the steps every upload goes through, whatever its source.

1. Pick the mapper for the source (none registered -> MapperNotAvailableError).
2. Hash the file. The same content already ingested returns the existing
   report instead of being processed again; a previously failed upload of the
   same content is retried using the same upload record.
3. In one transaction: the mapper parses the file, every row is stored as a
   raw record and then mapped, and the upload is marked completed. A bad row
   doesn't stop the file: it is recorded as flagged or rejected.
4. If the file as a whole can't be used, or something unexpected fails, all
   row work is rolled back and the upload is marked failed with the error.
"""

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.engine import tenant_transaction
from app.ingestion.base import FileFormatError, IngestionContext, Mapper, RowOutcome
from app.ingestion.registry import get_mapper
from app.models.tenant import Tenant
from app.models.upload import RowStatus, SourceSystem, UploadReport, UploadStatus
from app.repositories import raw_records_repository, uploads_repository


class UploadError(Exception):
    """Base class for uploads that can't be processed."""


class MapperNotAvailableError(UploadError):
    def __init__(self, source_system: SourceSystem) -> None:
        super().__init__(f"Ingestion for source '{source_system}' is not implemented yet")


class UploadConflictError(UploadError):
    """The same content is being processed, or was ingested as another source."""


class FileRejectedError(UploadError):
    def __init__(self, upload_id: int, error: str) -> None:
        super().__init__(error)
        self.upload_id = upload_id
        self.error = error


@dataclass(frozen=True)
class IngestionResult:
    report: UploadReport
    created: bool  # False when this exact file had already been ingested


def ingest_file(
    tenant: Tenant, source_system: SourceSystem, filename: str, content: bytes
) -> IngestionResult:
    mapper = get_mapper(source_system)
    if mapper is None:
        raise MapperNotAvailableError(source_system)

    content_hash = hashlib.sha256(content).hexdigest()

    with tenant_transaction(tenant.schema_name) as connection:
        upload_id, existing_report = _start_upload(
            connection, source_system, filename, content_hash
        )
        if existing_report is not None:
            return IngestionResult(existing_report, created=False)

    try:
        with tenant_transaction(tenant.schema_name) as connection:
            context = IngestionContext(connection=connection, tenant=tenant, upload_id=upload_id)
            for row_number, row in enumerate(mapper.read_rows(content), start=1):
                _ingest_row(context, mapper, row_number, row)
            mapper.finalize(context)
            uploads_repository.mark_completed(connection, upload_id)
            report = build_report(connection, upload_id)
    except FileFormatError as error:
        _mark_failed(tenant, upload_id, str(error))
        raise FileRejectedError(upload_id, str(error)) from error
    except Exception as error:
        _mark_failed(tenant, upload_id, f"Unexpected error: {type(error).__name__}")
        raise

    return IngestionResult(report, created=True)


def build_report(connection: Connection, upload_id: int) -> UploadReport:
    """The report for one upload. The connection must be tenant-scoped."""
    return UploadReport(
        upload=uploads_repository.get_upload(connection, upload_id),
        rows=raw_records_repository.count_by_status(connection, upload_id),
        issues=raw_records_repository.list_issues(connection, upload_id),
    )


def _start_upload(
    connection: Connection, source_system: SourceSystem, filename: str, content_hash: str
) -> tuple[int, UploadReport | None]:
    """Create (or reuse) the upload record and mark it as processing.

    Returns the upload id, plus its report if this content was already ingested.
    """
    existing = uploads_repository.find_upload_by_hash_for_update(connection, content_hash)

    if existing is None:
        try:
            upload_id = uploads_repository.insert_upload(
                connection,
                source_system=source_system,
                filename=filename,
                content_hash=content_hash,
                status=UploadStatus.PROCESSING,
            )
        except IntegrityError as error:
            # Another request inserted the same content at the same moment.
            raise UploadConflictError("This file is already being processed") from error
        return upload_id, None

    match existing.status:
        case UploadStatus.COMPLETED:
            if existing.source_system != source_system:
                raise UploadConflictError(
                    f"This file was already ingested as source '{existing.source_system}'"
                )
            return existing.id, build_report(connection, existing.id)
        case UploadStatus.RECEIVED | UploadStatus.PROCESSING:
            raise UploadConflictError("This file is already being processed")
        case UploadStatus.FAILED:
            # A previous attempt failed: retry it under the same upload record.
            uploads_repository.restart_upload(
                connection, existing.id, source_system=source_system, filename=filename
            )
            return existing.id, None


def _ingest_row(
    context: IngestionContext, mapper: Mapper, row_number: int, row: dict[str, Any]
) -> None:
    connection = context.connection
    raw_record_id = raw_records_repository.insert_raw_record(
        connection,
        record_type=mapper.record_type,
        upload_id=context.upload_id,
        row_number=row_number,
        payload=row,
    )

    # A savepoint per row: a rejected row, or one the database refuses (e.g. a
    # constraint violation), is undone on its own and the rest of the file
    # continues. Only its raw record remains.
    savepoint = connection.begin_nested()
    try:
        outcome = mapper.process_row(context, raw_record_id, row)
    except DBAPIError as error:
        savepoint.rollback()
        outcome = RowOutcome.rejected(f"database rejected the row: {_database_message(error)}")
    except BaseException:
        savepoint.rollback()
        raise
    else:
        if outcome.status == RowStatus.REJECTED:
            savepoint.rollback()
        else:
            savepoint.commit()

    if outcome.status != RowStatus.OK:
        raw_records_repository.set_outcome(
            connection, raw_record_id, outcome.status, outcome.reason
        )


def _database_message(error: DBAPIError) -> str:
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "message_primary", None) or type(error.orig).__name__


def _mark_failed(tenant: Tenant, upload_id: int, error: str) -> None:
    with tenant_transaction(tenant.schema_name) as connection:
        uploads_repository.mark_failed(connection, upload_id, error)
