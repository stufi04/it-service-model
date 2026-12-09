"""Past incidents similar to a new one, and the resolution they suggest."""

from dataclasses import dataclass
from enum import StrEnum

from app.models.upload import SourceSystem


@dataclass(frozen=True)
class SimilarIncident:
    """A stored, resolved incident close to the query by text."""

    id: int
    external_id: str
    source: SourceSystem
    title: str
    resolution: str
    similarity: float  # cosine similarity of the texts, about -1..1
    ci_ids: tuple[int, ...]
    ci_names: tuple[str, ...]
    ci_types: tuple[str, ...]
    service_ids: tuple[int, ...]


@dataclass(frozen=True)
class RankedIncident:
    incident: SimilarIncident
    score: float  # similarity plus the CI bonus
    bonus_reason: str | None  # "same_ci", "same_ci_type", "same_service"


class NoSuggestionReason(StrEnum):
    NO_CLOSE_MATCH = "no_close_match"  # nothing is similar enough
    NOT_ENOUGH_MATCHES = "not_enough_matches"  # only one close match
    MATCHES_DISAGREE = "matches_disagree"  # close matches were resolved differently


@dataclass(frozen=True)
class Agreement:
    """The resolution the closest matches share, and the matches that share it."""

    resolution: str
    incidents: tuple[SimilarIncident, ...]


@dataclass(frozen=True)
class Suggestion:
    text: str
    based_on: tuple[str, ...]  # external ids of the incidents it draws on
    generated_by: str  # which ResolutionWriter wrote it


@dataclass(frozen=True)
class ResolvedHost:
    given: str
    ci_name: str | None  # None if it matches no CI


@dataclass(frozen=True)
class SimilarityResult:
    host: ResolvedHost | None
    similar: tuple[RankedIncident, ...]
    suggestion: Suggestion | None
    reason: NoSuggestionReason | None  # why there is no suggestion
