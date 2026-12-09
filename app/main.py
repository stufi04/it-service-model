from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api import similarity_router, tenants_router, uploads_router
from app.db.engine import get_engine

app = FastAPI(
    title="IT Service Model",
    description="Builds a per-tenant service model from customer exports.",
    version="0.1.0",
)
app.include_router(tenants_router.router)
app.include_router(uploads_router.router)
app.include_router(similarity_router.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness: the API process is up. Does not touch the database."""
    return {"status": "ok"}


@app.get("/ready", tags=["ops"])
def ready() -> JSONResponse:
    """Readiness: the API can reach the database."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return JSONResponse(content={"status": "ok"})
