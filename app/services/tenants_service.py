"""Tenant registration and provisioning.

Each tenant has a row in public.tenant and its own Postgres schema holding all
of its data. Creating a tenant inserts the row, creates the schema and runs the
tenant migrations in a single transaction, so a failure leaves nothing behind.
"""

from app.db.engine import get_engine
from app.migrate import upgrade_tenant_schema
from app.models.tenant import Tenant, schema_name_for
from app.repositories import tenants_repository


def create_tenant(*, slug: str, name: str, timezone: str) -> Tenant:
    """Raises TenantAlreadyExistsError if the slug is taken."""
    schema_name = schema_name_for(slug)
    with get_engine().begin() as connection:
        tenant = tenants_repository.insert_tenant(
            connection, slug=slug, name=name, timezone=timezone, schema_name=schema_name
        )
        tenants_repository.create_schema(connection, schema_name)
        upgrade_tenant_schema(connection, schema_name)
    return tenant


def get_tenant(slug: str) -> Tenant | None:
    with get_engine().connect() as connection:
        return tenants_repository.get_tenant_by_slug(connection, slug)
