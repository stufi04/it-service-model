"""Incident vectors for the similarity search. The connection must be
tenant-scoped (tenant_transaction), whose search_path also holds pgvector's
vector type."""

from collections.abc import Sequence

from sqlalchemy import Connection, text


def find_text_hashes(connection: Connection, incident_ids: list[int], model: str) -> dict[int, str]:
    """incident_id -> text_hash of the stored vectors made by this model."""
    query = text(
        "SELECT incident_id, text_hash FROM incident_embedding "
        "WHERE incident_id = ANY(:ids) AND model = :model"
    )
    rows = connection.execute(query, {"ids": incident_ids, "model": model})
    return {row.incident_id: row.text_hash for row in rows}


def upsert(
    connection: Connection, incident_id: int, model: str, text_hash: str, vector: Sequence[float]
) -> None:
    query = text(
        "INSERT INTO incident_embedding (incident_id, model, text_hash, embedding) "
        "VALUES (:incident_id, :model, :text_hash, CAST(:embedding AS vector)) "
        "ON CONFLICT (incident_id) DO UPDATE SET model = EXCLUDED.model, "
        "text_hash = EXCLUDED.text_hash, embedding = EXCLUDED.embedding, updated_at = now()"
    )
    connection.execute(
        query,
        {
            "incident_id": incident_id,
            "model": model,
            "text_hash": text_hash,
            "embedding": to_vector_literal(vector),
        },
    )


def to_vector_literal(vector: Sequence[float]) -> str:
    """pgvector's text form, '[0.1,0.2,...]', so no driver adapter is needed."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"
