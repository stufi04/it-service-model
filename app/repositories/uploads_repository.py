"""Upload records. The connection must be tenant-scoped (tenant_transaction)."""

from sqlalchemy import Connection, RowMapping, text

from app.models.upload import SourceSystem, Upload, UploadStatus

_COLUMNS = "id, source_system, filename, content_hash, status, error, created_at, completed_at"


def _to_upload(row: RowMapping) -> Upload:
    return Upload(
        **{
            **row,
            "source_system": SourceSystem(row["source_system"]),
            "status": UploadStatus(row["status"]),
        }
    )


def get_upload(connection: Connection, upload_id: int) -> Upload:
    query = text(f"SELECT {_COLUMNS} FROM upload WHERE id = :id")
    return _to_upload(connection.execute(query, {"id": upload_id}).mappings().one())


def find_upload_by_hash_for_update(connection: Connection, content_hash: str) -> Upload | None:
    """Look up an upload by content and lock it until the transaction ends."""
    query = text(f"SELECT {_COLUMNS} FROM upload WHERE content_hash = :hash FOR UPDATE")
    row = connection.execute(query, {"hash": content_hash}).mappings().one_or_none()
    return _to_upload(row) if row is not None else None


def insert_upload(
    connection: Connection,
    *,
    source_system: SourceSystem,
    filename: str,
    content_hash: str,
    status: UploadStatus,
) -> int:
    """Raises IntegrityError if an upload with this content_hash exists."""
    query = text(
        "INSERT INTO upload (source_system, filename, content_hash, status) "
        "VALUES (:source_system, :filename, :content_hash, :status) RETURNING id"
    )
    params = {
        "source_system": source_system,
        "filename": filename,
        "content_hash": content_hash,
        "status": status,
    }
    return connection.execute(query, params).scalar_one()


def restart_upload(
    connection: Connection, upload_id: int, *, source_system: SourceSystem, filename: str
) -> None:
    """Put a failed upload back into processing for a retry."""
    query = text(
        "UPDATE upload SET source_system = :source_system, filename = :filename, "
        "status = :status, error = NULL, completed_at = NULL WHERE id = :id"
    )
    params = {
        "source_system": source_system,
        "filename": filename,
        "status": UploadStatus.PROCESSING,
        "id": upload_id,
    }
    connection.execute(query, params)


def mark_completed(connection: Connection, upload_id: int) -> None:
    query = text("UPDATE upload SET status = :status, completed_at = now() WHERE id = :id")
    connection.execute(query, {"status": UploadStatus.COMPLETED, "id": upload_id})


def mark_failed(connection: Connection, upload_id: int, error: str) -> None:
    query = text("UPDATE upload SET status = :status, error = :error WHERE id = :id")
    connection.execute(query, {"status": UploadStatus.FAILED, "error": error, "id": upload_id})
