from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dependencies import get_tenant_or_404
from app.models.tenant import (
    SLUG_MAX_LENGTH,
    SLUG_MIN_LENGTH,
    SLUG_PATTERN,
    Tenant,
    TenantAlreadyExistsError,
)
from app.services import tenants_service

router = APIRouter(prefix="/tenants", tags=["tenants"])


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    slug: str = Field(
        min_length=SLUG_MIN_LENGTH,
        max_length=SLUG_MAX_LENGTH,
        pattern=SLUG_PATTERN,
        description="URL identifier: lowercase letters and digits, separated by single hyphens.",
        examples=["tenant-a"],
    )
    name: str = Field(min_length=1, max_length=200, examples=["Tenant A"])
    timezone: str = Field(
        description="IANA time zone used to interpret the tenant's local timestamps.",
        examples=["Europe/Berlin"],
    )

    @field_validator("timezone")
    @classmethod
    def timezone_must_exist(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"unknown time zone '{value}', expected an IANA name such as 'Europe/Berlin'"
            ) from None
        return value


class TenantOut(BaseModel):
    slug: str
    name: str
    timezone: str
    created_at: datetime

    @classmethod
    def from_tenant(cls, tenant: Tenant) -> "TenantOut":
        return cls(
            slug=tenant.slug,
            name=tenant.name,
            timezone=tenant.timezone.key,
            created_at=tenant.created_at,
        )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TenantOut,
    responses={status.HTTP_409_CONFLICT: {"description": "A tenant with this slug exists."}},
)
def create(body: TenantCreate, response: Response) -> TenantOut:
    """Register a tenant and create its own database schema and tables."""
    try:
        tenant = tenants_service.create_tenant(
            slug=body.slug, name=body.name, timezone=body.timezone
        )
    except TenantAlreadyExistsError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None

    response.headers["Location"] = f"/tenants/{tenant.slug}"
    return TenantOut.from_tenant(tenant)


@router.get(
    "/{slug}",
    response_model=TenantOut,
    responses={status.HTTP_404_NOT_FOUND: {"description": "No tenant with this slug."}},
)
def read(tenant: Annotated[Tenant, Depends(get_tenant_or_404)]) -> TenantOut:
    return TenantOut.from_tenant(tenant)
