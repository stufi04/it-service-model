"""Ranking matches and deciding whether they support a suggestion (no database)."""

from datetime import UTC, datetime

import pytest

from app.models.ci import Ci
from app.models.similarity import Agreement, NoSuggestionReason, SimilarIncident
from app.models.upload import SourceSystem
from app.similarity.ranking import find_agreement, rank
from app.similarity.resolution_writer import ExtractiveWriter

THRESHOLD = 0.40
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _incident(id_, similarity, resolution="Query killed", ci_ids=(), ci_types=(), services=()):
    return SimilarIncident(
        id=id_,
        external_id=f"INC-{id_}",
        source=SourceSystem.ALPHA,
        title="High CPU",
        resolution=resolution,
        similarity=similarity,
        ci_ids=tuple(ci_ids),
        ci_names=(),
        ci_types=tuple(ci_types),
        service_ids=tuple(services),
    )


def _ci(id_=1, type_="database", service_id=7):
    return Ci(id=id_, external_id="CI-1", name="srv-db01", fqdn=None, type=type_, env_id=None,
              service_id=service_id, team_id=None, raw_record_id=1, created_at=NOW,
              updated_at=NOW, deleted_at=None)  # fmt: skip


# --- rank -------------------------------------------------------------------------


def test_rank_without_a_ci_orders_by_similarity():
    ranked = rank([_incident(1, 0.5), _incident(2, 0.7), _incident(3, 0.6)], None)

    assert [r.incident.id for r in ranked] == [2, 3, 1]
    assert [r.bonus_reason for r in ranked] == [None, None, None]


def test_rank_applies_only_the_strongest_bonus():
    ci = _ci()
    ranked = rank(
        [
            _incident(1, 0.50, ci_ids=[1], ci_types=["database"], services=[7]),
            _incident(2, 0.50, ci_types=["database"], services=[7]),
            _incident(3, 0.50, services=[7]),
            _incident(4, 0.50, ci_types=["web"], services=[8]),
        ],
        ci,
    )

    assert [(r.incident.id, r.bonus_reason, round(r.score, 2)) for r in ranked] == [
        (1, "same_ci", 0.60),
        (2, "same_ci_type", 0.55),
        (3, "same_service", 0.53),
        (4, None, 0.50),
    ]


def test_bonus_breaks_ties_but_does_not_lift_an_unrelated_ticket():
    ranked = rank([_incident(1, 0.80), _incident(2, 0.30, ci_ids=[1])], _ci())

    assert [r.incident.id for r in ranked] == [1, 2]


# --- find_agreement ------------------------------------------------------------------


def test_agreement_on_the_resolution_of_close_matches():
    ranked = rank(
        [
            _incident(1, 0.6),
            _incident(2, 0.5, "query  KILLED"),
            _incident(3, 0.45, "Disk replaced"),
        ],
        None,
    )

    agreement = find_agreement(ranked, THRESHOLD)

    assert agreement == Agreement(
        resolution="Query killed", incidents=(ranked[0].incident, ranked[1].incident)
    )


@pytest.mark.parametrize(
    ("similarities_and_resolutions", "reason"),
    [
        ([(0.39, "A"), (0.35, "A"), (0.30, "A")], NoSuggestionReason.NO_CLOSE_MATCH),
        ([], NoSuggestionReason.NO_CLOSE_MATCH),
        # Only one close match; the weak ones don't count, even if they agree.
        ([(0.60, "A"), (0.30, "A"), (0.20, "A")], NoSuggestionReason.NOT_ENOUGH_MATCHES),
        ([(0.60, "A"), (0.55, "B"), (0.50, "C")], NoSuggestionReason.MATCHES_DISAGREE),
    ],
)
def test_no_agreement(similarities_and_resolutions, reason):
    incidents = [_incident(i, s, r) for i, (s, r) in enumerate(similarities_and_resolutions)]

    assert find_agreement(rank(incidents, None), THRESHOLD) == reason


def test_only_the_top_three_are_considered():
    incidents = [_incident(1, 0.9, "A"), _incident(2, 0.8, "B"), _incident(3, 0.7, "C"),
                 _incident(4, 0.6, "A")]  # fmt: skip

    assert find_agreement(rank(incidents, None), THRESHOLD) == NoSuggestionReason.MATCHES_DISAGREE


def test_threshold_uses_text_similarity_not_the_boosted_score():
    """A CI bonus can't make a weak text match count as close."""
    ranked = rank([_incident(1, 0.35, ci_ids=[1]), _incident(2, 0.35, ci_ids=[1])], _ci())

    assert ranked[0].score > THRESHOLD
    assert find_agreement(ranked, THRESHOLD) == NoSuggestionReason.NO_CLOSE_MATCH


# --- ExtractiveWriter ------------------------------------------------------------------


def test_extractive_writer_suggests_the_shared_resolution():
    agreement = Agreement("Query killed", (_incident(1, 0.6), _incident(2, 0.5)))

    suggestion = ExtractiveWriter().write("CPU is high", agreement)

    assert (suggestion.text, suggestion.based_on, suggestion.generated_by) == (
        "Query killed",
        ("INC-1", "INC-2"),
        "extractive",
    )
