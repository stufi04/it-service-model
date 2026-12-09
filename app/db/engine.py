from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine, text

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Create the SQLAlchemy Core engine once, on first use."""
    return create_engine(get_settings().database_url, pool_pre_ping=True)


# Holds Postgres extensions (pgvector's vector type and operators) and no tables.
EXTENSIONS_SCHEMA = "extensions"


def set_tenant_search_path(connection: Connection, schema_name: str) -> None:
    """Make unqualified names refer to one tenant's schema (plus the extensions).

    SET LOCAL lasts only until the transaction ends, so the search_path never
    leaks to the next user of the pooled connection. Besides the tenant's schema
    only the extensions schema is on the path, and it has no tables: a query for
    a table the tenant doesn't have fails instead of falling back to another
    schema.
    """
    quoted = connection.dialect.identifier_preparer.quote(schema_name)
    connection.execute(text(f"SET LOCAL search_path TO {quoted}, {EXTENSIONS_SCHEMA}"))


@contextmanager
def tenant_transaction(schema_name: str) -> Iterator[Connection]:
    """A transaction in which unqualified table names refer to one tenant's schema."""
    with get_engine().begin() as connection:
        set_tenant_search_path(connection, schema_name)
        yield connection
