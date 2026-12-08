"""The tenant registry (public.tenant) and tenant schemas."""

from zoneinfo import ZoneInfo

from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateSchema

from app.models.tenant import Tenant, TenantAlreadyExistsError

_COLUMNS = "id, slug, name, schema_name, timezone, created_at, updated_at"


def _to_tenant(row: RowMapping) -> Tenant:
    return Tenant(**{**row, "timezone": ZoneInfo(row["timezone"])})


def insert_tenant(
    connection: Connection, *, slug: str, name: str, timezone: str, schema_name: str
) -> Tenant:
    query = text(
        "INSERT INTO public.tenant (slug, name, timezone, schema_name) "
        "VALUES (:slug, :name, :timezone, :schema_name) "
        f"RETURNING {_COLUMNS}"
    )
    params = {"slug": slug, "name": name, "timezone": timezone, "schema_name": schema_name}
    try:
        # Savepoint, so a duplicate leaves the caller's transaction usable.
        with connection.begin_nested():
            row = connection.execute(query, params).mappings().one()
    except IntegrityError as error:
        # slug and schema_name are the only unique columns, and both derive from the slug.
        raise TenantAlreadyExistsError(slug) from error
    return _to_tenant(row)


def get_tenant_by_slug(connection: Connection, slug: str) -> Tenant | None:
    query = text(f"SELECT {_COLUMNS} FROM public.tenant WHERE slug = :slug")
    row = connection.execute(query, {"slug": slug}).mappings().one_or_none()
    return _to_tenant(row) if row is not None else None


def list_schema_names(connection: Connection) -> list[str]:
    query = text("SELECT schema_name FROM public.tenant ORDER BY id")
    return list(connection.execute(query).scalars())


def create_schema(connection: Connection, schema_name: str) -> None:
    # CreateSchema quotes the name safely (identifiers can't be bound parameters).
    connection.execute(CreateSchema(schema_name))
