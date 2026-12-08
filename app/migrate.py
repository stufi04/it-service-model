"""Run database migrations.

Usage: python -m app.migrate

Upgrades the shared public schema first, then every registered tenant schema.
Runs on container start, so new migrations reach existing tenants too.
"""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text

from app.db import get_engine

logger = logging.getLogger(__name__)

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def _alembic_config(section: str = "alembic", **attributes: object) -> Config:
    config = Config(str(ALEMBIC_INI), ini_section=section)
    # Keep the app's logging setup; see the env.py files.
    config.attributes["configure_logger"] = False
    config.attributes.update(attributes)
    return config


def upgrade_public() -> None:
    command.upgrade(_alembic_config(), "head")


def upgrade_tenant_schema(connection: Connection, schema_name: str) -> None:
    """Bring one tenant schema up to date, inside the caller's transaction."""
    command.upgrade(_alembic_config("tenant", connection=connection, schema=schema_name), "head")


def upgrade_all() -> int:
    """Upgrade the public schema and all tenant schemas. Returns the tenant count."""
    upgrade_public()
    engine = get_engine()
    with engine.connect() as connection:
        schema_names = (
            connection.execute(text("SELECT schema_name FROM public.tenant ORDER BY id"))
            .scalars()
            .all()
        )
    for schema_name in schema_names:
        with engine.begin() as connection:
            upgrade_tenant_schema(connection, schema_name)
    return len(schema_names)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    count = upgrade_all()
    logger.info("Migrations complete: public schema and %d tenant schema(s)", count)
