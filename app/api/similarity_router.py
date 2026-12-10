from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import get_tenant_or_404
from app.models.similarity import (
    FallbackReason,
    NoSuggestionReason,
    RankedIncident,
    SimilarityResult,
)
from app.models.tenant import Tenant
from app.models.upload import SourceSystem
from app.services.similarity_service import find_similar

router = APIRouter(prefix="/tenants/{slug}", tags=["similarity"])


class SimilarIncidentsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    description: str = Field(
        min_length=1,
        max_length=5000,
        description="The new incident, in free text.",
        examples=["Database server CPU pegged at 100%"],
    )
    host: str | None = Field(
        default=None,
        min_length=1,
        description="The affected host, if known (name, FQDN or a legacy-style name like DB01). "
        "Tickets on the same CI, CI type or service rank slightly higher.",
        examples=["srv-db01"],
    )
    limit: int = Field(default=5, ge=1, le=20, description="How many similar tickets to return.")


class HostOut(BaseModel):
    given: str
    ci: str | None = Field(description="The CI it resolved to; null if none.")


class SimilarTicketOut(BaseModel):
    id: str
    source: SourceSystem
    title: str
    resolution: str
    cis: list[str]
    similarity: float = Field(description="Text similarity, about 0 (unrelated) to 1 (same).")
    score: float = Field(description="Similarity plus the bonus used for ordering.")
    bonus: str | None = Field(description="same_ci, same_ci_type or same_service, if any.")

    @classmethod
    def from_ranked(cls, ranked: RankedIncident) -> "SimilarTicketOut":
        incident = ranked.incident
        return cls(
            id=incident.external_id,
            source=incident.source,
            title=incident.title,
            resolution=incident.resolution,
            cis=list(incident.ci_names),
            similarity=round(incident.similarity, 3),
            score=round(ranked.score, 3),
            bonus=ranked.bonus_reason,
        )


class SuggestionOut(BaseModel):
    text: str
    based_on: list[str] = Field(description="Ids of the tickets the suggestion draws on.")
    generated_by: str = Field(
        description="llm, or extractive: the recorded resolution of those tickets."
    )
    fallback_reason: FallbackReason | None = Field(
        description="Why it is extractive although an LLM is configured (timeout, rate "
        "limit, error, invalid answer); null otherwise."
    )


class SimilarIncidentsOut(BaseModel):
    host: HostOut | None
    similar_tickets: list[SimilarTicketOut]
    confident: bool
    suggestion: SuggestionOut | None
    reason: NoSuggestionReason | None = Field(
        description="Why there is no suggestion: no_close_match, not_enough_matches, "
        "matches_disagree or llm_declined (the LLM judged the matches don't apply)."
    )

    @classmethod
    def from_result(cls, result: SimilarityResult) -> "SimilarIncidentsOut":
        suggestion = result.suggestion
        return cls(
            host=HostOut(given=result.host.given, ci=result.host.ci_name) if result.host else None,
            similar_tickets=[SimilarTicketOut.from_ranked(r) for r in result.similar],
            confident=suggestion is not None,
            suggestion=SuggestionOut(
                text=suggestion.text,
                based_on=list(suggestion.based_on),
                generated_by=suggestion.generated_by,
                fallback_reason=suggestion.fallback_reason,
            )
            if suggestion
            else None,
            reason=result.reason,
        )


@router.post("/similar-incidents")
def similar_incidents(
    tenant: Annotated[Tenant, Depends(get_tenant_or_404)], query: SimilarIncidentsQuery
) -> SimilarIncidentsOut:
    """Past resolved tickets of this tenant most similar to a new incident, and
    a suggested resolution when enough close tickets agree on one. When they
    don't, `suggestion` is null and `reason` says why."""
    result = find_similar(tenant, query.description, host=query.host, limit=query.limit)
    return SimilarIncidentsOut.from_result(result)
