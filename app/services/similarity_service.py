"""Finding past incidents similar to a new one and suggesting a resolution.

1. The optional host is resolved to a CI with the same rules as ingestion.
2. The description is embedded the way stored incidents are (hosts masked).
3. The nearest resolved incidents are ranked, with a small bonus for the
   same CI, CI type or service.
4. A suggestion is made only if enough close matches agree on a resolution
   (app/similarity/ranking.py); otherwise the result says why not.
5. The resolution writer phrases it, and may decline if it judges the matches
   don't apply (app/similarity/resolution_writer.py).
"""

from sqlalchemy import Connection

from app.config import get_settings
from app.db.engine import tenant_transaction
from app.ingestion.hosts import host_lookups
from app.models.ci import Ci
from app.models.incident import MatchKey
from app.models.similarity import (
    Agreement,
    NoSuggestionReason,
    ResolvedHost,
    SimilarityResult,
)
from app.models.tenant import Tenant
from app.repositories import cis_repository, incident_embeddings_repository
from app.similarity.embedder import get_embedder
from app.similarity.ranking import find_agreement, rank
from app.similarity.resolution_writer import ResolutionWriter, get_resolution_writer
from app.similarity.text import mask_hosts

# How many nearest incidents to rank. Well above the most returned (20): many
# tickets share a title, and the CI bonus must be able to pick the ones on the
# requested CI out of such a tie.
CANDIDATES = 50


def find_similar(
    tenant: Tenant,
    description: str,
    *,
    host: str | None = None,
    limit: int = 5,
    writer: ResolutionWriter | None = None,
) -> SimilarityResult:
    """writer defaults to the configured one (LLM if a key is set)."""
    embedder = get_embedder()
    with tenant_transaction(tenant.schema_name) as connection:
        ci = _find_ci(connection, host) if host else None
        known_hosts = cis_repository.list_host_names(connection)
        query_text = mask_hosts(description, [*([host] if host else []), *known_hosts])
        vector = embedder.embed([query_text])[0]
        nearest = incident_embeddings_repository.nearest_resolved(
            connection, vector, embedder.model, max(CANDIDATES, limit)
        )

    ranked = rank(nearest, ci)
    agreement = find_agreement(ranked, get_settings().similarity_threshold)
    suggestion, reason = None, agreement
    if isinstance(agreement, Agreement):
        # Outside the database transaction: the writer may call an external API.
        suggestion = (writer or get_resolution_writer()).write(description, agreement)
        reason = None if suggestion else NoSuggestionReason.LLM_DECLINED
    return SimilarityResult(
        host=ResolvedHost(given=host, ci_name=ci.name if ci else None) if host else None,
        similar=tuple(ranked[:limit]),
        suggestion=suggestion,
        reason=reason,
    )


def _find_ci(connection: Connection, host: str) -> Ci | None:
    for key, value in host_lookups(host):
        find = cis_repository.find_by_fqdn if key == MatchKey.FQDN else cis_repository.find_by_name
        if (ci := find(connection, value)) is not None:
            return ci
    return None
