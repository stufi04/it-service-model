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

Supported so far: `cmdb`. The ticket sources (`alpha`, `beta`, `legacy`) return 501 until their mappers are built.

For each tenant's `cmdb_assets.csv` the report shows all rows stored and 2 rows flagged (see [Data problems](#data-problems)).

## Architecture

_TODO: overview and diagram._

## Design decisions and trade-offs

- **CIs are identified by name.** Tickets refer to hosts by name, so a CMDB upload updates the CI with the same name (ignoring case), including its `ci_id`.
- **Uploads only add or update.** A CI missing from a later CMDB file is left untouched, so a partial export can't remove real CIs. The trade-off: retired CIs aren't removed automatically.
- **A CI's dependencies are replaced** by the list in its latest row.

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

## How I verified correctness

_TODO_

## Use of AI assistants

_TODO_

## What I did not do / next steps

_TODO_
