"""Embedding incidents for the similarity search: the text, and the vectors an
upload stores."""

import pytest

from app.config import get_settings
from app.similarity.embedder import get_embedder
from app.similarity.text import incident_text, mask_hosts, text_hash
from tests.helpers import DATA, TENANTS, query, upload

SCHEMA = "tenant_tenant_a"
ALPHA_HEADER = (
    "incident_id,opened_at,priority,status,host,service,summary,resolution,"
    "assignment_group,resolved_at"
)
CMDB_HEADER = "ci_id,name,fqdn,type,environment,service,owner_team,depends_on"
CMDB_ROW = "CI-0001,srv-db01,srv-db01.corp.example.test,database,prod,Partner API,db-team,"


def _alpha(*rows: tuple[str, str]) -> bytes:
    """An alpha file with one closed ticket per (id, summary)."""
    lines = [
        f"{id_},2026-08-24 03:07:53,P3,Closed,srv-db01,Partner API,{summary},"
        "Query killed,db-team,2026-08-24 09:17:53"
        for id_, summary in rows
    ]
    return ("\n".join([ALPHA_HEADER, *lines]) + "\n").encode()


def _embeddings(db):
    return query(
        db,
        f"SELECT i.external_id, e.model, e.text_hash, e.updated_at, "
        f"extensions.vector_dims(e.embedding) AS dims FROM {SCHEMA}.incident_embedding e "
        f"JOIN {SCHEMA}.incident i ON i.id = e.incident_id ORDER BY i.external_id",
    )


@pytest.fixture
def tenant(client, db):
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201


# --- Text ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("High CPU on srv-db01", "High CPU on <host>"),
        ("High CPU on SRV-DB01.corp.example.test", "High CPU on <host>"),
        ("Broker unreachable: srv-db01", "Broker unreachable: <host>"),
        # Legacy-style names, even when not a known CI.
        ("Disk full on DB07", "Disk full on <host>"),
        ("Disk full on srv db10 and Srv-07", "Disk full on <host> and <host>"),
        # Not hosts: service names, numbers, longer words containing a host.
        ("Login failures on Data Warehouse", "Login failures on Data Warehouse"),
        ("HTTP 500 errors on Partner API", "HTTP 500 errors on Partner API"),
        ("srv-db01x is fine", "srv-db01x is fine"),
        ("Queue on DB07", "Queue on <host>"),
    ],
)
def test_mask_hosts(text, expected):
    assert mask_hosts(text, ["srv-db01", "srv-db01.corp.example.test"]) == expected


def test_incident_text():
    assert incident_text("High CPU", None) == "High CPU"
    assert incident_text("High CPU", "Reported by monitoring.") == (
        "High CPU\nReported by monitoring."
    )


def test_embedder_returns_unit_vectors_that_reflect_meaning():
    embedder = get_embedder()
    cpu, paraphrase, other = embedder.embed(
        ["High CPU on <host>", "database server CPU pegged at 100%", "Expired certificate renewed"]
    )

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert len(cpu) == 384
    assert dot(cpu, cpu) == pytest.approx(1.0, abs=1e-5)
    assert dot(cpu, paraphrase) > dot(cpu, other) + 0.3


# --- Uploads -------------------------------------------------------------------------


def test_upload_embeds_every_incident_with_hosts_masked(client, db, tenant):
    upload(client, f"{CMDB_HEADER}\n{CMDB_ROW}\n".encode(), source="cmdb")

    upload(client, _alpha(("INC-1", "High CPU on srv-db01"), ("INC-2", "Disk full on DB07")),
           source="alpha")  # fmt: skip

    rows = _embeddings(db)
    assert [row["external_id"] for row in rows] == ["INC-1", "INC-2"]
    assert {row["model"] for row in rows} == {get_settings().embedding_model}
    assert {row["dims"] for row in rows} == {384}
    assert [row["text_hash"] for row in rows] == [
        text_hash("High CPU on <host>"),
        text_hash("Disk full on <host>"),
    ]


def test_hosts_are_masked_before_the_cmdb_is_uploaded(client, db, tenant):
    """The ticket's own host is masked even while it matches no CI, and even
    when it doesn't follow the usual naming."""
    row = (
        "INC-1,2026-08-24 03:07:53,P3,Closed,db-primary,Partner API,High CPU on db-primary,"
        "Query killed,db-team,2026-08-24 09:17:53"
    )
    upload(client, f"{ALPHA_HEADER}\n{row}\n".encode(), source="alpha")

    assert _embeddings(db)[0]["text_hash"] == text_hash("High CPU on <host>")


def test_unchanged_incidents_keep_their_vector(client, db, tenant):
    upload(client, _alpha(("INC-1", "High CPU on srv-db01"), ("INC-2", "Disk full on srv-db01")),
           source="alpha")  # fmt: skip
    before = {row["external_id"]: row for row in _embeddings(db)}

    # A new file: INC-1 unchanged, INC-2 retitled, INC-3 new.
    content = _alpha(
        ("INC-1", "High CPU on srv-db01"),
        ("INC-2", "Disk space low on srv-db01"),
        ("INC-3", "Memory leak on srv-db01"),
    )
    upload(client, content, source="alpha")

    after = {row["external_id"]: row for row in _embeddings(db)}
    assert after["INC-1"]["updated_at"] == before["INC-1"]["updated_at"]
    assert after["INC-2"]["text_hash"] == text_hash("Disk space low on <host>")
    assert after["INC-2"]["updated_at"] > before["INC-2"]["updated_at"]
    assert set(after) == {"INC-1", "INC-2", "INC-3"}


def test_real_exports_are_embedded_and_searchable(client, db, tenant):
    for source, filename in [
        ("cmdb", "cmdb_assets.csv"),
        ("alpha", "team_alpha_incidents.csv"),
        ("beta", "team_beta_tickets.json"),
        ("legacy", "legacy_helpdesk_export.csv"),
    ]:
        upload(client, (DATA / "tenant-a" / filename).read_bytes(), source=source)

    counts = query(
        db,
        f"SELECT (SELECT count(*) FROM {SCHEMA}.incident) AS incidents, "
        f"(SELECT count(*) FROM {SCHEMA}.incident_embedding) AS embeddings",
    )[0]
    assert counts["incidents"] == counts["embeddings"] == 350

    # The nearest stored ticket to a High CPU ticket is another High CPU ticket.
    nearest = query(
        db,
        f"SELECT b.title FROM {SCHEMA}.incident_embedding x "
        f"JOIN {SCHEMA}.incident a ON a.id = x.incident_id "
        f"JOIN {SCHEMA}.incident_embedding y ON y.incident_id <> x.incident_id "
        f"JOIN {SCHEMA}.incident b ON b.id = y.incident_id "
        "WHERE a.source = 'alpha' AND a.external_id = 'INC-1001' "
        "ORDER BY x.embedding OPERATOR(extensions.<=>) y.embedding LIMIT 1",
    )
    first = query(db, f"SELECT title FROM {SCHEMA}.incident WHERE external_id = 'INC-1001'")
    problem = first[0]["title"].rsplit(" on ", 1)[0]
    assert nearest[0]["title"].startswith(problem)
