"""Raw records: every row of every file, stored as received.
The connection must be tenant-scoped (tenant_transaction)."""

import json
from typing import Any

from sqlalchemy import Connection, text

from app.models.upload import RecordType, RowCounts, RowIssue, RowStatus


def insert_raw_record(
    connection: Connection,
    *,
    record_type: RecordType,
    upload_id: int,
    row_number: int,
    payload: dict[str, Any],
) -> int:
    query = text(
        "INSERT INTO raw_record (type, upload_id, row_number, payload, status) "
        "VALUES (:type, :upload_id, :row_number, CAST(:payload AS jsonb), :status) "
        "RETURNING id"
    )
    params = {
        "type": record_type,
        "upload_id": upload_id,
        "row_number": row_number,
        "payload": json.dumps(payload),
        "status": RowStatus.OK,
    }
    return connection.execute(query, params).scalar_one()


def set_outcome(
    connection: Connection, raw_record_id: int, status: RowStatus, reason: str | None
) -> None:
    query = text("UPDATE raw_record SET status = :status, reason = :reason WHERE id = :id")
    connection.execute(query, {"status": status, "reason": reason, "id": raw_record_id})


def count_by_status(connection: Connection, upload_id: int) -> RowCounts:
    query = text(
        "SELECT status, count(*) FROM raw_record WHERE upload_id = :upload_id GROUP BY status"
    )
    counts = {
        RowStatus(status): count
        for status, count in connection.execute(query, {"upload_id": upload_id})
    }
    return RowCounts(
        ok=counts.get(RowStatus.OK, 0),
        flagged=counts.get(RowStatus.FLAGGED, 0),
        rejected=counts.get(RowStatus.REJECTED, 0),
    )


def list_issues(connection: Connection, upload_id: int) -> list[RowIssue]:
    """Rows that were flagged or rejected, in file order."""
    query = text(
        "SELECT row_number, status, reason FROM raw_record "
        "WHERE upload_id = :upload_id AND status <> :ok ORDER BY row_number"
    )
    rows = connection.execute(query, {"upload_id": upload_id, "ok": RowStatus.OK})
    return [
        RowIssue(row_number=row_number, status=RowStatus(status), reason=reason)
        for row_number, status, reason in rows
    ]
