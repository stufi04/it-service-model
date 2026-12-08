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

_Mappers per source are not implemented yet: uploads currently return 501._

## Architecture

_TODO: overview and diagram._

## Design decisions and trade-offs

_TODO_

## Data problems

_TODO_

## How I verified correctness

_TODO_

## Use of AI assistants

_TODO_

## What I did not do / next steps

_TODO_
