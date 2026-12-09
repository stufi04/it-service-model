"""Legacy ingestion: the real exports of both tenants, plus one small file per rule."""

from datetime import UTC, datetime

import pytest

from app.ingestion.legacy_mapper import normalize_host
from tests.helpers import DATA, TENANTS, issues, query, schema_for, upload

HEADER = "Ticket-Nr;Datum;Rechner;Beschreibung;Status;Prio;Bemerkung"
CMDB_HEADER = "ci_id,name,fqdn,type,environment,service,owner_team,depends_on"


@pytest.fixture
def tenant(client, db):
    """tenant-a (Europe/Berlin) with one CI, srv-db01 (srv-db01.corp.example.test)."""
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201
    _upload_cmdb(client, "CI-0001,srv-db01,srv-db01.corp.example.test,database,prod,,db-team,")
    return "tenant_tenant_a"


def _row(id_="HD-1", datum="28.02.2026 14:34", host="srv-db01",
         text="Störung: Replication lag on srv-db01",
         status="geschlossen", prio="mittel"):  # fmt: skip
    return ";".join([id_, datum, host, text, status, prio, ""])


def _csv(*lines: str, header: str = HEADER) -> bytes:
    return ("\r\n".join([header, *lines]) + "\r\n").encode("cp1252")


def _upload(client, content, slug="tenant-a"):
    return upload(client, content, source="legacy", slug=slug, filename="legacy.csv")


def _upload_cmdb(client, *lines, slug="tenant-a"):
    content = ("\n".join([CMDB_HEADER, *lines]) + "\n").encode()
    return upload(client, content, source="cmdb", slug=slug)


def _incidents(db, schema):
    return query(db, f"SELECT * FROM {schema}.incident ORDER BY external_id")


def _links(db, schema):
    return query(
        db,
        f"SELECT host_raw, host_lookup, match_key, match_method, ci_id "
        f"FROM {schema}.incident_ci ORDER BY id",
    )


# --- The real exports --------------------------------------------------------

EXPECTED = {
    # tenant: (rows, exact links, normalized links)
    "tenant-a": (82, 25, 50),
    "tenant-b": (72, 22, 44),
}
MISSING_DATUM = {"tenant-a": {"HD-5032", "HD-5055", "HD-5009", "HD-5078"},
                 "tenant-b": {"HD-5032", "HD-5009", "HD-5055"}}  # fmt: skip
MISSING_RECHNER = {"tenant-a": {"HD-5073", "HD-5039", "HD-5056", "HD-5005", "HD-5022"},
                   "tenant-b": {"HD-5005", "HD-5039", "HD-5056", "HD-5022"}}  # fmt: skip
DUPLICATE_ROW = {"tenant-a": (71, 2), "tenant-b": (61, 19)}  # HD-5029: (later row, first row)


@pytest.mark.parametrize("slug", ["tenant-a", "tenant-b"])
def test_real_legacy_export(client, db, slug):
    rows, exact, normalized = EXPECTED[slug]
    client.post("/tenants", json=TENANTS[slug])
    upload(client, (DATA / slug / "cmdb_assets.csv").read_bytes(), source="cmdb", slug=slug)
    schema = schema_for(slug)

    response = _upload(client, (DATA / slug / "legacy_helpdesk_export.csv").read_bytes(), slug)

    assert response.status_code == 201
    flagged = len(MISSING_DATUM[slug]) + len(MISSING_RECHNER[slug])
    assert response.json()["rows"] == {
        "total": rows,
        "ok": rows - 2 - flagged,
        "flagged": flagged,
        "rejected": 2,
    }
    later, first = DUPLICATE_ROW[slug]
    found = issues(response)
    assert found[rows] == ("rejected", "row has 6 values, expected 7")  # HD-BROKEN
    assert found[later] == ("rejected", f"duplicate of row {first} (HD-5029)")
    reasons = {reason for status, reason in found.values() if status == "flagged"}
    assert reasons == {"missing Datum", "missing Rechner"}

    incidents = {i["external_id"]: i for i in _incidents(db, schema)}
    assert len(incidents) == rows - 2
    assert {k for k, i in incidents.items() if i["opened_at"] is None} == MISSING_DATUM[slug]
    assert all(i["status"] and i["priority"] and i["title"] for i in incidents.values())

    links = _links(db, schema)
    assert len(links) == rows - 2 - len(MISSING_RECHNER[slug])
    methods = [link["match_method"] for link in links]
    assert (methods.count("exact"), methods.count("normalized")) == (exact, normalized)
    assert all(link["ci_id"] is not None for link in links)


def test_real_export_mapping(client, db):
    client.post("/tenants", json=TENANTS["tenant-a"])
    upload(client, (DATA / "tenant-a" / "cmdb_assets.csv").read_bytes(), source="cmdb")
    _upload(client, (DATA / "tenant-a" / "legacy_helpdesk_export.csv").read_bytes())

    incident = {i["external_id"]: i for i in _incidents(db, "tenant_tenant_a")}["HD-5004"]
    assert incident["title"] == "Replication lag on srv-db02"
    assert incident["description"] == "(siehe INC-1112)"
    assert (incident["status"], incident["priority"]) == ("open", "P4")
    # 28.02.2026 14:34 in Berlin (CET, +01:00)
    assert incident["opened_at"] == datetime(2026, 2, 28, 13, 34, tzinfo=UTC)
    assert incident["closed_at"] is None


# --- File rules ----------------------------------------------------------------


def test_utf8_file_is_rejected(client, tenant):
    response = _upload(client, ("\r\n".join([HEADER, _row()]) + "\r\n").encode("utf-8"))

    assert response.status_code == 422
    assert response.json()["detail"]["error"] == (
        "File looks like UTF-8; legacy exports are expected in Windows-1252"
    )


def test_ascii_file_is_accepted(client, tenant):
    response = _upload(client, _csv(_row(text="Replication lag", status="offen")))

    assert response.json()["rows"]["ok"] == 1


def test_missing_column_rejects_file_but_bemerkung_is_optional(client, tenant):
    missing = _upload(client, _csv("HD-1;srv-db01", header="Ticket-Nr;Rechner"))
    assert missing.status_code == 422
    assert missing.json()["detail"]["error"] == (
        "Missing column(s): Datum, Beschreibung, Status, Prio"
    )

    without_bemerkung = _row().rsplit(";", 1)[0]
    header = HEADER.rsplit(";", 1)[0]
    response = _upload(client, _csv(without_bemerkung, header=header))
    assert response.json()["rows"]["ok"] == 1


# --- Rejected rows --------------------------------------------------------------


def test_invalid_rows_are_rejected(client, db, tenant):
    content = _csv(
        "HD-BROKEN;31.02.2026 25:61;;;;",
        _row(id_=""),
        _row(id_="HD-2", text="Störung:  (siehe INC-1001)"),
        _row(),
        _row(),
    )

    response = _upload(client, content)

    assert issues(response) == {
        1: ("rejected", "row has 6 values, expected 7"),
        2: ("rejected", "missing Ticket-Nr"),
        3: ("rejected", "missing title"),
        5: ("rejected", "duplicate of row 4 (HD-1)"),
    }
    assert len(_incidents(db, tenant)) == 1


# --- Mapping and flags ----------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "prio", "expected"),
    [
        ("offen", "kritisch", ("open", "P1")),
        ("In  Bearbeitung", "hoch", ("in_progress", "P2")),
        ("gelöst", "mittel", ("resolved", "P3")),
        ("GESCHLOSSEN", "Niedrig", ("closed", "P4")),
    ],
)
def test_status_and_prio_are_mapped(client, db, tenant, status, prio, expected):
    response = _upload(client, _csv(_row(status=status, prio=prio)))

    # Resolved and closed tickets have no resolution time in legacy, and aren't flagged for it.
    assert response.json()["rows"]["ok"] == 1
    incident = _incidents(db, tenant)[0]
    assert (incident["status"], incident["priority"]) == expected
    assert (incident["status_raw"], incident["priority_raw"]) == (status, prio)


def test_title_drops_prefix_and_reference(client, db, tenant):
    _upload(client, _csv(_row(text="störung: Disk full on srv-db01 (siehe INC-1057)")))

    incident = _incidents(db, tenant)[0]
    assert incident["title"] == "Disk full on srv-db01"
    assert incident["description"] == "(siehe INC-1057)"


def test_missing_and_unknown_values_are_stored_as_null_and_flagged(client, db, tenant):
    content = _csv(
        _row(id_="HD-1", datum="", host="", status="", prio=""),
        _row(id_="HD-2", status="wartend", prio="dringend"),
        _row(id_="HD-3", datum="31.02.2026 10:00"),
        _row(id_="HD-4", datum="29.03.2026 02:30"),
    )

    response = _upload(client, content)

    assert issues(response) == {
        1: ("flagged", "missing Datum, Rechner, Status, Prio"),
        2: ("flagged", "unknown Status 'wartend'; unknown Prio 'dringend'"),
        3: ("flagged", "Datum 31.02.2026 10:00 is not a valid time (expected DD.MM.YYYY HH:MM)"),
        4: (
            "flagged",
            "Datum 29.03.2026 02:30 doesn't exist in Europe/Berlin (skipped by a DST change)",
        ),
    }
    incidents = {i["external_id"]: i for i in _incidents(db, tenant)}
    assert [incidents["HD-1"][k] for k in ("opened_at", "status", "priority")] == [None] * 3
    assert incidents["HD-2"]["status_raw"] == "wartend"
    assert _links(db, tenant)[0]["host_raw"] == "srv-db01"  # HD-1 has no link


# --- Host matching -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("DB01", "srv-db01"),
        ("db1", "srv-db01"),
        ("Srv-07", "srv-db07"),
        ("srv_db23", "srv-db23"),
        ("srv db10", "srv-db10"),
        ("SRV-DB06", "srv-db06"),
        ("WEB13", "app-web13"),
        ("App-10", "app-web10"),
        ("app web08", "app-web08"),
        ("SW03", "net-sw03"),
        ("Net-01", "net-sw01"),
        ("net_sw01", "net-sw01"),
        ("broker02", "mq-broker02"),
        ("Mq-02", "mq-broker02"),
        ("mq broker03", "mq-broker03"),
        ("nas02", "stor-nas02"),
        ("stor_nas04", "stor-nas04"),
        (" app-web03 ", "app-web03"),
        ("srv-db02.corp.example.test", None),
        ("printer7", None),
        ("db", None),
    ],
)
def test_normalize_host(host, expected):
    assert normalize_host(host) == expected


def test_hosts_are_matched_exactly_or_after_normalization(client, db, tenant):
    content = _csv(
        _row(id_="HD-1", host="SRV-DB01"),
        _row(id_="HD-2", host="srv-db01.CORP.example.test"),
        _row(id_="HD-3", host="DB01 "),
        _row(id_="HD-4", host="srv-db01.other.test"),
    )

    response = _upload(client, content)

    assert issues(response) == {4: ("flagged", "Rechner srv-db01.other.test is not in the CMDB")}
    links = [
        (link["host_raw"], link["host_lookup"], link["match_key"], link["match_method"])
        for link in _links(db, tenant)
    ]
    assert links == [
        ("SRV-DB01", "SRV-DB01", "name", "exact"),
        ("srv-db01.CORP.example.test", "srv-db01.CORP.example.test", "fqdn", "exact"),
        ("DB01", "srv-db01", "name", "normalized"),
        # A domain we don't know isn't linked by its host part.
        ("srv-db01.other.test", "srv-db01.other.test", "fqdn", "unresolved"),
    ]


def test_unknown_normalized_host_is_linked_when_the_cmdb_adds_it(client, db, tenant):
    response = _upload(client, _csv(_row(host="DB02")))

    assert issues(response) == {1: ("flagged", "Rechner DB02 is not in the CMDB")}
    link = _links(db, tenant)[0]
    assert (link["host_lookup"], link["match_method"]) == ("srv-db02", "unresolved")

    _upload_cmdb(client, "CI-0002,srv-db02,srv-db02.corp.example.test,database,prod,,db-team,")

    link = _links(db, tenant)[0]
    assert link["match_method"] == "normalized"
    assert link["ci_id"] is not None
