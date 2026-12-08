from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel

from app.api.dependencies import get_tenant_or_404
from app.models.tenant import Tenant
from app.models.upload import RowStatus, SourceSystem, UploadReport, UploadStatus
from app.services.ingestion_service import (
    FileRejectedError,
    MapperNotAvailableError,
    UploadConflictError,
    ingest_file,
)

router = APIRouter(prefix="/tenants/{slug}", tags=["uploads"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class RowCountsOut(BaseModel):
    total: int
    ok: int
    flagged: int
    rejected: int


class RowIssueOut(BaseModel):
    row_number: int
    status: RowStatus
    reason: str | None


class UploadReportOut(BaseModel):
    upload_id: int
    source_system: SourceSystem
    filename: str
    status: UploadStatus
    error: str | None
    created_at: datetime
    completed_at: datetime | None
    rows: RowCountsOut
    issues: list[RowIssueOut]

    @classmethod
    def from_report(cls, report: UploadReport) -> "UploadReportOut":
        upload, rows = report.upload, report.rows
        return cls(
            upload_id=upload.id,
            source_system=upload.source_system,
            filename=upload.filename,
            status=upload.status,
            error=upload.error,
            created_at=upload.created_at,
            completed_at=upload.completed_at,
            rows=RowCountsOut(
                total=rows.total, ok=rows.ok, flagged=rows.flagged, rejected=rows.rejected
            ),
            issues=[
                RowIssueOut(row_number=i.row_number, status=i.status, reason=i.reason)
                for i in report.issues
            ],
        )


@router.post(
    "/upload",
    status_code=status.HTTP_201_CREATED,
    response_model=UploadReportOut,
    responses={
        status.HTTP_200_OK: {"description": "This exact file was already ingested."},
        status.HTTP_404_NOT_FOUND: {"description": "No tenant with this slug."},
        status.HTTP_409_CONFLICT: {
            "description": "The same file is being processed, or was ingested as another source."
        },
        status.HTTP_413_CONTENT_TOO_LARGE: {"description": "The file is too large."},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "Invalid request, or the file can't be read as this source."
        },
        status.HTTP_501_NOT_IMPLEMENTED: {"description": "No mapper for this source yet."},
    },
)
def upload_file(
    response: Response,
    tenant: Annotated[Tenant, Depends(get_tenant_or_404)],
    source_system: Annotated[SourceSystem, Form(description="Which tool exported the file.")],
    file: Annotated[UploadFile, File(description="The export file.")],
) -> UploadReportOut:
    """Ingest one export file into the tenant's service model.

    Returns the ingestion report: row counts and every row that was flagged or
    rejected, with the reason.
    """
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File is larger than {MAX_UPLOAD_BYTES} bytes",
        )
    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="File is empty"
        )

    try:
        result = ingest_file(tenant, source_system, file.filename or "upload", content)
    except MapperNotAvailableError as error:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(error)
        ) from None
    except UploadConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except FileRejectedError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"upload_id": error.upload_id, "error": error.error},
        ) from None

    if not result.created:
        response.status_code = status.HTTP_200_OK
    return UploadReportOut.from_report(result.report)
