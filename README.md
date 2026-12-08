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
uv run pytest                # run the tests
uv run ruff check .          # lint
uv run ruff format .         # format

# Run the API locally against the Dockerized database
cp .env.example .env
docker compose up -d db
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

## How to try it

_TODO: example requests (create tenants, upload all files)._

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
