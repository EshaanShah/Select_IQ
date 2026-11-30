"""B-12 follow-up (#41): a configurable number of photos per Groq request.

On Groq's free tier, a review request with three full contact sheets (about 34 photos) was
refused with HTTP 413: Groq's estimate of its size exceeded the whole 7,000 input-tokens-per-
minute allowance. SELECTIQ_REASONER_PHOTOS_PER_REQUEST makes requests smaller there, and can
go back to 36 on a paid tier without a code change.
"""

import math

import httpx
import pytest
from conftest import build_stack
from pydantic import ValidationError

from selectiq.api import dependencies
from selectiq.application.project_service import ProjectService
from selectiq.infrastructure.image_store import LocalImageStore
from selectiq.infrastructure.reasoners import (
    GroqBriefReasoner,
    ReasonerError,
    ReasonerRequest,
    ReasonerResponse,
    ScriptedBriefReasoner,
)
from selectiq.infrastructure.settings import Settings

GROQ_413 = (
    "Request too large for model `qwen/qwen3.8-27b` in organization `org_01abcdefghijklmnopqrstuvwx` "
    "service tier `on_demand` on input tokens per minute (ITPM): Limit 7000, Requested 7067, please "
    "reduce your message size and try again. Need more tokens? Upgrade to Dev Tier today at "
    "https://console.groq.com/settings/billing"
)


class Recording:
    provider = "scripted"
    model_name = "recording"

    def __init__(self) -> None:
        self.inner = ScriptedBriefReasoner()
        self.requests: list[ReasonerRequest] = []

    def interpret(self, request: ReasonerRequest) -> ReasonerResponse:
        self.requests.append(request)
        return self.inner.interpret(request)


@pytest.fixture
def gallery(tmp_path, project_service: ProjectService):
    service = ProjectService(
        project_service.repository,
        LocalImageStore(tmp_path, 25 * 1024 * 1024, 60_000_000),
        max_gallery_size=300,
        min_gallery_size=1,
    )

    def run(count: int, per_request: int | None) -> tuple[Recording, object]:
        reasoner = Recording()
        stack = build_stack(service, tmp_path, reasoner=reasoner)
        if per_request is not None:
            stack.interpreter.photos_per_request = per_request
        project_id = stack.analyzed_gallery(count=count)
        return reasoner, service.repository.latest_interpretation(project_id)

    return run


# --- settings ------------------------------------------------------------------------------


def test_the_default_keeps_a_kiosk_gallery_in_one_request(monkeypatch) -> None:
    monkeypatch.delenv("SELECTIQ_REASONER_PHOTOS_PER_REQUEST", raising=False)

    assert Settings(_env_file=None).reasoner_photos_per_request == 30


@pytest.mark.parametrize("value", [0, 37])
def test_photos_per_request_must_fit_three_contact_sheets(value) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, reasoner_photos_per_request=value)


def test_the_setting_reaches_the_running_interpreter(tmp_path, monkeypatch) -> None:
    for key, value in {
        "SELECTIQ_DATA_ROOT": str(tmp_path / "var"),
        "SELECTIQ_DATABASE_URL": f"sqlite:///{tmp_path / 'db.sqlite3'}",
        "SELECTIQ_MODEL_ADAPTER": "fake",
        "SELECTIQ_REASONER": "fake",
        "SELECTIQ_REASONER_PHOTOS_PER_REQUEST": "24",
    }.items():
        monkeypatch.setenv(key, value)
    dependencies.get_settings.cache_clear()
    dependencies.get_analysis_runner.cache_clear()
    try:
        assert dependencies.get_analysis_runner().interpreter.photos_per_request == 24
    finally:
        dependencies.get_analysis_runner().shutdown()
        dependencies.get_analysis_runner.cache_clear()
        dependencies.get_settings.cache_clear()


# --- request sizes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "per_request", "batches"),
    [(24, 24, 0), (30, 24, 2), (30, 30, 0), (100, 24, 5), (100, 30, 4), (100, 36, 3)],
)
def test_no_request_carries_more_photos_than_configured(gallery, count, per_request, batches) -> None:
    reasoner, latest = gallery(count, per_request)

    assert latest.status == "completed"
    assert len(latest.batches) == batches
    assert latest.calls_made == (1 if batches == 0 else 1 + batches)
    assert all(len(request.photos) <= per_request for request in reasoner.requests)
    assert all(
        len(request.contact_sheets) == math.ceil(len(request.photos) / 12)
        for request in reasoner.requests
    )
    if batches:
        assert [len(r.photos) for r in reasoner.requests if r.mode == "rubric"] == [per_request]
        reviewed = [pid for batch in latest.batches for pid in batch.photo_ids]
        assert len(reviewed) == len(set(reviewed)) == count


def test_the_budget_check_uses_the_configured_request_size(tmp_path, project_service) -> None:
    service = ProjectService(
        project_service.repository,
        LocalImageStore(tmp_path, 25 * 1024 * 1024, 60_000_000),
        max_gallery_size=300,
        min_gallery_size=1,
    )
    reasoner = Recording()
    stack = build_stack(service, tmp_path, reasoner=reasoner)
    stack.interpreter.photos_per_request = 24
    stack.interpreter.max_provider_calls = 5  # 100 photos at 24 per request need 1 + 5 = 6

    project_id = stack.analyzed_gallery(count=100)

    latest = service.repository.latest_interpretation(project_id)
    assert latest.error_code == "request_limit_reached"
    assert "needs 6 Groq requests" in latest.error_message
    assert reasoner.requests == []


# --- a request Groq refuses as too large ---------------------------------------------------


def test_a_request_too_large_for_the_tier_is_explained_without_account_details() -> None:
    reasoner = GroqBriefReasoner(
        "test-key", "qwen/qwen3.8-27b", 5,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(413, json={"error": {"message": GROQ_413}})
        ),
        sleep=lambda _: None, rate_limit_max_wait_seconds=120,
    )

    with pytest.raises(ReasonerError) as error:
        reasoner.interpret(ReasonerRequest("Peak action.", 1, (("P01", 0.1),), (b"sheet",)))

    message = str(error.value)
    assert error.value.code == "request_too_large"
    assert "org_" not in message
    assert "console.groq.com" not in message
    assert "SELECTIQ_REASONER_PHOTOS_PER_REQUEST" in message
    assert "Limit 7000, Requested 7067" in message


def test_provider_messages_never_show_the_groq_organization() -> None:
    reasoner = GroqBriefReasoner(
        "test-key", "qwen/qwen3.8-27b", 5,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                429,
                json={"error": {"message": "Rate limit reached in organization `org_01xyz` on tokens."}},
            )
        ),
        sleep=lambda _: None,
    )

    with pytest.raises(ReasonerError) as error:
        reasoner.complete("system", "brief", "screen", {"type": "object"})

    assert "org_01xyz" not in str(error.value)
    assert "Rate limit reached" in str(error.value)
