"""POST /tenants/{slug}/similar-incidents on small files, one behaviour each."""

import pytest

from tests.helpers import TENANTS, upload

CMDB = (
    "ci_id,name,fqdn,type,environment,service,owner_team,depends_on\n"
    "CI-0001,srv-db01,srv-db01.corp.example.test,database,prod,Partner API,db-team,\n"
    "CI-0002,srv-db02,srv-db02.corp.example.test,database,prod,Partner API,db-team,\n"
    "CI-0003,app-web01,app-web01.corp.example.test,app_server,prod,Webshop,app-support,\n"
)
ALPHA_HEADER = (
    "incident_id,opened_at,priority,status,host,service,summary,resolution,"
    "assignment_group,resolved_at"
)


def _alpha(*tickets: tuple[str, str, str, str]) -> bytes:
    """(id, host, summary, resolution); an empty resolution makes an open ticket."""
    lines = []
    for id_, host, summary, resolution in tickets:
        status, resolved = ("Closed", "2026-08-24 09:17:53") if resolution else ("Open", "")
        lines.append(
            f"{id_},2026-08-24 03:07:53,P3,{status},{host},Partner API,{summary},"
            f'"{resolution}",db-team,{resolved}'
        )
    return ("\n".join([ALPHA_HEADER, *lines]) + "\n").encode()


CPU_FIX = "Long-running query killed, index added"
TICKETS = _alpha(
    ("INC-1", "srv-db01", "High CPU on srv-db01", CPU_FIX),
    ("INC-2", "srv-db02", "High CPU on srv-db02", CPU_FIX),
    ("INC-3", "app-web01", "High CPU on app-web01", CPU_FIX),
    ("INC-4", "srv-db01", "Disk space low on srv-db01", "Old WAL files purged"),
    ("INC-5", "srv-db02", "High CPU on srv-db02", ""),  # open: never returned
)


def _search(client, slug="tenant-a", **body):
    return client.post(f"/tenants/{slug}/similar-incidents", json=body)


@pytest.fixture
def tenant(client, db):
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201
    upload(client, CMDB.encode(), source="cmdb")
    upload(client, TICKETS, source="alpha")


def test_known_problem_gets_a_suggestion_citing_the_tickets(client, tenant):
    response = _search(client, description="High CPU on the database server")

    assert response.status_code == 200
    body = response.json()
    assert body["confident"] is True
    assert body["reason"] is None
    assert body["suggestion"]["text"] == CPU_FIX
    assert body["suggestion"]["generated_by"] == "extractive"
    assert set(body["suggestion"]["based_on"]) <= {"INC-1", "INC-2", "INC-3"}
    assert len(body["suggestion"]["based_on"]) >= 2
    assert {t["id"] for t in body["similar_tickets"]} == {"INC-1", "INC-2", "INC-3", "INC-4"}
    assert body["similar_tickets"][0]["resolution"] == CPU_FIX


def test_unrelated_description_gets_no_suggestion(client, tenant):
    body = _search(client, description="The coffee machine on floor 3 is broken").json()

    assert body["confident"] is False
    assert body["suggestion"] is None
    assert body["reason"] == "no_close_match"
    assert body["similar_tickets"]  # still shown, for context


def test_open_tickets_and_tickets_without_resolution_are_never_returned(client, tenant):
    legacy = (
        "Ticket-Nr;Datum;Rechner;Beschreibung;Status;Prio;Bemerkung\r\n"
        "HD-1;28.02.2026 14:34;DB01;Störung: High CPU on srv-db01;geschlossen;hoch;\r\n"
    ).encode("cp1252")
    upload(client, legacy, source="legacy", filename="legacy.csv")

    ids = {
        t["id"] for t in _search(client, description="High CPU", limit=20).json()["similar_tickets"]
    }

    assert "INC-5" not in ids
    assert "HD-1" not in ids


def test_host_resolves_and_ranks_tickets_on_the_same_ci_first(client, tenant):
    body = _search(client, description="High CPU", host="DB02").json()

    assert body["host"] == {"given": "DB02", "ci": "srv-db02"}
    first, second = body["similar_tickets"][:2]
    assert (first["id"], first["bonus"]) == ("INC-2", "same_ci")
    assert (second["id"], second["bonus"]) == ("INC-1", "same_ci_type")
    assert first["score"] == pytest.approx(first["similarity"] + 0.10, abs=0.002)


def test_unknown_host_is_reported_and_gives_no_bonus(client, tenant):
    body = _search(client, description="High CPU", host="mainframe7").json()

    assert body["host"] == {"given": "mainframe7", "ci": None}
    assert {t["bonus"] for t in body["similar_tickets"]} == {None}


def test_close_matches_that_disagree_give_no_suggestion(client, db):
    client.post("/tenants", json=TENANTS["tenant-a"])
    upload(client, _alpha(
        ("INC-1", "srv-db01", "Replication lag on srv-db01", "Replica resynced"),
        ("INC-2", "srv-db01", "Replication lag on srv-db01", "Network cable replaced"),
        ("INC-3", "srv-db01", "Replication lag on srv-db01", "Primary restarted"),
    ), source="alpha")  # fmt: skip

    body = _search(client, description="Replication lag on the database").json()

    assert (body["confident"], body["reason"]) == (False, "matches_disagree")


def test_limit(client, tenant):
    assert len(_search(client, description="High CPU", limit=2).json()["similar_tickets"]) == 2
    assert _search(client, description="High CPU", limit=0).status_code == 422
    assert _search(client, description="High CPU", limit=21).status_code == 422


def test_tenants_only_see_their_own_tickets(client, tenant):
    client.post("/tenants", json=TENANTS["tenant-b"])

    body = _search(client, slug="tenant-b", description="High CPU on the database server").json()

    assert body["similar_tickets"] == []
    assert body["reason"] == "no_close_match"


@pytest.mark.parametrize("body", [{"description": ""}, {"description": "   "}, {}])
def test_description_is_required(client, tenant, body):
    assert client.post("/tenants/tenant-a/similar-incidents", json=body).status_code == 422


def test_unknown_tenant_returns_404(client, db):
    assert _search(client, slug="nobody", description="High CPU").status_code == 404
