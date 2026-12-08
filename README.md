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

_TODO: uploading the files._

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
