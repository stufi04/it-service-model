"""The LLM resolution writer, against a fake chat completions API (no network),
and how its answer reaches the endpoint's result."""

import json

import httpx
import pytest

from app.config import Settings
from app.models.similarity import Agreement, FallbackReason, NoSuggestionReason, SimilarIncident
from app.models.upload import SourceSystem
from app.services.similarity_service import find_similar
from app.services.tenants_service import get_tenant
from app.similarity.resolution_writer import (
    ChatCompletionsWriter,
    ExtractiveWriter,
    ResolutionWriter,
    get_resolution_writer,
)
from tests.helpers import TENANTS, upload

RESOLUTION = "Pool size increased, leaking client fixed"


def _incident(id_):
    return SimilarIncident(
        id=1, external_id=id_, source=SourceSystem.ALPHA, title="Connection pool exhausted",
        resolution=RESOLUTION, similarity=0.6, ci_ids=(1,), ci_names=("srv-db01",),
        ci_types=("database",), service_ids=(1,),
    )  # fmt: skip


AGREEMENT = Agreement(RESOLUTION, (_incident("INC-1"), _incident("BT-2")))


def _writer(handler) -> tuple[ChatCompletionsWriter, list[httpx.Request]]:
    """A writer whose HTTP calls go to handler(request) -> httpx.Response."""
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    writer = ChatCompletionsWriter(
        base_url="https://llm.example.test/v1/",
        api_key="secret",
        model="some-model",
        timeout_seconds=5,
        transport=httpx.MockTransport(record),
    )
    return writer, requests


def _answer(**answer) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})


def test_llm_suggestion_cites_the_tickets_it_was_given():
    writer, requests = _writer(lambda _: _answer(
        applies=True, suggestion=" Find the client leaking connections. ", ticket_ids=["BT-2"]
    ))  # fmt: skip

    suggestion = writer.write("too many db connections", AGREEMENT)

    assert (suggestion.text, suggestion.based_on, suggestion.generated_by) == (
        "Find the client leaking connections.",
        ("BT-2",),
        "llm",
    )
    assert suggestion.fallback_reason is None
    request = requests[0]
    assert str(request.url) == "https://llm.example.test/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer secret"
    body = json.loads(request.content)
    assert body["model"] == "some-model"
    assert body["response_format"]["json_schema"]["strict"] is True
    sent = json.loads(body["messages"][1]["content"])
    assert sent["new_incident"] == "too many db connections"
    assert [t["id"] for t in sent["past_tickets"]] == ["INC-1", "BT-2"]


def test_invented_ticket_ids_are_dropped():
    writer, _ = _writer(
        lambda _: _answer(applies=True, suggestion="Fix it.", ticket_ids=["INC-1", "INC-999"])
    )

    assert writer.write("db connections", AGREEMENT).based_on == ("INC-1",)


def test_llm_can_decline():
    writer, _ = _writer(lambda _: _answer(applies=False, suggestion="", ticket_ids=[]))

    assert writer.write("printer jammed", AGREEMENT) is None


def _timeout(request):
    raise httpx.ReadTimeout("slow", request=request)


def _unreachable(request):
    raise httpx.ConnectError("no route", request=request)


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (_timeout, FallbackReason.LLM_TIMEOUT),
        (_unreachable, FallbackReason.LLM_ERROR),
        (lambda _: httpx.Response(429), FallbackReason.LLM_RATE_LIMITED),
        (lambda _: httpx.Response(500), FallbackReason.LLM_ERROR),
        (lambda _: httpx.Response(200, json={"choices": []}), FallbackReason.LLM_INVALID_ANSWER),
        (
            lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "Sure!"}}]}),
            FallbackReason.LLM_INVALID_ANSWER,
        ),
        (lambda _: _answer(applies="yes", suggestion="x", ticket_ids=[]),
         FallbackReason.LLM_INVALID_ANSWER),
        (lambda _: _answer(applies=True, suggestion=" ", ticket_ids=["INC-1"]),
         FallbackReason.LLM_INVALID_ANSWER),
        (lambda _: _answer(applies=True, suggestion="Fix it.", ticket_ids=["INC-999"]),
         FallbackReason.LLM_INVALID_ANSWER),
    ],
)  # fmt: skip
def test_failures_fall_back_to_the_recorded_resolution(handler, reason):
    writer, _ = _writer(handler)

    suggestion = writer.write("db connections", AGREEMENT)

    assert (suggestion.text, suggestion.based_on) == (RESOLUTION, ("INC-1", "BT-2"))
    assert (suggestion.generated_by, suggestion.fallback_reason) == ("extractive", reason)


def test_writer_is_chosen_by_whether_a_key_is_set():
    assert isinstance(get_resolution_writer(Settings(llm_api_key=None)), ExtractiveWriter)
    assert isinstance(get_resolution_writer(Settings(llm_api_key="")), ExtractiveWriter)
    llm = get_resolution_writer(Settings(llm_api_key="key", llm_model="m"))
    assert isinstance(llm, ChatCompletionsWriter)
    assert llm.model == "m"


# --- Through the service ----------------------------------------------------------


class DecliningWriter(ResolutionWriter):
    name = "declining"

    def write(self, description, agreement):
        return None


def test_declined_suggestion_is_reported_as_llm_declined(client, db):
    client.post("/tenants", json=TENANTS["tenant-a"])
    header = (
        "incident_id,opened_at,priority,status,host,service,summary,resolution,"
        "assignment_group,resolved_at"
    )
    rows = [
        f"INC-{n},2026-08-24 03:07:53,P3,Closed,srv-db01,Partner API,High CPU on srv-db01,"
        f'"{RESOLUTION}",db-team,2026-08-24 09:17:53'
        for n in (1, 2)
    ]
    upload(client, "\n".join([header, *rows, ""]).encode(), source="alpha")
    tenant = get_tenant("tenant-a")

    agreed = find_similar(tenant, "High CPU on the database server")
    declined = find_similar(tenant, "High CPU on the database server", writer=DecliningWriter())

    assert agreed.suggestion is not None and agreed.reason is None
    assert (declined.suggestion, declined.reason) == (None, NoSuggestionReason.LLM_DECLINED)
    assert declined.similar == agreed.similar  # the matches are still shown
