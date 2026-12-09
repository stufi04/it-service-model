"""Ordering the matches and deciding whether they support a suggestion.

Text similarity finds the candidates. When the query names a host that is a
known CI, tickets on the same CI, the same kind of CI or the same service move
up a little: a tie-breaker between similar texts, never enough to lift an
unrelated ticket. Only the strongest applicable bonus counts (the same CI
implies the same type and service).

A suggestion needs at least two of the top three matches to be close enough
(text similarity, without the bonus, at or above the threshold) and resolved
the same way. Otherwise the answer is "no suggestion", with the reason.
"""

from collections import Counter

from app.models.ci import Ci
from app.models.similarity import (
    Agreement,
    NoSuggestionReason,
    RankedIncident,
    SimilarIncident,
)

SAME_CI_BONUS = 0.10
SAME_CI_TYPE_BONUS = 0.05
SAME_SERVICE_BONUS = 0.03
SUGGESTION_POOL = 3  # how many of the top matches a suggestion is drawn from
MIN_AGREEING = 2  # how many of them must share a resolution


def rank(incidents: list[SimilarIncident], ci: Ci | None) -> list[RankedIncident]:
    """Best first: by similarity plus the CI bonus."""
    ranked = [_with_bonus(incident, ci) for incident in incidents]
    return sorted(ranked, key=lambda r: (-r.score, -r.incident.similarity, r.incident.id))


def _with_bonus(incident: SimilarIncident, ci: Ci | None) -> RankedIncident:
    if ci is not None:
        if ci.id in incident.ci_ids:
            return RankedIncident(incident, incident.similarity + SAME_CI_BONUS, "same_ci")
        if ci.type is not None and ci.type in incident.ci_types:
            return RankedIncident(
                incident, incident.similarity + SAME_CI_TYPE_BONUS, "same_ci_type"
            )
        if ci.service_id is not None and ci.service_id in incident.service_ids:
            return RankedIncident(
                incident, incident.similarity + SAME_SERVICE_BONUS, "same_service"
            )
    return RankedIncident(incident, incident.similarity, None)


def find_agreement(
    ranked: list[RankedIncident], threshold: float
) -> Agreement | NoSuggestionReason:
    """The resolution shared by enough close matches among the top ones, or why
    there is none."""
    close = [r.incident for r in ranked[:SUGGESTION_POOL] if r.incident.similarity >= threshold]
    if not close:
        return NoSuggestionReason.NO_CLOSE_MATCH
    if len(close) < MIN_AGREEING:
        return NoSuggestionReason.NOT_ENOUGH_MATCHES
    counts = Counter(_normalized(incident.resolution) for incident in close)
    resolution, count = counts.most_common(1)[0]
    if count < MIN_AGREEING:
        return NoSuggestionReason.MATCHES_DISAGREE
    agreeing = tuple(i for i in close if _normalized(i.resolution) == resolution)
    return Agreement(resolution=agreeing[0].resolution, incidents=agreeing)


def _normalized(resolution: str) -> str:
    return " ".join(resolution.lower().split())
