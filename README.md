# IT Service Model

Multi-tenant backend that ingests customer exports (CMDB and ticket tools) through an HTTP API and builds a per-tenant service model: services, configuration items, teams, tickets and how they relate.

> [!IMPORTANT]
> **Read [DESIGN_NOTES.md](DESIGN_NOTES.md)** for the working notes, the assumptions made about the data, and the data model. This contains the analysis and decisions taken before implementation started.

## How to run

Requirements: Docker with Docker Compose.

```bash
docker compose up --build
```

This starts PostgreSQL and the API, applies the database migrations and serves the API on http://localhost:8000.

- Interactive API docs: http://localhost:8000/docs
- Liveness check: `curl http://localhost:8000/health`
- Readiness check (database reachable): `curl http://localhost:8000/ready`

Optional: to have an LLM write the suggested resolutions, set `LLM_API_KEY` in your shell or in `.env` (see `.env.example`; a free [Groq](https://console.groq.com/keys) key works) before starting. Without it, the similar-incidents endpoint suggests the recorded resolution of the matching tickets.

## Development

Requirements: [uv](https://docs.astral.sh/uv/) (installs Python 3.12 and all dependencies).

```bash
uv sync                                              # Python 3.12 and dependencies into .venv
docker compose up -d db                              # the tests use this Postgres (a separate _test database)
uv run pytest                                        # the first run downloads the embedding model (~90 MB)
uv run ruff check . && uv run ruff format --check .  # lint and formatting
```

To run the API outside Docker with live reload: `cp .env.example .env`, then `uv run python -m app.migrate` and `uv run uvicorn app.main:app --reload`.

Reset the database: `docker compose down -v`.

### Code structure

Requests flow through three layers, and each layer only calls the one below it:

```
app/
  api/           HTTP: request/response models (Pydantic), status codes
  services/      use cases; each opens the transaction it needs
  repositories/  the only code that queries tables; returns models
  db/            engine and tenant-scoped transactions
  models/        typed domain models and enums (dataclasses), shared by all layers
  ingestion/     one mapper per source system, the registry that picks it, and how hosts
                 are written in tickets (hosts.py, also used by the similarity search)
  similarity/    similar-incident search: embedding (local model), host masking, ranking
                 and the confidence check, and the resolution writers (extractive or LLM)
```

Queries are plain SQL run with SQLAlchemy Core's `text()` and bound parameters (no ORM, no query builder); repositories turn the rows into models.

### Migrations

There are two Alembic environments (see `alembic.ini`):

- `migrations/public`: shared objects: the tenant registry in `public`, and the pgvector extension in its own `extensions` schema.
- `migrations/tenant`: the tables inside each tenant's own schema.

`python -m app.migrate` upgrades the public schema and then every tenant schema; it runs on every container start. New migrations:

```bash
uv run alembic revision -m "describe change"             # public schema
uv run alembic -n tenant revision -m "describe change"   # tenant schemas
```

## How to try it

Create a tenant. This registers it and creates its own Postgres schema with all service model tables:

```bash
curl -X POST http://localhost:8000/tenants \
  -H "Content-Type: application/json" \
  -d '{"slug": "tenant-a", "name": "Tenant A", "timezone": "Europe/Berlin"}'

curl -X POST http://localhost:8000/tenants \
  -H "Content-Type: application/json" \
  -d '{"slug": "tenant-b", "name": "Tenant B", "timezone": "America/New_York"}'

curl http://localhost:8000/tenants/tenant-a
```

Upload a file. `source_system` says which tool exported it: `cmdb`, `alpha`, `beta` or `legacy`.

```bash
curl -X POST http://localhost:8000/tenants/tenant-a/upload \
  -F "source_system=cmdb" \
  -F "file=@data/tenant-a/cmdb_assets.csv"
```

The response is the ingestion report: row counts (ok / flagged / rejected) and every row that wasn't ok, with the reason. Uploading the exact same file again returns the existing report (HTTP 200) instead of ingesting it twice.

All four sources are supported. Upload the CMDB first so tickets can be linked to their CIs (tickets uploaded earlier are linked when the CMDB arrives).

What to expect from the provided files (see [Data problems](#data-problems)):

| File | tenant-a | tenant-b |
|---|---|---|
| `cmdb_assets.csv` | 60 rows, 2 flagged | 50 rows, 2 flagged |
| `team_alpha_incidents.csv` | 150 rows, 2 flagged | 130 rows, 1 flagged |
| `team_beta_tickets.json` | 120 tickets, 1 flagged | 100 tickets, 1 flagged |
| `legacy_helpdesk_export.csv` | 82 rows, 9 flagged, 2 rejected | 72 rows, 7 flagged, 2 rejected |

Find similar past incidents and a suggested resolution (upload the ticket files first). `host` is optional: when it matches a CI, tickets on the same CI, then the same CI type or service, rank higher. `limit` (1–20, default 5) sets how many tickets are returned.

```bash
curl -X POST http://localhost:8000/tenants/tenant-a/similar-incidents \
  -H "Content-Type: application/json" \
  -d '{"description": "database server CPU pegged at 100%", "host": "DB03", "limit": 3}'
```

```json
{
  "host": {"given": "DB03", "ci": "srv-db03"},
  "similar_tickets": [
    {"id": "INC-1005", "source": "alpha", "title": "High CPU on srv-db03",
     "resolution": "Long-running query killed, index added", "cis": ["srv-db03"],
     "similarity": 0.561, "score": 0.661, "bonus": "same_ci"},
    {"id": "INC-1139", "source": "alpha", "title": "High CPU on srv-db03",
     "resolution": "Long-running query killed, index added", "cis": ["srv-db03"],
     "similarity": 0.561, "score": 0.661, "bonus": "same_ci"},
    {"id": "INC-1001", "source": "alpha", "title": "High CPU on srv-db12",
     "resolution": "Long-running query killed, index added", "cis": ["srv-db12"],
     "similarity": 0.561, "score": 0.611, "bonus": "same_ci_type"}
  ],
  "confident": true,
  "suggestion": {
    "text": "Terminate the long-running query that is driving the CPU usage, then create an appropriate index to improve query performance and prevent the CPU from spiking again.",
    "based_on": ["INC-1005", "INC-1139", "INC-1001"],
    "generated_by": "llm",
    "fallback_reason": null
  },
  "reason": null
}
```

- `similarity` is how close the ticket's text is (0–1); `score` adds the CI bonus and decides the order.
- `based_on` lists the tickets the suggestion draws on. `generated_by` is `llm` when an LLM key is set; otherwise `extractive`, which returns the tickets' recorded resolution as written. If the LLM call fails, `fallback_reason` says why.

When there is no confident suggestion, the similar tickets are still listed, `suggestion` is `null` and `reason` says why: `no_close_match`, `not_enough_matches`, `matches_disagree` or `llm_declined`.

```bash
curl -X POST http://localhost:8000/tenants/tenant-a/similar-incidents \
  -H "Content-Type: application/json" \
  -d '{"description": "printer out of toner on floor 3", "limit": 2}'
# → "confident": false, "suggestion": null, "reason": "no_close_match"
#   (closest tickets have similarity ~0.23, below the 0.40 threshold)
```

## Architecture

Each tenant has its own schema; every request runs in a transaction scoped to that schema, so one tenant's queries can't see another's data. The tables are described in [DESIGN_NOTES.md](DESIGN_NOTES.md).

The folders and layers are described in [Code structure](#code-structure). This diagram shows roughly how requests flow through them:

```mermaid
flowchart LR
    client[Client] -->|HTTP| api

    subgraph container[API container]
        api[FastAPI routers] --> services[Services]
        services -->|upload| mappers[Ingestion mappers<br/>cmdb · alpha · beta · legacy]
        services -->|search| similarity[Similarity<br/>local embedding model,<br/>ranking, resolution writers]
        mappers -->|embed on upload| similarity
        services -->|upload raw records, tenants,<br/>nearest tickets| repos[Repositories]
        mappers -->|service model| repos
        similarity -->|store embeddings| repos
    end

    subgraph pg[PostgreSQL + pgvector]
        public[(public<br/>tenant registry)]
        ta[(tenant_tenant_a<br/>tenant-a's data)]
        tb[(tenant_tenant_b<br/>tenant-b's data)]
    end

    repos --> public
    repos -->|search_path per request| ta
    repos --> tb
    similarity -.->|optional, LLM_API_KEY| llm[LLM API<br/>Groq / any OpenAI-compatible]
```

**Upload** (`POST /tenants/{slug}/upload`)
1. The mapper is chosen by `source_system`; a file already ingested (same hash) returns its earlier report.
2. In one transaction, each row is stored as a raw record, then mapped into the service model in its own savepoint, so a bad row is flagged or rejected without stopping the file.
3. After the rows, links that can now be made are completed (dependencies and ticket-to-CI links whose CI arrived later), and the upload's tickets are embedded.
4. The response is a report: counts and the issue for every flagged or rejected row.

**Similar incidents** (`POST /tenants/{slug}/similar-incidents`)
1. The optional host is resolved to a CI with the same rules as ingestion.
2. The description is host-masked and embedded; pgvector returns the nearest resolved tickets.
3. They're re-ranked with a bonus for the same CI, CI type or service.
4. A suggestion is made only if enough close matches (similarity ≥ 0.40) agree on a resolution; otherwise the response says why.
5. If an LLM is configured, it checks the matches and writes the suggestion, citing ticket ids; on any failure the recorded resolution is used.

## Design decisions and trade-offs

The design decisions made before implementation, including the stack, are in [DESIGN_NOTES.md](DESIGN_NOTES.md), and the Part 2 decisions are in [its Part 2 section](DESIGN_NOTES.md#part-2---ai-assistant). These are some other decisions that came up during implementation:

### Uploads

- **The client says which tool a file comes from** (`source_system`). I think better to be explicit than have the code guess. Differences between tenants' exports of the same tool (tenant-b's alpha columns) are recognized by the mapper from the header, so no per-tenant configuration is needed.
- **Re-uploading the same file is safe.** Each upload stores a SHA-256 hash of the file's content (unique per tenant). The same file again returns the earlier report (HTTP 200) instead of ingesting it twice; if the earlier attempt failed, it is retried using the same upload record. The same content sent as a different `source_system` is refused (409). This is based on the content rather than a client-sent idempotency key, so clients get it without doing anything. The trade-off: a re-export with any byte changed (e.g. rows in a different order) is processed again, which is harmless because uploads only add or update.
- **Modularity - all ticket sources share one ingestion path.** The three ticket formats (alpha, beta, legacy) differ only in how a row is read. Each source's mapper only does that: it turns its row into the same `ParsedIncident` (title, times, priority, status, host…), without touching the database. Everything after that is written once, in the shared `IncidentMapper` base class: detecting duplicate ticket ids, finding or creating the team, inserting or updating the ticket, linking it to its CIs, and the consistency checks. Supporting a new ticket tool therefore means writing one `parse` method.
- **Uploads only add or update.** A CI missing from a later CMDB file is left untouched, so a partial export can't remove real CIs. The trade-off: retired CIs aren't removed automatically. Some aspects of multiple uploads are considered (e.g. replacing data for an existing CI, backfilling dependencies), but this is largely left out of scope.
- **Unknown values are kept, not guessed.** A guiding principle is record what possible, but flag inconsistencies. Never guess. E.g. unmatched priority or no opened_at - add the incident, make the field null, flag the row. 

### Linking tickets to CIs

- **Hosts are normalized by a rule, not by stored aliases.** The legacy variants are regular, and a rule resolves all of them. The `alias` table is kept for the exceptions a rule can't express (renamed CIs, one-off names), added manually; matching would then be exact → alias → rule. This is left out of scope.
- **A ticket's CI link remembers how it was looked up**: the CI attribute (`match_key`: name or FQDN) and the value (`host_lookup`, e.g. `srv-db01` for legacy's `DB01`). A link left unresolved is completed by the same rule when the CMDB later adds the CI. `match_method` tells exact links (the host as written) from normalized ones, so guessed links can be reviewed.

## Data problems

### CMDB (`cmdb_assets.csv`)

Both tenants export the same format and the data is clean, apart from one real problem:

- **Dependency on a CI that doesn't exist.** In both tenants two CIs depend on `srv-db99`, which isn't in that tenant's CMDB. The dependency is kept with no target CI and the row is flagged; if a later upload adds `srv-db99`, the link is completed automatically.

Rules for problems a future export could have (none occur in today's files):

| Problem | Handling |
|---|---|
| Not UTF-8, or a required column missing | Whole file rejected (422), nothing stored |
| Wrong number of values in a row; missing `ci_id` or `name` | Row rejected |
| Same name twice in one file | Later row rejected |
| `ci_id` or `fqdn` already belongs to another CI | Row rejected |
| Empty fqdn / type / environment / service / owner_team | Stored as empty, row flagged |
| fqdn whose host isn't the CI name; `ci_id` changed for a known CI | Stored, row flagged |
| A CI depending on itself, or on the same target twice | Skipped, row flagged |
| Different case or surrounding spaces (`Partner API` vs ` partner api`) | Trimmed; treated as the same everywhere (enforced by case-insensitive unique indexes) |

A rejected row keeps only its raw record; nothing else from it is stored.

### Alpha incidents (`team_alpha_incidents.csv`)

Found in the files:

| Problem | Where | Handling |
|---|---|---|
| Different column names per tenant (`incident_id, opened_at, priority, …` vs `number, created, prio, state, ci, …`, plus `channel`) | both | Both formats supported, detected from the header. |
| Timestamps without a timezone | both | Read as local time in the tenant's timezone (Europe/Berlin, America/New_York) |
| Ambiguous local time: INC-1019 resolved at `2026-10-25 02:03:03`, inside Berlin's DST fall-back hour | tenant-a | Earlier reading (+02:00) used, row flagged |
| Priority `P0`, outside the documented `P1`..`P4` (INC-1008) | both | Priority stored as NULL, `P0` kept as raw, row flagged |
| Service names that are aliases (`dwh`, `monitoring`, `payments`, `vpn`, …), always matching the host's CMDB service | both | Not stored on the ticket (see design decisions) |
| Assignment team `service-desk` isn't in the CMDB | both | Team created; teams don't have to own CIs |
| Near-duplicate tickets (INC-1041 / INC-1112: same host and summary, same day, different status) | tenant-b | Both kept: different ids and times, recurring incidents are normal |

Every host matches a CMDB CI, and statuses agree with the resolution times. Rules for problems a future export could have:

| Problem | Handling |
|---|---|
| Not UTF-8, or a header matching no known format | Whole file rejected (422) |
| Wrong number of values; missing id, summary or host; same id twice in one file | Row rejected (the later one for duplicates) |
| Missing opened_at, priority, status or team | Stored as NULL, row flagged |
| Unreadable time, or a local time skipped by DST | Stored as NULL, row flagged |
| Unknown priority or status | Stored as NULL with the raw value, row flagged |
| Host not in the CMDB | Link kept unresolved, row flagged; linked when a CMDB upload adds the CI |
| Resolved before opened; resolved/closed without a resolution time, or open with one | Stored as given, row flagged |
| Ticket id already stored from an earlier upload | Ticket updated, its CI link replaced |

### Beta tickets (`team_beta_tickets.json`)

Found in the files:

| Problem | Where | Handling |
|---|---|---|
| Severity has 5 levels (`1`..`5`), our priority scale 4 | both | 1..4 → P1..P4, 5 → P4 (merged into the lowest); raw value kept in `priority_raw` |
| Different status vocabulary (`new`, `working`, `done`) | both | new → open, working → in_progress, done → resolved |
| Affected CIs given as FQDNs, often uppercase (`SRV-DB04.INT.BRAVO-EXAMPLE.TEST`) | both | Matched to the CI's FQDN ignoring case |
| BT-2004 affects a CI that doesn't exist (`unknown-host11.example.test` / `unknown-host22.example.test`) | both | The known CI is linked, the unknown one kept unresolved, row flagged |
| `details` repeats the title plus ". Reported by monitoring." | both | Stored as given |
| Times in epoch milliseconds | both | Read as UTC |

Rules for problems a future export could have (the rules shared with alpha apply too: duplicate ids, updates, consistency flags):

| Problem | Handling |
|---|---|
| Not UTF-8, invalid JSON, or no `tickets` list | Whole file rejected (422) |
| A ticket that isn't an object; missing `ticketId` or `title` | Ticket rejected |
| A field with the wrong type (e.g. `"severity": "3"`) | Not converted: stored as NULL, row flagged |
| Severity outside 1..5, unknown state | Stored as NULL with the raw value, row flagged |
| A date before 2000 or after the upload (e.g. seconds sent as milliseconds) | Stored, row flagged as implausible |
| No affected CIs; an entry without `ciName`; the same CI twice | Kept without links / skipped / stored once; row flagged |

### Legacy helpdesk (`legacy_helpdesk_export.csv`)

Found in the files:

| Problem | Where | Handling |
|---|---|---|
| Windows-1252, not UTF-8 (`Störung`, `gelöst`) | both | Read as Windows-1252. A file that is valid UTF-8 with non-ASCII characters is rejected (422) rather than silently misread |
| German, `;`-separated, own column names (`Ticket-Nr`, `Datum`, `Rechner`, `Beschreibung`, `Status`, `Prio`) | both | Mapped; `Bemerkung` is always empty and ignored |
| Status and priority in German | both | offen / in Bearbeitung / gelöst / geschlossen → open / in_progress / resolved / closed; kritisch / hoch / mittel / niedrig → P1..P4. Confirmed by the 13 tickets that reference an alpha incident: every pair agrees under this mapping |
| `Datum` is the only time | both | Read as the opening time in the tenant's timezone (the referenced pairs are within ~20 minutes of alpha's opening time). No resolution time, so the checks that need one are skipped |
| Hosts written many ways: `srv_db23`, `app web08`, `DB01`, `Srv-07`, `WEB13`, `SW03`, `broker02`, FQDNs, trailing spaces | both | Exact name or FQDN match first; otherwise a normalization rule (separators → `-`, abbreviations `db`/`srv` → `srv-db`, `web`/`app` → `app-web`, `sw`/`net` → `net-sw`, `mq`/`broker` → `mq-broker`, `nas` → `stor-nas`, number padded to 2 digits). Resolves every non-empty host, and agrees with the host named in the description wherever there is one. Stored as `normalized` |
| `Rechner` empty | A: 5, B: 4 | Kept without a CI link, row flagged (the host isn't guessed from the description) |
| `Datum` empty | A: 4, B: 3 | Stored as NULL, row flagged |
| `HD-5029` twice, identical | both | Later row rejected (shared duplicate rule) |
| `HD-BROKEN;31.02.2026 25:61;;;;` | both | Rejected: 6 values instead of 7 |
| `Störung:` prefix and `(siehe INC-…)` in the description | both | Title without them. The description holds only the reference, when there is one: the rest of `Beschreibung` would repeat the title |
| Tickets that are the same incident as an alpha one (`siehe INC-1112`; 10 in A, 3 in B) | both | Both kept, not linked; the reference stays in the description (see next steps) |

Assumption: the abbreviation table reflects today's naming, where e.g. `srv` only ever means a database server. If a tenant had both `srv-db01` and `srv-app01`, `Srv-01` would still map to `srv-db01`; such links are marked `normalized` for review. A dotted host that matches no CI's FQDN is left unresolved rather than linked by its host part, so an unknown domain is never matched to this tenant's CI.

Rules for problems a future export could have: unknown status or priority → NULL with the raw value, flagged; unreadable or non-existent `Datum` → NULL, flagged; a host that matches no CI → unresolved, flagged, linked when the CMDB adds it; a missing used column → whole file rejected.

## How I verified correctness

**Automated tests** They run against a real PostgreSQL (a separate `_test` database), not mocks, so the SQL, constraints, schemas and migrations are tested as they run in production.

- **The real exports.** For each source and both tenants, the actual file is uploaded and the test checks the report: row counts, and every flagged or rejected row with its reason. It also checks what was stored (CIs, dependencies, environments, services, teams, ticket fields and CI links). This is how the problems listed in [Data problems](#data-problems) are checked.

**CI** (GitHub Actions, on every pull request): lint, format check, migrations on an empty database, then the full test suite.

**Manually:**
- explored both tenants' files before writing the mappers, to find the problems listed above
- ran the whole stack with `docker compose up --build`, uploaded all files for both tenants and checked the upload reports and the stored data in the database
- queried the similar-incidents endpoint with known problems, unrelated text, host variants and invalid input, verified the LLM answer manually

**Not currently verified:**
- performance with large files or many tenants
- data from any export other than the two tenants' sample files

## Use of AI assistants

See [Approach](DESIGN_NOTES.md#approach) in the design notes.

Additionally, Claude Code:
- did evaluation to determine an appropriate confidence level for part 2
- wrote parts of the README draft

Some concrete examples of where I overrode Claude Code:
- I asked it to refactor the code structure, as I expect it to be (3-layer structure)
- it set too big of a timeout to the LLM, which could result in a bad user experience on the similarity endpoint, so I updated it
- I asked it to remove an Embedder abstraction which didn't seem needed at the moment (YAGNI principle)

Some concrete examples of thìngs I pushed it on:
- checking claims it makes against the implementation ("is completing the dependency link automatically a feature we have currently?")
- asking it to clarify design decisions (e.g. incident_embedding using incident_id as primary key)
- asking it to consider better testing to replace the existing monkey patching (ultimately left out of scope)

In the future, I would also:
- provide MD file to be clear from the start what coding standards I expect
- add a code reviewer agent

## What I did not do / next steps

### Protecting the data
- **Uploading to the wrong tenant isn't prevented.** I uploaded tenant-a's beta file into tenant-b: it was accepted and mixed the two tenants' data. Improvements, from cheapest:
  - refuse an upload whose hosts are almost all unknown to the tenant, unless the client passes a `force` option
  - make uploads two-step: return a preview of the report, and commit only once it's confirmed
  - be able to revert an upload. CIs and tickets already point to the raw record (and so the upload) they came from, which is a starting point; undoing an update would also need the previous values, which aren't kept today.
- **Flagged rows need a review workflow.** They are recorded with a reason, but nobody is notified. A real system would notify the owning team and track who reviewed each one and how it was resolved.

### Data model
- **Cross-source duplicates and references.** 13 legacy tickets reference alpha incident. We haven't modeled this relation. Tickets referencing each other is a reasonable concept in general, and could be modeled as a ticket-to-ticket link (duplicate of, related to). 
- **Aliases.** The `alias` table exists but is unused. It needs a process: e.g. when an upload introduces `prod` next to `production`, a user can flag this as an alias. A script makes `prod` an alias of `production`, moves the existing data across, and later uploads match against aliases as well as names. The same applies to CIs that were renamed or that no rule can resolve.
- **Host normalization has no ambiguity guard.** It relies on today's naming (e.g. `srv` only ever means a database server); links made this way are marked `normalized` so they can be reviewed.
- **Identifiers.** Internal ids are sequential integers. UUIDs, possibly with a type prefix Stripe-style (`ci_…`, `inc_…`), would be safer to expose and easier to recognise.

### API and operations
- **Everything is synchronous.** An upload is processed within the request, row by row, and embeddings are inserted one at a time. Big files would need background processing (return an upload id, poll for the report) and batched inserts.
- **No read API for the model.** The data can only be seen in upload reports or the database; the challenge didn't ask for one.
- **No API versioning** (e.g. `/v1/`), left out for simplicity; it would let later changes be made without breaking clients.
- **No authentication.** A real system would take the tenant from the user's token and check they may act on it, instead of trusting the slug in the URL. 

### Code
- **Explicit dependency injection.** Settings, the mapper registry, the embedder and the LLM writer are module-level singletons, so a few tests use monkeypatching. I'd inject them with FastAPI's `Depends` so tests use `dependency_overrides`, and move embedding out of the mappers into an injected indexer, so mappers only map. Currently wasn't worth spending more time on refactoring.

### AI Assistant
See [Future improvements](DESIGN_NOTES.md#future-improvements) in the design notes.
