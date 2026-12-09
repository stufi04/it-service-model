"""Beta ingestion: the real exports of both tenants, plus one small file per rule."""

import json
from datetime import UTC, datetime

import pytest

from tests.helpers import DATA, TENANTS, issues, query, schema_for, upload

CMDB_HEADER = "ci_id,name,fqdn,type,environment,service,owner_team,depends_on"
OPENED = datetime(2026, 8, 24, 1, 7, 53, tzinfo=UTC)
RESOLVED = datetime(2026, 8, 24, 7, 17, 53, tzinfo=UTC)


def _ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


@pytest.fixture
def tenant(client, db):
    """tenant-a with one CI, srv-db01 (srv-db01.corp.example.test)."""
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201
    _upload_cmdb(client, "CI-0001,srv-db01,srv-db01.corp.example.test,database,prod,,db-team,")
    return "tenant_tenant_a"


def _ticket(**changes):
    ticket = {
        "ticketId": "BT-1",
        "createdEpochMs": _ms(OPENED),
        "severity": 3,
        "state": "done",
        "affected": [{"ciName": "srv-db01.corp.example.test"}],
        "title": "High CPU on srv-db01",
        "details": "High CPU on srv-db01. Reported by monitoring.",
        "team": "db-team",
        "resolvedEpochMs": _ms(RESOLVED),
        "resolutionNote": "Query killed",
    }
    ticket.update(changes)
    return {key: value for key, value in ticket.items() if value is not ...}  # ... drops a key


def _json(*tickets) -> bytes:
    return json.dumps({"exportedAt": "2026-11-02T06:00:00Z", "tickets": list(tickets)}).encode()


def _upload(client, content, slug="tenant-a"):
    return upload(client, content, source="beta", slug=slug, filename="beta.json")


def _upload_cmdb(client, *lines, slug="tenant-a"):
    content = ("\n".join([CMDB_HEADER, *lines]) + "\n").encode()
    return upload(client, content, source="cmdb", slug=slug)


def _incidents(db, schema):
    return query(
        db,
        f"SELECT i.*, t.name AS team FROM {schema}.incident i "
        f"LEFT JOIN {schema}.team t ON t.id = i.assigned_team_id ORDER BY i.external_id",
    )


def _links(db, schema):
    return query(
        db,
        f"SELECT host_raw, match_key, match_method, ci_id FROM {schema}.incident_ci ORDER BY id",
    )


# --- The real exports --------------------------------------------------------

EXPECTED = {
    # tenant: (tickets, links, unknown CI of BT-2004)
    "tenant-a": (120, 143, "unknown-host11.example.test"),
    "tenant-b": (100, 121, "unknown-host22.example.test"),
}


@pytest.mark.parametrize("slug", ["tenant-a", "tenant-b"])
def test_real_beta_export(client, db, slug):
    tickets, links, unknown = EXPECTED[slug]
    client.post("/tenants", json=TENANTS[slug])
    upload(client, (DATA / slug / "cmdb_assets.csv").read_bytes(), source="cmdb", slug=slug)
    schema = schema_for(slug)

    response = _upload(client, (DATA / slug / "team_beta_tickets.json").read_bytes(), slug)

    assert response.status_code == 201
    assert response.json()["rows"] == {
        "total": tickets,
        "ok": tickets - 1,
        "flagged": 1,
        "rejected": 0,
    }
    assert issues(response) == {4: ("flagged", f"ciName {unknown} is not in the CMDB")}

    incidents = _incidents(db, schema)
    assert len(incidents) == tickets
    assert all(i["status"] and i["priority"] and i["opened_at"] for i in incidents)
    stored = _links(db, schema)
    assert len(stored) == links
    assert {link["match_key"] for link in stored} == {"fqdn"}
    unresolved = [link["host_raw"] for link in stored if link["ci_id"] is None]
    assert unresolved == [unknown]
    assert all(link["match_method"] == "exact" for link in stored if link["ci_id"] is not None)


def test_real_export_mapping(client, db):
    client.post("/tenants", json=TENANTS["tenant-a"])
    upload(client, (DATA / "tenant-a" / "cmdb_assets.csv").read_bytes(), source="cmdb")
    _upload(client, (DATA / "tenant-a" / "team_beta_tickets.json").read_bytes())

    first = _incidents(db, "tenant_tenant_a")[0]
    assert {k: first[k] for k in ("external_id", "priority", "priority_raw", "status")} == {
        "external_id": "BT-2001",
        "priority": "P4",  # severity 5 merged into the lowest priority
        "priority_raw": "5",
        "status": "resolved",
    }
    assert first["opened_at"] == datetime.fromtimestamp(1791551453, UTC)
    assert first["description"] == "Backup job failed on srv-db08. Reported by monitoring."
    assert first["closing_note"] == "Backup target remounted, job re-run"
    assert first["team"] == "db-team"


# --- File rules ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (b'{"tickets": [', "Invalid JSON"),
        (b'[{"ticketId": "BT-1"}]', 'Expected a JSON object with a "tickets" list'),
        (b'{"tickets": {}}', 'Expected a JSON object with a "tickets" list'),
        ('{"tickets": [], "x": "Störung"}'.encode("cp1252"), "not valid UTF-8"),
    ],
)
def test_unusable_file_is_rejected(client, tenant, content, error):
    response = _upload(client, content)

    assert response.status_code == 422
    assert error in response.json()["detail"]["error"]


# --- Rejected tickets -----------------------------------------------------------


def test_invalid_tickets_are_rejected(client, db, tenant):
    content = _json(
        "BT-1",
        _ticket(ticketId=..., title=" "),
        _ticket(ticketId=2001),
        _ticket(),
        _ticket(title="Other"),
    )

    response = _upload(client, content)

    assert issues(response) == {
        1: ("rejected", "ticket is not a JSON object"),
        2: ("rejected", "missing ticketId, title"),
        3: ("rejected", "ticketId 2001 is not text"),
        5: ("rejected", "duplicate of row 4 (BT-1)"),
    }
    assert [i["title"] for i in _incidents(db, tenant)] == ["High CPU on srv-db01"]
    assert len(query(db, f"SELECT * FROM {tenant}.raw_record WHERE type = 'incident'")) == 5


# --- Mapping and flags ----------------------------------------------------------


@pytest.mark.parametrize(
    ("severity", "priority"), [(1, "P1"), (2, "P2"), (3, "P3"), (4, "P4"), (5, "P4")]
)
def test_severity_maps_to_priority(client, db, tenant, severity, priority):
    response = _upload(client, _json(_ticket(severity=severity)))

    assert response.json()["rows"]["ok"] == 1
    incident = _incidents(db, tenant)[0]
    assert (incident["priority"], incident["priority_raw"]) == (priority, str(severity))


@pytest.mark.parametrize(
    ("state", "status"), [("new", "open"), ("working", "in_progress"), (" Done ", "resolved")]
)
def test_state_maps_to_status(client, db, tenant, state, status):
    done = status == "resolved"
    ticket = _ticket(state=state, resolvedEpochMs=_ms(RESOLVED) if done else None)

    response = _upload(client, _json(ticket))

    assert response.json()["rows"]["ok"] == 1
    assert _incidents(db, tenant)[0]["status"] == status


def test_missing_optional_fields_are_stored_as_null_and_flagged(client, db, tenant):
    ticket = _ticket(createdEpochMs=None, severity=..., state="", team=None)

    response = _upload(client, _json(ticket))

    assert issues(response) == {1: ("flagged", "missing createdEpochMs, severity, state, team")}
    incident = _incidents(db, tenant)[0]
    assert [incident[k] for k in ("opened_at", "priority", "status", "team")] == [None] * 4


def test_wrong_types_and_unknown_values_are_stored_as_null_and_flagged(client, db, tenant):
    ticket = _ticket(severity="3", createdEpochMs="1791551453000", state="parked", team=7)

    response = _upload(client, _json(ticket))

    assert issues(response) == {
        1: (
            "flagged",
            'createdEpochMs "1791551453000" is not a whole number; severity "3" is not a '
            "whole number; unknown state 'parked'; team 7 is not text",
        )
    }
    incident = _incidents(db, tenant)[0]
    assert [incident[k] for k in ("opened_at", "priority", "status", "team")] == [None] * 4
    assert incident["status_raw"] == "parked"


def test_severity_outside_the_scale_is_flagged(client, db, tenant):
    response = _upload(client, _json(_ticket(severity=0)))

    assert issues(response) == {1: ("flagged", "severity 0 is not one of 1..5")}
    incident = _incidents(db, tenant)[0]
    assert (incident["priority"], incident["priority_raw"]) == (None, "0")


def test_implausible_times_are_kept_and_flagged(client, db, tenant):
    in_seconds = int(OPENED.timestamp())  # seconds sent instead of milliseconds
    future = _ms(datetime(2999, 1, 1, tzinfo=UTC))

    response = _upload(client, _json(_ticket(createdEpochMs=in_seconds, resolvedEpochMs=future)))

    reason = issues(response)[1][1]
    assert (
        reason.startswith(f"createdEpochMs {in_seconds} (1970-01-21 ")
        and "is implausible (before 2000 or after the upload)" in reason
    )
    assert f"resolvedEpochMs {future} (2999-01-01 00:00:00 UTC) is implausible" in reason
    incident = _incidents(db, tenant)[0]
    assert incident["opened_at"].year == 1970


def test_inconsistent_state_and_resolution_time_are_flagged(client, tenant):
    content = _json(
        _ticket(ticketId="BT-1", resolvedEpochMs=None),
        _ticket(ticketId="BT-2", state="working"),
        _ticket(ticketId="BT-3", resolvedEpochMs=_ms(OPENED) - 1000),
    )

    response = _upload(client, content)

    assert issues(response) == {
        1: ("flagged", "state done but no resolvedEpochMs"),
        2: ("flagged", "state working but resolvedEpochMs is set"),
        3: ("flagged", "resolvedEpochMs is before createdEpochMs"),
    }


# --- Affected CIs ----------------------------------------------------------------


def test_affected_cis_are_matched_by_fqdn_ignoring_case(client, db, tenant):
    _upload_cmdb(client, "CI-0002,srv-db02,srv-db02.corp.example.test,database,prod,,db-team,")
    affected = [{"ciName": "SRV-DB01.CORP.EXAMPLE.TEST"}, {"ciName": " srv-db02.corp.example.test"}]

    response = _upload(client, _json(_ticket(affected=affected)))

    assert response.json()["rows"]["ok"] == 1
    links = _links(db, tenant)
    assert [(link["host_raw"], link["match_method"]) for link in links] == [
        ("SRV-DB01.CORP.EXAMPLE.TEST", "exact"),
        ("srv-db02.corp.example.test", "exact"),
    ]


def test_odd_affected_entries_are_skipped_or_stored_once_and_flagged(client, db, tenant):
    affected = [
        {"ciName": "srv-db01.corp.example.test"},
        {"other": "x"},
        {"ciName": "SRV-DB01.corp.example.test"},
    ]

    response = _upload(client, _json(_ticket(affected=affected)))

    assert issues(response) == {
        1: (
            "flagged",
            "affected entry without ciName (skipped); "
            "affects SRV-DB01.corp.example.test more than once (stored once)",
        )
    }
    assert len(_links(db, tenant)) == 1


def test_ticket_without_affected_cis_is_kept_and_flagged(client, db, tenant):
    response = _upload(client, _json(_ticket(affected=[])))

    assert issues(response) == {1: ("flagged", "no affected CIs")}
    assert len(_incidents(db, tenant)) == 1
    assert _links(db, tenant) == []


def test_unknown_ci_is_linked_by_fqdn_when_the_cmdb_adds_it(client, db, tenant):
    affected = [{"ciName": "srv-db02.corp.example.test"}, {"ciName": "srv-db03"}]
    response = _upload(client, _json(_ticket(affected=affected)))

    assert issues(response) == {
        1: (
            "flagged",
            "ciName srv-db02.corp.example.test is not in the CMDB; "
            "ciName srv-db03 is not in the CMDB",
        )
    }

    _upload_cmdb(
        client,
        "CI-0002,srv-db02,srv-db02.corp.example.test,database,prod,,db-team,",
        "CI-0003,srv-db03,srv-db03.corp.example.test,database,prod,,db-team,",
    )

    links = {link["host_raw"]: link for link in _links(db, tenant)}
    assert links["srv-db02.corp.example.test"]["match_method"] == "exact"
    # Beta refers to CIs by FQDN, so a bare name isn't linked by the CI's name.
    assert links["srv-db03"]["match_method"] == "unresolved"


# --- Uploading an updated export -------------------------------------------------


def test_later_upload_updates_the_ticket_and_replaces_its_links(client, db, tenant):
    _upload(client, _json(_ticket(state="working", resolvedEpochMs=None, resolutionNote=None)))
    _upload_cmdb(client, "CI-0002,srv-db02,srv-db02.corp.example.test,database,prod,,db-team,")

    second = _upload(client, _json(_ticket(affected=[{"ciName": "srv-db02.corp.example.test"}])))

    assert second.json()["rows"]["ok"] == 1
    incidents = _incidents(db, tenant)
    assert len(incidents) == 1
    assert (incidents[0]["status"], incidents[0]["closed_at"]) == ("resolved", RESOLVED)
    assert [link["host_raw"] for link in _links(db, tenant)] == ["srv-db02.corp.example.test"]
