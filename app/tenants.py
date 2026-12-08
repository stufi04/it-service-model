"""Tenant registry and provisioning.

Each tenant has a row in public.tenant and its own Postgres schema holding all
of its data. Creating a tenant inserts the row, creates the schema and runs the
tenant migrations in a single transaction, so a failure leaves nothing behind.
"""

from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateSchema

from app.migrate import upgrade_tenant_schema

# Lowercase words separated by single hyphens, e.g. "tenant-a". Slugs appear in
# URLs and determine the schema name, so they are kept strict.
SLUG_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"
SLUG_MIN_LENGTH = 2
SLUG_MAX_LENGTH = 40

_TENANT_COLUMNS = "id, slug, name, timezone, schema_name, created_at, updated_at"


class TenantAlreadyExistsError(Exception):
    def __init__(self, slug: str) -> None:
        super().__init__(f"Tenant '{slug}' already exists")
        self.slug = slug


def schema_name_for(slug: str) -> str:
    """Postgres schema for a tenant, e.g. "tenant-a" -> "tenant_tenant_a".

    Slugs can't contain underscores, so different slugs never map to the
    same schema name.
    """
    return "tenant_" + slug.replace("-", "_")


def create_tenant(connection: Connection, *, slug: str, name: str, timezone: str) -> RowMapping:
    """Register a tenant and build its schema. Run inside a transaction."""
    schema_name = schema_name_for(slug)
    try:
        tenant = (
            connection.execute(
                text(
                    "INSERT INTO public.tenant (slug, name, timezone, schema_name) "
                    "VALUES (:slug, :name, :timezone, :schema_name) "
                    f"RETURNING {_TENANT_COLUMNS}"
                ),
                {"slug": slug, "name": name, "timezone": timezone, "schema_name": schema_name},
            )
            .mappings()
            .one()
        )
    except IntegrityError as error:
        raise TenantAlreadyExistsError(slug) from error

    connection.execute(CreateSchema(schema_name))
    upgrade_tenant_schema(connection, schema_name)
    return tenant


def get_tenant(connection: Connection, slug: str) -> RowMapping | None:
    return (
        connection.execute(
            text(f"SELECT {_TENANT_COLUMNS} FROM public.tenant WHERE slug = :slug"),
            {"slug": slug},
        )
        .mappings()
        .one_or_none()
    )
