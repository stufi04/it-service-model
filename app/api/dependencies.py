from fastapi import HTTPException, status

from app.models.tenant import Tenant
from app.services import tenants_service


def get_tenant_or_404(slug: str) -> Tenant:
    """Resolve the tenant from the URL for every tenant-scoped endpoint.

    Authentication is out of scope. In production this is where we'd check
    that the caller (e.g. from a JWT claim) belongs to this tenant, answering
    404 rather than 403 so callers can't discover which tenants exist.
    """
    tenant = tenants_service.get_tenant(slug)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Tenant '{slug}' not found"
        )
    return tenant
