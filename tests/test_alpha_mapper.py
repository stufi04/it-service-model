"""Alpha ingestion: the real exports of both tenants (two formats), plus one
small file per rule."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.ingestion.alpha_mapper import TIME_FORMAT, TIME_FORMAT_TEXT
from app.ingestion.times import parse_local_time
from tests.helpers import DATA, TENANTS, issues, query, schema_for, upload

HEADER = (
    "incident_id,opened_at,priority,status,host,service,summary,resolution,"
    "assignment_group,resolved_at"
)
CMDB_HEADER = "ci_id,name,fqdn,type,environment,service,owner_team,depends_on"
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def tenant(client, db):
    """tenant-a (Europe/Berlin) with one CI, srv-db01."""
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201
    _upload_cmdb(client, "CI-0001,srv-db01,,database,prod,Partner API,db-team,")
    return "tenant_tenant_a"


def _csv(*lines: str, header: str = HEADER) -> bytes:
    return ("\n".join([header, *lines]) + "\n").encode("utf-8")


def _row(id_="INC-1", opened="2026-08-24 03:07:53", priority="P3", status="Closed",
         host="srv-db01", service="Partner API", summary="High CPU on srv-db01",
         resolution="Query killed", team="db-team", resolved="2026-08-24 09:17:53"):  # fmt: skip
    return ",".join(
        [id_, opened, priority, status, host, service, summary, resolution, team, resolved]
    )


def _upload(client, content, slug="tenant-a"):
    return upload(client, content, source="alpha", slug=slug, filename="alpha.csv")


def _upload_cmdb(client, *lines, slug="tenant-a"):
    return upload(client, _csv(*lines, header=CMDB_HEADER), source="cmdb", slug=slug)


def _incidents(db, schema):
    return query(
        db,
        f"SELECT i.*, t.name AS team, l.host_raw, l.match_method, l.ci_id AS linked_ci "
        f"FROM {schema}.incident i LEFT JOIN {schema}.team t ON t.id = i.assigned_team_id "
        f"LEFT JOIN {schema}.incident_ci l ON l.incident_id = i.id ORDER BY i.external_id",
    )


# --- The real exports --------------------------------------------------------

EXPECTED = {
    "tenant-a": (
        150,
        {
            8: ("flagged", "priority P0 is not one of P1..P4"),
            19: (
                "flagged",
                "resolved_at 2026-10-25 02:03:03 is ambiguous in Europe/Berlin "
                "(repeated by a DST change), read as the earlier time",
            ),
        },
    ),
    "tenant-b": (130, {8: ("flagged", "prio P0 is not one of P1..P4")}),
}


@pytest.mark.parametrize("slug", ["tenant-a", "tenant-b"])
def test_real_alpha_export(client, db, slug):
    rows, expected_issues = EXPECTED[slug]
    client.post("/tenants", json=TENANTS[slug])
    upload(client, (DATA / slug / "cmdb_assets.csv").read_bytes(), source="cmdb", slug=slug)
    schema = schema_for(slug)

    response = _upload(client, (DATA / slug / "team_alpha_incidents.csv").read_bytes(), slug)

    assert response.status_code == 201
    flagged = len(expected_issues)
    assert response.json()["rows"] == {
        "total": rows,
        "ok": rows - flagged,
        "flagged": flagged,
        "rejected": 0,
    }
    assert issues(response) == expected_issues

    incidents = _incidents(db, schema)
    assert len(incidents) == rows
    assert {i["match_method"] for i in incidents} == {"exact"}
    assert all(i["linked_ci"] is not None for i in incidents)
    assert all(i["status"] is not None and i["opened_at"] is not None for i in incidents)
    # service-desk isn't in the CMDB but is an assignment team.
    teams = query(db, f"SELECT name FROM {schema}.team ORDER BY name")
    assert [t["name"] for t in teams] == [
        "app-support",
        "db-team",
        "network-ops",
        "platform",
        "service-desk",
    ]

    p0 = next(i for i in incidents if i["external_id"] == "INC-1008")
    assert (p0["priority"], p0["priority_raw"]) == (None, "P0")


def test_real_exports_use_each_tenants_timezone_and_columns(client, db):
    for slug in ("tenant-a", "tenant-b"):
        client.post("/tenants", json=TENANTS[slug])
        _upload(client, (DATA / slug / "team_alpha_incidents.csv").read_bytes(), slug)

    a = {i["external_id"]: i for i in _incidents(db, "tenant_tenant_a")}
    b = {i["external_id"]: i for i in _incidents(db, "tenant_tenant_b")}
    # tenant-a INC-1001 opened 2026-08-24 03:07:53 Berlin (CEST, +02:00)
    assert a["INC-1001"]["opened_at"] == datetime(2026, 8, 24, 1, 7, 53, tzinfo=UTC)
    # Ambiguous 2026-10-25 02:03:03 Berlin: the earlier reading is +02:00.
    assert a["INC-1019"]["closed_at"] == datetime(2026, 10, 25, 0, 3, 3, tzinfo=UTC)
    # tenant-b INC-1001 opened 2026-02-21 03:22:29 New York (EST, -05:00)
    assert b["INC-1001"]["opened_at"] == datetime(2026, 2, 21, 8, 22, 29, tzinfo=UTC)
    assert b["INC-1001"]["channel"] == "portal"
    assert a["INC-1001"]["channel"] is None
    assert b["INC-1001"]["title"] == "Login failures on Monitoring Platform"
    assert b["INC-1001"]["closing_note"] == "Expired certificate renewed"
    assert (b["INC-1001"]["status"], b["INC-1001"]["status_raw"]) == ("closed", "Closed")
    assert (b["INC-1001"]["priority"], b["INC-1001"]["priority_raw"]) == ("P4", "P4")


# --- File rules ----------------------------------------------------------------


def test_unknown_header_rejects_file(client, tenant):
    response = _upload(client, _csv("INC-1,x", header="id,title"))

    assert response.status_code == 422
    assert response.json()["detail"]["error"].startswith(
        "Header matches no known alpha format; expected [incident_id, opened_at"
    )


def test_non_utf8_file_is_rejected(client, tenant):
    response = _upload(client, _csv(_row(summary="Störung")).decode().encode("cp1252"))

    assert response.status_code == 422
    assert "not valid UTF-8" in response.json()["detail"]["error"]


def test_extra_columns_and_column_order_are_accepted(client, db, tenant):
    header = "notes,resolved_at,assignment_group,resolution,summary,service,host,status,priority,opened_at,incident_id"  # noqa: E501
    line = "x,,db-team,,Disk full,Partner API,srv-db01,Open,P2,2026-01-10 10:00:00,INC-7"

    response = _upload(client, b"\xef\xbb\xbf" + _csv(line, header=header))

    assert response.json()["rows"]["ok"] == 1
    incident = _incidents(db, tenant)[0]
    assert (incident["external_id"], incident["title"], incident["priority"]) == (
        "INC-7",
        "Disk full",
        "P2",
    )


# --- Rejected rows --------------------------------------------------------------


def test_row_with_wrong_number_of_values_is_rejected(client, db, tenant):
    response = _upload(client, _csv(_row() + ",extra", "INC-2,2026-01-01 00:00:00"))

    assert issues(response) == {
        1: ("rejected", "row has 11 values, expected 10"),
        2: ("rejected", "row has 2 values, expected 10"),
    }
    assert _incidents(db, tenant) == []


def test_missing_id_summary_or_host_rejects_row(client, db, tenant):
    response = _upload(client, _csv(_row(id_=""), _row(id_="INC-2", summary="", host="")))

    assert issues(response) == {
        1: ("rejected", "missing incident_id"),
        2: ("rejected", "missing summary, host"),
    }
    assert _incidents(db, tenant) == []


def test_same_id_twice_in_a_file_rejects_the_later_row(client, db, tenant):
    response = _upload(client, _csv(_row(), _row(summary="Other")))

    assert issues(response) == {2: ("rejected", "duplicate of row 1 (INC-1)")}
    assert [i["title"] for i in _incidents(db, tenant)] == ["High CPU on srv-db01"]


def test_rejected_row_creates_no_team(client, db, tenant):
    _upload(client, _csv(_row(), _row(team="brand-new-team")))

    assert [t["name"] for t in query(db, f"SELECT name FROM {tenant}.team")] == ["db-team"]


# --- Flagged rows ---------------------------------------------------------------


def test_missing_optional_fields_are_stored_as_null_and_flagged(client, db, tenant):
    response = _upload(client, _csv(_row(opened="", priority="", status="", team="")))

    assert issues(response) == {
        1: ("flagged", "missing opened_at, priority, status, assignment_group")
    }
    incident = _incidents(db, tenant)[0]
    assert [incident[k] for k in ("opened_at", "priority", "status", "assigned_team_id")] == [
        None
    ] * 4


def test_unknown_priority_and_status_keep_the_raw_value(client, db, tenant):
    response = _upload(client, _csv(_row(priority="P0", status="Waiting")))

    assert issues(response) == {
        1: ("flagged", "priority P0 is not one of P1..P4; unknown status 'Waiting'")
    }
    incident = _incidents(db, tenant)[0]
    assert (incident["priority"], incident["priority_raw"]) == (None, "P0")
    assert (incident["status"], incident["status_raw"]) == (None, "Waiting")


def test_status_and_priority_are_matched_ignoring_case_and_spaces(client, db, tenant):
    response = _upload(client, _csv(_row(priority="p1", status=" in  PROGRESS ", resolved="")))

    assert response.json()["rows"]["ok"] == 1
    incident = _incidents(db, tenant)[0]
    assert (incident["priority"], incident["status"]) == ("P1", "in_progress")


def test_bad_and_non_existent_times_are_stored_as_null_and_flagged(client, db, tenant):
    response = _upload(client, _csv(_row(opened="24/08/2026", resolved="2026-03-29 02:30:00")))

    assert issues(response) == {
        1: (
            "flagged",
            "opened_at 24/08/2026 is not a valid time (expected YYYY-MM-DD HH:MM:SS); "
            "resolved_at 2026-03-29 02:30:00 doesn't exist in Europe/Berlin "
            "(skipped by a DST change)",
        )
    }
    incident = _incidents(db, tenant)[0]
    assert (incident["opened_at"], incident["closed_at"]) == (None, None)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"resolved": "2026-08-23 00:00:00"}, "resolved_at is before opened_at"),
        ({"status": "Resolved", "resolved": ""}, "status Resolved but no resolved_at"),
        ({"status": "Open"}, "status Open but resolved_at is set"),
    ],
)
def test_inconsistent_status_and_times_are_flagged(client, db, tenant, changes, reason):
    response = _upload(client, _csv(_row(**changes)))

    assert issues(response) == {1: ("flagged", reason)}
    assert len(_incidents(db, tenant)) == 1


def test_unknown_host_is_kept_unresolved_and_linked_by_a_later_cmdb(client, db, tenant):
    response = _upload(client, _csv(_row(host="SRV-DB02")))

    assert issues(response) == {1: ("flagged", "host SRV-DB02 is not in the CMDB")}
    link = _incidents(db, tenant)[0]
    assert (link["host_raw"], link["match_method"], link["linked_ci"]) == (
        "SRV-DB02",
        "unresolved",
        None,
    )

    _upload_cmdb(client, "CI-0002,srv-db02,,database,prod,Partner API,db-team,")

    link = _incidents(db, tenant)[0]
    assert link["match_method"] == "exact"
    assert link["linked_ci"] is not None


def test_host_is_matched_ignoring_case_and_whitespace(client, db, tenant):
    response = _upload(client, _csv(_row(host=" SRV-DB01 ")))

    assert response.json()["rows"]["ok"] == 1
    assert _incidents(db, tenant)[0]["match_method"] == "exact"


# --- Uploading an updated export -------------------------------------------------


def test_later_upload_updates_the_incident_and_replaces_its_ci_link(client, db, tenant):
    _upload(client, _csv(_row(status="In Progress", resolution="", resolved="")))
    _upload_cmdb(client, "CI-0002,srv-db02,,database,prod,Partner API,db-team,")

    second = _upload(client, _csv(_row(host="srv-db02", team="platform")))

    assert second.status_code == 201
    assert second.json()["rows"]["ok"] == 1
    incidents = _incidents(db, tenant)
    assert len(incidents) == 1
    incident = incidents[0]
    assert (incident["status"], incident["team"], incident["host_raw"]) == (
        "closed",
        "platform",
        "srv-db02",
    )
    assert incident["closing_note"] == "Query killed"
    assert incident["closed_at"] == datetime(2026, 8, 24, 7, 17, 53, tzinfo=UTC)


# --- Local time parsing ----------------------------------------------------------


def test_parse_local_time():
    assert parse_local_time("2026-01-15 12:00:00", BERLIN, TIME_FORMAT, TIME_FORMAT_TEXT) == (
        datetime(2026, 1, 15, 12, tzinfo=BERLIN),
        None,
    )
    value, problem = parse_local_time("2026-10-25 02:30:00", BERLIN, TIME_FORMAT, TIME_FORMAT_TEXT)
    assert value is not None and value.utcoffset().total_seconds() == 7200
    assert problem is not None and "ambiguous" in problem
    assert parse_local_time("2026-03-29 02:30:00", BERLIN, TIME_FORMAT, TIME_FORMAT_TEXT)[0] is None
    assert parse_local_time("2026-02-30 10:00:00", BERLIN, TIME_FORMAT, TIME_FORMAT_TEXT)[0] is None
    assert parse_local_time("", BERLIN, TIME_FORMAT, TIME_FORMAT_TEXT)[0] is None
