"""Alembic environment for the tables inside one tenant's schema.

The target schema comes from either:
- config.attributes["schema"] when the app runs migrations (app.migrate), or
- the command line: alembic -n tenant -x schema=tenant_<slug> upgrade head

Migrations create tables without a schema prefix. Setting the search_path to
the tenant's schema makes them land there, and the version table is kept in
the same schema, so each tenant's migration state is tracked separately.
"""

import re
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, engine_from_config, pool, text

from app.config import get_settings

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

target_metadata = None

schema = config.attributes.get("schema") or context.get_x_argument(as_dictionary=True).get("schema")
if not schema:
    raise RuntimeError(
        "Tenant migrations need a schema: alembic -n tenant -x schema=tenant_<slug> upgrade head"
    )
# The schema name ends up in SQL, so only accept names the app itself generates.
if not re.fullmatch(r"tenant_[a-z0-9_]+", schema):
    raise RuntimeError(f"Invalid tenant schema name: {schema!r}")


def run_migrations(connection: Connection) -> None:
    # SET LOCAL only lasts until the end of the current transaction, so the
    # search_path can't leak into later use of a pooled connection.
    quoted = connection.dialect.identifier_preparer.quote(schema)
    connection.execute(text(f"SET LOCAL search_path TO {quoted}"))
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=schema,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        # Called by the app inside its own transaction (e.g. while creating a
        # tenant): migrations commit or roll back together with that work.
        run_migrations(connection)
        return

    config.set_main_option("sqlalchemy.url", get_settings().database_url)
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.begin() as connection:
        run_migrations(connection)


if context.is_offline_mode():
    raise RuntimeError("Offline mode is not supported for tenant migrations.")

run_migrations_online()
