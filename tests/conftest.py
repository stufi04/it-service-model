"""Shared test fixtures.

Database tests run against a separate database, "<name>_test", on the same
Postgres server as DATABASE_URL. It is recreated at the start of each test run,
so the development database is never touched. Locally, start Postgres first:

    docker compose up -d db
"""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.config import Settings

# Point the app at the test database before any test calls get_settings().
_base_url = make_url(os.environ.get("DATABASE_URL", Settings().database_url))
TEST_DATABASE_URL = _base_url.set(database=f"{_base_url.database}_test")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL.render_as_string(hide_password=False)
# Tests never call a real LLM, even if a key is set in the shell or .env. The
# LLM writer is tested with a fake transport (test_resolution_writer.py).
os.environ["LLM_API_KEY"] = ""


@pytest.fixture
def client() -> TestClient:
    from app.main import app

    return TestClient(app)


@pytest.fixture(scope="session")
def database() -> Engine:
    """Create an empty test database with the public schema migrated."""
    from app.db.engine import get_engine
    from app.migrate import upgrade_public

    server = create_engine(TEST_DATABASE_URL.set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = TEST_DATABASE_URL.database
    try:
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    except OperationalError as error:
        pytest.fail(
            f"Cannot reach Postgres at {TEST_DATABASE_URL.host}:{TEST_DATABASE_URL.port}. "
            f"Start it with `docker compose up -d db`.\n{error}",
            pytrace=False,
        )
    finally:
        server.dispose()

    upgrade_public()
    engine = get_engine()
    yield engine
    engine.dispose()


@pytest.fixture
def db(database: Engine) -> Engine:
    """The test database, emptied of tenants after each test."""
    yield database
    with database.begin() as connection:
        schema_names = connection.execute(text("SELECT schema_name FROM public.tenant")).scalars()
        for schema_name in schema_names.all():
            connection.execute(text(f'DROP SCHEMA "{schema_name}" CASCADE'))
        connection.execute(text("DELETE FROM public.tenant"))
