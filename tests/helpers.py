"""Helpers shared by the mapper tests."""

from pathlib import Path

from sqlalchemy import text

DATA = Path(__file__).resolve().parent.parent / "data"

TENANTS = {
    "tenant-a": {"slug": "tenant-a", "name": "Tenant A", "timezone": "Europe/Berlin"},
    "tenant-b": {"slug": "tenant-b", "name": "Tenant B", "timezone": "America/New_York"},
}


def schema_for(slug: str) -> str:
    return f"tenant_{slug.replace('-', '_')}"


def upload(client, content: bytes, *, source: str, slug: str = "tenant-a", filename="file.csv"):
    return client.post(
        f"/tenants/{slug}/upload",
        data={"source_system": source},
        files={"file": (filename, content, "text/csv")},
    )


def query(db, sql, **params):
    with db.connect() as connection:
        return connection.execute(text(sql), params).mappings().all()


def issues(response):
    """{row_number: (status, reason)} of the rows that weren't ok."""
    return {
        issue["row_number"]: (issue["status"], issue["reason"])
        for issue in response.json()["issues"]
    }
