"""Does the search give the right answer for realistic queries? Checked on both
tenants' real exports with hand-written queries.

This is what the similarity threshold (0.40) was chosen from. On this data:
- the paraphrases below get the right resolution with similarity 0.43 to 0.71;
- the one query the model matches to the wrong resolution scores 0.37;
- unrelated requests score at most 0.31.
Any threshold between 0.37 and 0.43 answers all of them correctly; 0.40 sits in
that window. If this test fails after a model or threshold change, the
window moved: re-check the numbers rather than adjusting the expectations.
"""

import pytest

from tests.helpers import DATA, TENANTS, upload

# Written the way someone reporting a new incident might, not copied from titles.
PARAPHRASES = {
    "database server CPU pegged at 100%": "Long-running query killed, index added",
    "replica is falling behind the primary": "Replica resynced from primary",
    "users can't log in, certificate expired": "Expired certificate renewed",
    "disk almost full on the db server": "Old WAL/archive files purged, volume extended",
    "nightly backup didn't run": "Backup target remounted, job re-run",
    "messages piling up in the queue": "Stuck consumer restarted",
    "VPN tunnel to partner is down": "IPsec SA renegotiated, keepalive tuned",
    "the app is very slow for customers": "Cache warmed, extra instance added",
    "too many connections to the database": "Pool size increased, leaking client fixed",
    "service crashes with out of memory": "Service restarted, heap limit adjusted",
    "the website shows HTTP 500 after the release": "Faulty release rolled back",
}
# The model's nearest match is the wrong problem ("packet loss" instead of
# "interface flapping"); it must stay below the threshold, i.e. no suggestion.
WRONGLY_MATCHED = ["network port keeps going up and down"]
OFF_TOPIC = [
    "printer out of toner on floor 3",
    "coffee machine broken",
    "please reset my password",
    "new laptop request",
    "office wifi password",
]


@pytest.mark.parametrize("slug", ["tenant-a", "tenant-b"])
def test_realistic_queries_on_real_data(client, db, slug):
    client.post("/tenants", json=TENANTS[slug])
    for source, filename in [
        ("cmdb", "cmdb_assets.csv"),
        ("alpha", "team_alpha_incidents.csv"),
        ("beta", "team_beta_tickets.json"),
    ]:
        upload(client, (DATA / slug / filename).read_bytes(), source=source, slug=slug)

    def search(description):
        response = client.post(
            f"/tenants/{slug}/similar-incidents", json={"description": description}
        )
        return response.json()

    wrong = {}
    for description, resolution in PARAPHRASES.items():
        body = search(description)
        suggested = body["suggestion"]["text"] if body["suggestion"] else body["reason"]
        if suggested != resolution:
            wrong[description] = suggested
    for description in [*WRONGLY_MATCHED, *OFF_TOPIC]:
        body = search(description)
        if body["confident"]:
            wrong[description] = body["suggestion"]["text"]

    assert wrong == {}
