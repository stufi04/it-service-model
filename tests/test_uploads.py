"""Tests for the upload endpoint and the shared ingestion pipeline.

No real mappers exist yet, so these tests register a fake one. Its "format"
is a text file with a `name` header line and one team name per line:
- a name starting with "x" is flagged
- "null" makes the database refuse the row (NOT NULL violation)
- "boom" raises an unexpected error
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api import uploads_router
from app.ingestion import registry
from app.ingestion.base import FileFormatError, Mapper, RowOutcome
from app.models.upload import RecordType, SourceSystem

TENANT_A = {"slug": "tenant-a", "name": "Tenant A", "timezone": "Europe/Berlin"}
TENANT_B = {"slug": "tenant-b", "name": "Tenant B", "timezone": "America/New_York"}

TEAMS_FILE = b"name\ndb-team\nxyz-team\nnull\n"


class FakeTeamMapper(Mapper):
    source_system = SourceSystem.CMDB
    record_type = RecordType.CI

    def read_rows(self, content):
        lines = content.decode("utf-8").splitlines()
        if not lines or lines[0] != "name":
            raise FileFormatError("expected a 'name' header")
        return [{"name": line} for line in lines[1:]]

    def process_row(self, context, raw_record_id, row):
        name = row["name"]
        if name == "boom":
            raise RuntimeError("bug in mapper")
        value = None if name == "null" else name
        context.connection.execute(
            text("INSERT INTO team (name) VALUES (:name) ON CONFLICT (lower(name)) DO NOTHING"),
            {"name": value},
        )
        if name.startswith("x"):
            return RowOutcome.flagged(f"suspicious team name '{name}'")
        return RowOutcome.ok()


class FakeAlphaMapper(FakeTeamMapper):
    source_system = SourceSystem.ALPHA


class BrokenTeamMapper(FakeTeamMapper):
    """Rejects every file, e.g. a mapper with a bug that is fixed later."""

    def read_rows(self, content):
        raise FileFormatError("temporarily broken")


@pytest.fixture
def fake_mappers(monkeypatch):
    monkeypatch.setitem(registry.MAPPERS, SourceSystem.CMDB, FakeTeamMapper())
    monkeypatch.setitem(registry.MAPPERS, SourceSystem.ALPHA, FakeAlphaMapper())


@pytest.fixture
def tenant_a(client, db):
    assert client.post("/tenants", json=TENANT_A).status_code == 201


def _upload(client, content=TEAMS_FILE, source="cmdb", slug="tenant-a", filename="teams.txt"):
    return client.post(
        f"/tenants/{slug}/upload",
        data={"source_system": source},
        files={"file": (filename, content, "text/plain")},
    )


def _query(db, sql):
    with db.connect() as connection:
        return connection.execute(text(sql)).mappings().all()


def test_upload_returns_report_with_row_outcomes(client, tenant_a, fake_mappers):
    response = _upload(client)

    assert response.status_code == 201
    report = response.json()
    assert report["status"] == "completed"
    assert report["source_system"] == "cmdb"
    assert report["filename"] == "teams.txt"
    assert report["rows"] == {"total": 3, "ok": 1, "flagged": 1, "rejected": 1}
    assert [(i["row_number"], i["status"]) for i in report["issues"]] == [
        (2, "flagged"),
        (3, "rejected"),
    ]
    assert "suspicious team name" in report["issues"][0]["reason"]
    assert "database rejected the row" in report["issues"][1]["reason"]


def test_upload_stores_raw_records_and_mapped_rows_in_tenant_schema(
    client, db, tenant_a, fake_mappers
):
    _upload(client)

    raw = _query(
        db, "SELECT row_number, type, payload, status FROM tenant_tenant_a.raw_record ORDER BY 1"
    )
    assert [(r["row_number"], r["type"], r["payload"], r["status"]) for r in raw] == [
        (1, "ci", {"name": "db-team"}, "ok"),
        (2, "ci", {"name": "xyz-team"}, "flagged"),
        (3, "ci", {"name": "null"}, "rejected"),
    ]
    teams = _query(db, "SELECT name FROM tenant_tenant_a.team ORDER BY name")
    assert [t["name"] for t in teams] == ["db-team", "xyz-team"]
    upload = _query(db, "SELECT status, completed_at FROM tenant_tenant_a.upload")[0]
    assert upload["status"] == "completed"
    assert upload["completed_at"] is not None


def test_upload_only_touches_its_own_tenant(client, db, tenant_a, fake_mappers):
    client.post("/tenants", json=TENANT_B)

    _upload(client, slug="tenant-a")

    assert _query(db, "SELECT * FROM tenant_tenant_b.team") == []
    assert _query(db, "SELECT * FROM tenant_tenant_b.upload") == []


def test_same_file_twice_returns_existing_report(client, db, tenant_a, fake_mappers):
    first = _upload(client)

    second = _upload(client, filename="renamed.txt")

    assert second.status_code == 200
    assert second.json()["upload_id"] == first.json()["upload_id"]
    assert len(_query(db, "SELECT * FROM tenant_tenant_a.raw_record")) == 3


def test_same_file_for_another_tenant_is_a_separate_upload(client, db, tenant_a, fake_mappers):
    client.post("/tenants", json=TENANT_B)
    _upload(client, slug="tenant-a")

    response = _upload(client, slug="tenant-b")

    assert response.status_code == 201
    assert len(_query(db, "SELECT * FROM tenant_tenant_b.team")) == 2


def test_same_file_as_another_source_is_a_conflict(client, tenant_a, fake_mappers):
    _upload(client, source="cmdb")

    response = _upload(client, source="alpha")

    assert response.status_code == 409
    assert "already ingested as source 'cmdb'" in response.json()["detail"]


def test_unreadable_file_fails_upload_and_stores_no_rows(client, db, tenant_a, fake_mappers):
    response = _upload(client, content=b"not the expected format\n")

    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "expected a 'name' header"
    upload = _query(db, "SELECT status, error FROM tenant_tenant_a.upload")[0]
    assert upload == {"status": "failed", "error": "expected a 'name' header"}
    assert _query(db, "SELECT * FROM tenant_tenant_a.raw_record") == []


def test_failed_upload_can_be_retried(client, db, tenant_a, fake_mappers, monkeypatch):
    content = b"name\nfirst-team\n"
    monkeypatch.setitem(registry.MAPPERS, SourceSystem.CMDB, BrokenTeamMapper())
    failed = _upload(client, content=content)
    assert failed.status_code == 422

    # Once the mapper is fixed, the same file succeeds under the same upload record.
    monkeypatch.setitem(registry.MAPPERS, SourceSystem.CMDB, FakeTeamMapper())
    retried = _upload(client, content=content)

    assert retried.status_code == 201
    assert retried.json()["upload_id"] == failed.json()["detail"]["upload_id"]
    assert retried.json()["error"] is None
    assert len(_query(db, "SELECT * FROM tenant_tenant_a.upload")) == 1


def test_unexpected_error_rolls_back_rows_and_marks_upload_failed(db, tenant_a, fake_mappers):
    from app.main import app

    client = TestClient(app, raise_server_exceptions=False)

    response = _upload(client, content=b"name\ngood-team\nboom\n")

    assert response.status_code == 500
    upload = _query(db, "SELECT status, error FROM tenant_tenant_a.upload")[0]
    assert upload == {"status": "failed", "error": "Unexpected error: RuntimeError"}
    assert _query(db, "SELECT * FROM tenant_tenant_a.raw_record") == []
    assert _query(db, "SELECT * FROM tenant_tenant_a.team") == []


def test_source_without_mapper_returns_501_and_stores_nothing(client, db, tenant_a, monkeypatch):
    monkeypatch.delitem(registry.MAPPERS, SourceSystem.LEGACY)

    response = _upload(client, source="legacy")

    assert response.status_code == 501
    assert _query(db, "SELECT * FROM tenant_tenant_a.upload") == []


def test_unknown_source_returns_422(client, tenant_a, fake_mappers):
    assert _upload(client, source="jira").status_code == 422


def test_unknown_tenant_returns_404(client, db, fake_mappers):
    assert _upload(client, slug="nobody").status_code == 404


def test_empty_file_returns_422(client, tenant_a, fake_mappers):
    response = _upload(client, content=b"")

    assert response.status_code == 422
    assert response.json()["detail"] == "File is empty"


def test_too_large_file_returns_413(client, tenant_a, fake_mappers, monkeypatch):
    monkeypatch.setattr(uploads_router, "MAX_UPLOAD_BYTES", 10)

    assert _upload(client).status_code == 413
