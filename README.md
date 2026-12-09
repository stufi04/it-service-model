# IT Service Model

Multi-tenant backend that ingests customer exports (CMDB and ticket tools) through an HTTP API and builds a per-tenant service model: services, configuration items, teams, tickets and how they relate.

Working notes, assumptions and the data model are in [DESIGN_NOTES.md](DESIGN_NOTES.md).

## How to run

Requirements: Docker with Docker Compose.

```bash
docker compose up --build
```

This starts PostgreSQL and the API, applies the database migrations and serves the API on http://localhost:8000.

- Interactive API docs: http://localhost:8000/docs
- Liveness check: `curl http://localhost:8000/health`
- Readiness check (database reachable): `curl http://localhost:8000/ready`

## Development

Requirements: [uv](https://docs.astral.sh/uv/) (installs Python 3.12 and all dependencies).

```bash
uv sync                      # install dependencies into .venv
docker compose up -d db      # the tests need Postgres (they use a separate <name>_test database)
uv run pytest                # run the tests
uv run ruff check .          # lint
uv run ruff format .         # format

# Run the API locally against the Dockerized database
cp .env.example .env
docker compose up -d db
uv run python -m app.migrate
uv run uvicorn app.main:app --reload
```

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
  ingestion/     one mapper per source system, and the registry that picks it
```

Queries are plain SQL run with SQLAlchemy Core's `text()` and bound parameters (no ORM, no query builder); repositories turn the rows into models.

### Migrations

There are two Alembic environments (see `alembic.ini`):

- `migrations/public`: shared tables in the `public` schema (the tenant registry).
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

Supported so far: `cmdb`, `alpha` and `beta`. `legacy` returns 501 until its mapper is built. Upload the CMDB first so tickets can be linked to their CIs (tickets uploaded earlier are linked when the CMDB arrives).

What to expect from the provided files (see [Data problems](#data-problems)):

| File | tenant-a | tenant-b |
|---|---|---|
| `cmdb_assets.csv` | 60 rows, 2 flagged | 50 rows, 2 flagged |
| `team_alpha_incidents.csv` | 150 rows, 2 flagged | 130 rows, 1 flagged |
| `team_beta_tickets.json` | 120 tickets, 1 flagged | 100 tickets, 1 flagged |

## Architecture

_TODO: overview and diagram._

## Design decisions and trade-offs

- **CIs are identified by name.** Tickets refer to hosts by name, so a CMDB upload updates the CI with the same name (ignoring case), including its `ci_id`.
- **Uploads only add or update.** A CI missing from a later CMDB file is left untouched, so a partial export can't remove real CIs. The trade-off: retired CIs aren't removed automatically.
- **A CI's dependencies are replaced** by the list in its latest row.
- **Ticket formats are detected from the header.** The client says which tool a file comes from (`source_system`); differences between tenants' exports of the same tool (tenant-b's alpha columns) are recognized by the mapper from the header, so no per-tenant configuration is needed.
- **Local timestamps use the tenant's timezone**, stored as UTC (`timestamptz`).
- **A ticket is kept even if its opening time is missing or unreadable** (`opened_at` is optional, the row flagged): for finding similar tickets, the text and resolution matter more than the date.
- **Priority is stored as a label, `P1` (highest) to `P4`.** A bare number leaves it unclear which way the scale runs; as text the labels still sort by urgency. Each source maps onto this scale.
- **Unknown values are kept, not guessed.** A priority or status outside the known scale is stored as NULL with the original in `priority_raw` / `status_raw`.
- **One shared path for all ticket sources.** Each source only parses its format into a source-neutral draft (`parse`, no database access). Storing it is written once (`IncidentMapper`): duplicate ids, team, insert or update, CI links, consistency checks. A new ticket source is a new `parse`.
- **A ticket's CI link remembers what it refers to** (`match_key`: the CI's name for alpha, its FQDN for beta), so a link left unresolved is completed by the same rule when the CMDB later adds the CI.
- **The alpha service isn't stored on the ticket.** A ticket's service comes from its CI in the CMDB; the alpha value is often an alias (`dwh`) and stays in the raw record.

_TODO: more_

## Data problems

### CMDB (`cmdb_assets.csv`)

Both tenants export the same format and the data is clean, apart from one real problem:

- **Dependency on a CI that doesn't exist.** In both tenants two CIs depend on `srv-db99`, which isn't in that tenant's CMDB (tenant-a: `mq-broker01`, `net-sw02`; tenant-b: `mq-broker01`, `net-sw03`). The dependency is kept with no target CI and the row is flagged; if a later upload adds `srv-db99`, the link is completed automatically.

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
| Different column names per tenant (`incident_id, opened_at, priority, …` vs `number, created, prio, state, ci, …`, plus `channel`) | tenant-b | Format detected from the header; `channel` stored when present |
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

## How I verified correctness

_TODO_

## Use of AI assistants

_TODO_

## What I did not do / next steps

_TODO_
