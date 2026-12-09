import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.migrate import upgrade_all
from app.models.tenant import schema_name_for
from app.services import tenants_service

TENANT_A = {"slug": "tenant-a", "name": "Tenant A", "timezone": "Europe/Berlin"}
TENANT_B = {"slug": "tenant-b", "name": "Tenant B", "timezone": "America/New_York"}

SERVICE_MODEL_TABLES = {
    "alembic_version",
    "upload",
    "raw_record",
    "environment",
    "service",
    "team",
    "ci",
    "ci_dependency",
    "incident",
    "incident_ci",
    "incident_embedding",
    "alias",
}


def _tables_in_schema(engine, schema_name):
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :schema"),
            {"schema": schema_name},
        )
        return set(rows.scalars())


def _schema_exists(engine, schema_name):
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text("SELECT count(*) FROM information_schema.schemata WHERE schema_name = :s"),
                {"s": schema_name},
            ).scalar_one()
        )


def _tenant_count(engine):
    with engine.connect() as connection:
        return connection.execute(text("SELECT count(*) FROM public.tenant")).scalar_one()


def test_schema_name_is_derived_from_slug():
    assert schema_name_for("tenant-a") == "tenant_tenant_a"
    assert schema_name_for("acme") == "tenant_acme"


def test_create_tenant_returns_tenant_and_location(client, db):
    response = client.post("/tenants", json=TENANT_A)

    assert response.status_code == 201
    body = response.json()
    assert {k: body[k] for k in ("slug", "name", "timezone")} == TENANT_A
    assert "created_at" in body
    assert response.headers["location"] == "/tenants/tenant-a"


def test_create_tenant_builds_schema_with_all_tables(client, db):
    client.post("/tenants", json=TENANT_A)

    assert _tables_in_schema(db, "tenant_tenant_a") == SERVICE_MODEL_TABLES


def test_names_are_unique_ignoring_case(client, db):
    client.post("/tenants", json=TENANT_A)

    with pytest.raises(IntegrityError), db.begin() as connection:
        connection.execute(text("INSERT INTO tenant_tenant_a.team (name) VALUES ('db-team')"))
        connection.execute(text("INSERT INTO tenant_tenant_a.team (name) VALUES ('DB-Team')"))


def test_created_tenant_can_be_read(client, db):
    client.post("/tenants", json=TENANT_A)

    response = client.get("/tenants/tenant-a")

    assert response.status_code == 200
    assert response.json()["timezone"] == "Europe/Berlin"


def test_unknown_tenant_returns_404(client, db):
    assert client.get("/tenants/does-not-exist").status_code == 404


def test_duplicate_slug_returns_409(client, db):
    assert client.post("/tenants", json=TENANT_A).status_code == 201

    response = client.post("/tenants", json={**TENANT_A, "name": "Someone else"})

    assert response.status_code == 409
    assert _tenant_count(db) == 1


@pytest.mark.parametrize(
    "slug",
    [
        "Tenant-A",
        "tenant_a",
        "a",
        "-tenant",
        "tenant-",
        "tenant--a",
        "1tenant",
        "x; drop",
        "a" * 41,
    ],
)
def test_invalid_slug_returns_422(client, db, slug):
    response = client.post("/tenants", json={**TENANT_A, "slug": slug})

    assert response.status_code == 422
    assert _tenant_count(db) == 0


@pytest.mark.parametrize("timezone", ["Mars/Olympus", "", "../../etc/passwd", "CEST"])
def test_invalid_timezone_returns_422(client, db, timezone):
    response = client.post("/tenants", json={**TENANT_A, "timezone": timezone})

    assert response.status_code == 422
    assert _tenant_count(db) == 0


def test_unknown_fields_are_rejected(client, db):
    response = client.post("/tenants", json={**TENANT_A, "schema_name": "public"})

    assert response.status_code == 422


def test_failed_provisioning_leaves_nothing_behind(db, monkeypatch):
    def broken_migrations(connection, schema_name):
        raise RuntimeError("migration failed")

    monkeypatch.setattr(tenants_service, "upgrade_tenant_schema", broken_migrations)

    with pytest.raises(RuntimeError):
        tenants_service.create_tenant(**TENANT_A)

    assert _tenant_count(db) == 0
    assert not _schema_exists(db, "tenant_tenant_a")


def test_tenants_are_isolated_in_separate_schemas(client, db):
    client.post("/tenants", json=TENANT_A)
    client.post("/tenants", json=TENANT_B)

    with db.begin() as connection:
        connection.execute(text("INSERT INTO tenant_tenant_a.team (name) VALUES ('db-team')"))

    with db.connect() as connection:
        teams_a = connection.execute(text("SELECT name FROM tenant_tenant_a.team")).scalars()
        teams_b = connection.execute(text("SELECT name FROM tenant_tenant_b.team")).scalars()
        assert teams_a.all() == ["db-team"]
        assert teams_b.all() == []


def test_upgrade_all_is_safe_to_rerun_with_existing_tenants(client, db):
    client.post("/tenants", json=TENANT_A)

    assert upgrade_all() == 1
    assert _tables_in_schema(db, "tenant_tenant_a") == SERVICE_MODEL_TABLES
