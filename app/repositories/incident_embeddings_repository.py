"""Incident vectors for the similarity search. The connection must be
tenant-scoped (tenant_transaction), whose search_path also holds pgvector's
vector type."""

from collections.abc import Sequence

from sqlalchemy import Connection, text

from app.models.similarity import SimilarIncident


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


def nearest_resolved(
    connection: Connection, vector: Sequence[float], model: str, limit: int
) -> list[SimilarIncident]:
    """The resolved incidents (those with a closing note) whose text is closest
    to the vector, most similar first, with the CIs they affect. Only vectors
    made by the same model are comparable."""
    query = text(
        "WITH nearest AS ("
        "  SELECT e.incident_id, 1 - (e.embedding <=> CAST(:vector AS vector)) AS similarity"
        "  FROM incident_embedding e JOIN incident i ON i.id = e.incident_id"
        "  WHERE i.closing_note IS NOT NULL AND e.model = :model"
        "  ORDER BY e.embedding <=> CAST(:vector AS vector) LIMIT :limit"
        ") "
        "SELECT i.id, i.external_id, i.source, i.title, i.closing_note AS resolution, "
        "n.similarity, "
        "COALESCE(array_agg(c.id) FILTER (WHERE c.id IS NOT NULL), '{}') AS ci_ids, "
        "COALESCE(array_agg(c.name) FILTER (WHERE c.id IS NOT NULL), '{}') AS ci_names, "
        "COALESCE(array_agg(DISTINCT c.type) FILTER (WHERE c.type IS NOT NULL), '{}') AS ci_types, "
        "COALESCE(array_agg(DISTINCT c.service_id) FILTER (WHERE c.service_id IS NOT NULL), '{}') "
        "AS service_ids "
        "FROM nearest n JOIN incident i ON i.id = n.incident_id "
        "LEFT JOIN incident_ci l ON l.incident_id = i.id LEFT JOIN ci c ON c.id = l.ci_id "
        "GROUP BY i.id, n.similarity ORDER BY n.similarity DESC, i.id"
    )
    params = {"vector": to_vector_literal(vector), "model": model, "limit": limit}
    return [
        SimilarIncident(
            **{
                **row,
                **{
                    key: tuple(row[key])
                    for key in ("ci_ids", "ci_names", "ci_types", "service_ids")
                },
            }
        )
        for row in connection.execute(query, params).mappings()
    ]


def to_vector_literal(vector: Sequence[float]) -> str:
    """pgvector's text form, '[0.1,0.2,...]', so no driver adapter is needed."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"
