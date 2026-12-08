"""CMDB ingestion: the real exports of both tenants, plus one small file per rule."""

from pathlib import Path

import pytest
from sqlalchemy import text

DATA = Path(__file__).resolve().parent.parent / "data"
HEADER = "ci_id,name,fqdn,type,environment,service,owner_team,depends_on"

TENANTS = {
    "tenant-a": {"slug": "tenant-a", "name": "Tenant A", "timezone": "Europe/Berlin"},
    "tenant-b": {"slug": "tenant-b", "name": "Tenant B", "timezone": "America/New_York"},
}


@pytest.fixture
def tenant(client, db):
    assert client.post("/tenants", json=TENANTS["tenant-a"]).status_code == 201
    return "tenant_tenant_a"


def _csv(*lines: str, header: str = HEADER) -> bytes:
    return ("\n".join([header, *lines]) + "\n").encode("utf-8")


def _row(ci_id="CI-0001", name="srv-db01", fqdn=None, type_="database", env="prod",
         service="Partner API", team="db-team", depends_on=""):  # fmt: skip
    fqdn = f"{name}.corp.example.test" if fqdn is None else fqdn
    return ",".join([ci_id, name, fqdn, type_, env, service, team, depends_on])


def _upload(client, content, slug="tenant-a"):
    return client.post(
        f"/tenants/{slug}/upload",
        data={"source_system": "cmdb"},
        files={"file": ("cmdb_assets.csv", content, "text/csv")},
    )


def _query(db, sql, **params):
    with db.connect() as connection:
        return connection.execute(text(sql), params).mappings().all()


def _issues(response):
    issues = response.json()["issues"]
    return {issue["row_number"]: (issue["status"], issue["reason"]) for issue in issues}


# --- The real exports --------------------------------------------------------

EXPECTED = {
    # tenant: (rows, cis, dependencies, environments, services, teams, rows depending on srv-db99)
    "tenant-a": (60, 60, 100, 3, 8, 4, {"mq-broker01", "net-sw02"}),
    "tenant-b": (50, 50, 67, 3, 7, 4, {"mq-broker01", "net-sw03"}),
}


@pytest.mark.parametrize("slug", ["tenant-a", "tenant-b"])
def test_real_cmdb_export(client, db, slug):
    rows, cis, deps, envs, services, teams, flagged_names = EXPECTED[slug]
    client.post("/tenants", json=TENANTS[slug])
    schema = f"tenant_{slug.replace('-', '_')}"

    response = _upload(client, (DATA / slug / "cmdb_assets.csv").read_bytes(), slug=slug)

    assert response.status_code == 201
    report = response.json()
    assert report["rows"] == {"total": rows, "ok": rows - 2, "flagged": 2, "rejected": 0}
    assert {issue["reason"] for issue in report["issues"]} == {
        "depends on srv-db99, which is not in the CMDB"
    }

    def count(table):
        return _query(db, f"SELECT count(*) AS n FROM {schema}.{table}")[0]["n"]

    assert (count("ci"), count("ci_dependency")) == (cis, deps)
    assert (count("environment"), count("service"), count("team")) == (envs, services, teams)

    unresolved = _query(
        db,
        f"SELECT ci.name, d.depends_on_raw FROM {schema}.ci_dependency d "
        f"JOIN {schema}.ci ON ci.id = d.ci_id WHERE d.depends_on_ci_id IS NULL",
    )
    assert {r["name"] for r in unresolved} == flagged_names
    assert {r["depends_on_raw"] for r in unresolved} == {"srv-db99"}

    # Every CI points at its environment, service and team.
    linked = _query(
        db,
        f"SELECT count(*) AS n FROM {schema}.ci "
        "WHERE env_id IS NOT NULL AND service_id IS NOT NULL AND team_id IS NOT NULL",
    )
    assert linked[0]["n"] == cis


def test_tenants_get_separate_cis(client, db):
    for slug in ("tenant-a", "tenant-b"):
        client.post("/tenants", json=TENANTS[slug])
        _upload(client, (DATA / slug / "cmdb_assets.csv").read_bytes(), slug=slug)

    fqdn_a = _query(db, "SELECT fqdn FROM tenant_tenant_a.ci WHERE name = 'srv-db01'")[0]
    fqdn_b = _query(db, "SELECT fqdn FROM tenant_tenant_b.ci WHERE name = 'srv-db01'")[0]
    assert fqdn_a["fqdn"].endswith("alpha-example.test")
    assert fqdn_b["fqdn"].endswith("bravo-example.test")


# --- File rules ----------------------------------------------------------------


def test_missing_column_rejects_file(client, tenant):
    content = _csv("CI-0001,srv-db01", header="ci_id,name")

    response = _upload(client, content)

    assert response.status_code == 422
    assert response.json()["detail"]["error"] == (
        "Missing column(s): fqdn, type, environment, service, owner_team, depends_on"
    )


def test_non_utf8_file_is_rejected(client, tenant):
    response = _upload(client, _csv(_row(service="Störung")).decode().encode("cp1252"))

    assert response.status_code == 422
    assert "not valid UTF-8" in response.json()["detail"]["error"]


def test_bom_extra_columns_and_column_order_are_accepted(client, db, tenant):
    header = "notes,depends_on,owner_team,service,environment,type,fqdn,name,ci_id"
    content = b"\xef\xbb\xbf" + _csv(
        "ignored,,db-team,Partner API,prod,database,srv-db01.corp.example.test,srv-db01,CI-0001",
        header=header,
    )

    response = _upload(client, content)

    assert response.json()["rows"]["ok"] == 1
    ci = _query(db, f"SELECT external_id, name, fqdn FROM {tenant}.ci")[0]
    assert dict(ci) == {
        "external_id": "CI-0001",
        "name": "srv-db01",
        "fqdn": "srv-db01.corp.example.test",
    }


# --- Rejected rows --------------------------------------------------------------


def test_row_with_wrong_number_of_values_is_rejected(client, db, tenant):
    content = _csv(_row() + ",extra", "CI-0002,srv-db02")

    response = _upload(client, content)

    assert _issues(response) == {
        1: ("rejected", "row has 9 values, expected 8"),
        2: ("rejected", "row has 2 values, expected 8"),
    }
    assert _query(db, f"SELECT * FROM {tenant}.ci") == []


def test_missing_ci_id_or_name_rejects_row(client, db, tenant):
    content = _csv(_row(ci_id=""), _row(ci_id="CI-0002", name="", fqdn="x.example.test"))

    response = _upload(client, content)

    assert _issues(response) == {
        1: ("rejected", "missing ci_id"),
        2: ("rejected", "missing name"),
    }
    assert _query(db, f"SELECT * FROM {tenant}.ci") == []


def test_rejected_row_leaves_nothing_but_its_raw_record(client, db, tenant):
    # The second row has a new service, but is rejected (ci_id clash) before
    # anything is kept, so the service isn't created.
    content = _csv(_row(), _row(name="srv-db02", service="Brand New Service"))

    response = _upload(client, content)

    assert _issues(response) == {2: ("rejected", "ci_id CI-0001 already belongs to srv-db01")}
    services = _query(db, f"SELECT name FROM {tenant}.service")
    assert [s["name"] for s in services] == ["Partner API"]
    assert len(_query(db, f"SELECT * FROM {tenant}.raw_record")) == 2


def test_same_name_twice_in_a_file_rejects_the_later_row(client, db, tenant):
    content = _csv(_row(), _row(ci_id="CI-0002", name="SRV-DB01", fqdn="other.example.test"))

    response = _upload(client, content)

    assert _issues(response) == {2: ("rejected", "duplicate of row 1 (name 'SRV-DB01')")}
    assert [c["external_id"] for c in _query(db, f"SELECT external_id FROM {tenant}.ci")] == [
        "CI-0001"
    ]


def test_fqdn_of_another_ci_rejects_row(client, tenant):
    clash = _row(ci_id="CI-0002", name="srv-db02", fqdn="SRV-DB01.corp.example.test")
    content = _csv(_row(), clash)

    response = _upload(client, content)

    assert _issues(response) == {
        2: ("rejected", "fqdn SRV-DB01.corp.example.test already belongs to srv-db01")
    }


# --- Flagged rows ---------------------------------------------------------------


def test_missing_optional_fields_are_stored_as_null_and_flagged(client, db, tenant):
    content = _csv(_row(fqdn="", type_="", env="", service="", team=""))

    response = _upload(client, content)

    assert _issues(response) == {
        1: ("flagged", "missing fqdn, type, environment, service, owner_team")
    }
    ci = _query(db, f"SELECT fqdn, type, env_id, service_id, team_id FROM {tenant}.ci")[0]
    assert set(ci.values()) == {None}


def test_fqdn_not_matching_name_is_flagged(client, tenant):
    response = _upload(client, _csv(_row(fqdn="srv-db99.corp.example.test")))

    assert _issues(response) == {
        1: ("flagged", "fqdn srv-db99.corp.example.test doesn't start with the name srv-db01")
    }


def test_self_and_repeated_dependencies_are_skipped_and_flagged(client, db, tenant):
    content = _csv(
        _row(depends_on="srv-db01;srv-db02; SRV-DB02 ;"),
        _row(ci_id="CI-0002", name="srv-db02"),
    )

    response = _upload(client, content)

    assert _issues(response) == {
        1: (
            "flagged",
            "depends on itself (skipped); depends on SRV-DB02 more than once (stored once)",
        )
    }
    deps = _query(db, f"SELECT depends_on_raw, depends_on_ci_id FROM {tenant}.ci_dependency")
    assert [d["depends_on_raw"] for d in deps] == ["srv-db02"]
    assert deps[0]["depends_on_ci_id"] is not None


def test_whitespace_is_trimmed_and_lookups_ignore_case(client, db, tenant):
    content = _csv(
        _row(service=" Partner API ", team="db-team", depends_on="APP-WEB01"),
        _row(
            ci_id="CI-0002",
            name="app-web01",
            type_="app_server",
            env="PROD",
            service="partner api",
            team="DB-TEAM",
        ),  # fmt: skip
    )

    response = _upload(client, content)

    assert response.json()["rows"]["ok"] == 2
    assert [s["name"] for s in _query(db, f"SELECT name FROM {tenant}.service")] == ["Partner API"]
    assert [e["name"] for e in _query(db, f"SELECT name FROM {tenant}.environment")] == ["prod"]
    assert len(_query(db, f"SELECT * FROM {tenant}.team")) == 1
    dep = _query(db, f"SELECT depends_on_ci_id FROM {tenant}.ci_dependency")[0]
    assert dep["depends_on_ci_id"] is not None  # forward reference resolved in finalize


# --- Uploading an updated CMDB ---------------------------------------------------


def test_later_upload_updates_cis_by_name(client, db, tenant):
    _upload(client, _csv(_row(depends_on="srv-db99"), _row(ci_id="CI-0002", name="srv-db02")))

    second = _upload(
        client,
        _csv(
            _row(ci_id="CI-0101", env="staging", depends_on="srv-db99;stor-nas01"),
            _row(ci_id="CI-0099", name="srv-db99"),
        ),
    )

    assert second.status_code == 201
    assert _issues(second) == {
        1: (
            "flagged",
            "ci_id changed from CI-0001 to CI-0101; "
            "depends on stor-nas01, which is not in the CMDB",
        )
    }
    cis = _query(
        db,
        f"SELECT ci.external_id, ci.name, e.name AS env FROM {tenant}.ci "
        f"JOIN {tenant}.environment e ON e.id = ci.env_id ORDER BY ci.name",
    )
    # srv-db01 updated, srv-db02 (missing from the new file) untouched, srv-db99 added.
    assert [tuple(c.values()) for c in cis] == [
        ("CI-0101", "srv-db01", "staging"),
        ("CI-0002", "srv-db02", "prod"),
        ("CI-0099", "srv-db99", "prod"),
    ]
    deps = _query(
        db,
        f"SELECT depends_on_raw, depends_on_ci_id IS NOT NULL AS resolved "
        f"FROM {tenant}.ci_dependency ORDER BY depends_on_raw",
    )
    # Dependencies replaced by the new list; srv-db99 is now linked.
    assert [tuple(d.values()) for d in deps] == [("srv-db99", True), ("stor-nas01", False)]


def test_dependency_on_ci_from_an_earlier_upload_is_linked(client, db, tenant):
    _upload(client, _csv(_row(depends_on="srv-db02")))
    _upload(client, _csv(_row(ci_id="CI-0002", name="srv-db02")))

    dep = _query(db, f"SELECT depends_on_ci_id FROM {tenant}.ci_dependency")[0]
    assert dep["depends_on_ci_id"] is not None
