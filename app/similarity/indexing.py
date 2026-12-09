"""Keeping incident vectors up to date as tickets are uploaded."""

from sqlalchemy import Connection

from app.repositories import cis_repository, incident_embeddings_repository, incidents_repository
from app.similarity.embedder import get_embedder
from app.similarity.text import incident_text, mask_hosts, text_hash


def embed_upload_incidents(connection: Connection, upload_id: int) -> int:
    """Embed the incidents this upload created or changed. Incidents whose text
    (after masking) and model are unchanged keep their vector. Returns how many
    were embedded."""
    incidents = incidents_repository.find_texts_for_upload(connection, upload_id)
    if not incidents:
        return 0
    embedder = get_embedder()
    known_hosts = cis_repository.list_host_names(connection)
    stored = incident_embeddings_repository.find_text_hashes(
        connection, [incident.id for incident in incidents], embedder.model
    )

    pending = []  # (incident id, text, hash)
    for incident in incidents:
        text = mask_hosts(
            incident_text(incident.title, incident.description), [*incident.hosts, *known_hosts]
        )
        digest = text_hash(text)
        if stored.get(incident.id) != digest:
            pending.append((incident.id, text, digest))
    if not pending:
        return 0

    vectors = embedder.embed([text for _, text, _ in pending])
    for (incident_id, _, digest), vector in zip(pending, vectors, strict=True):
        incident_embeddings_repository.upsert(
            connection, incident_id, embedder.model, digest, vector
        )
    return len(pending)
