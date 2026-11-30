"""B-12 (#41): a rate-limited batch review finishes on its own instead of ending partial.

Drives the real GroqBriefReasoner over a mocked HTTP transport (no network, no real sleeps).
"""

import json

import httpx
import pytest
from conftest import build_stack
from fastapi.testclient import TestClient

from selectiq.api.main import create_app
from selectiq.api.routes.projects import analysis_service as analysis_dependency
from selectiq.api.routes.projects import project_service as project_dependency
from selectiq.application.analysis_service import AnalysisService
from selectiq.application.project_service import ProjectService
from selectiq.infrastructure.image_store import LocalImageStore
from selectiq.infrastructure.reasoners import GroqBriefReasoner

RUBRIC = {
    "summary": "Favor decisive action.",
    "positive_descriptors": ["an athlete in peak action"],
    "negative_descriptors": ["an empty field"],
}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0


class MockGroq:
    """Groq with a per-minute token budget, on a simulated clock.

    `throttle` maps "after this many successful requests" to how many seconds the token budget
    stays empty. Like the real service, every request before that time is answered with 429
    and the remaining wait; a retry sent too early is refused again.
    """

    def __init__(self, clock: Clock, throttle: dict[int, float]) -> None:
        self.clock = clock
        self.throttle = dict(throttle)
        self.blocked_until = 0.0
        self.successes = 0
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        kind = json.loads(request.content)["response_format"]["json_schema"]["name"]
        self.calls.append(kind)
        if self.successes in self.throttle:
            self.blocked_until = self.clock.now + self.throttle.pop(self.successes)
        if self.clock.now < self.blocked_until:
            return httpx.Response(
                429,
                headers={"retry-after": f"{self.blocked_until - self.clock.now:g}"},
                json={"error": {"message": "Rate limit reached for tokens per minute (TPM)."}},
            )
        self.successes += 1
        body = {
            "brief_rubric": RUBRIC,
            "batch_review": {"photo_notes": []},
            "brief_interpretation": {**RUBRIC, "photo_notes": []},
        }[kind]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(body)}}],
                "usage": {"prompt_tokens": 4500, "completion_tokens": 120},
            },
        )


class Sleeper:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.slept: list[float] = []
        self.during: list = []
        self.probe = None

    def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)
        if self.probe:
            self.during.append(self.probe())
        self.clock.now += seconds


@pytest.fixture
def large(tmp_path, project_service: ProjectService):
    service = ProjectService(
        project_service.repository,
        LocalImageStore(tmp_path, 25 * 1024 * 1024, 60_000_000),
        max_gallery_size=300,
        min_gallery_size=1,
    )

    def make(throttle: dict[int, float], budget: float = 120, max_calls: int = 20):
        clock = Clock()
        groq, sleeper = MockGroq(clock, throttle), Sleeper(clock)
        reasoner = GroqBriefReasoner(
            "test-key", "qwen/qwen3.8-27b", 5, transport=httpx.MockTransport(groq.handler),
            sleep=sleeper, rate_limit_max_wait_seconds=budget,
        )
        stack = build_stack(service, tmp_path, reasoner=reasoner)
        stack.interpreter.max_provider_calls = max_calls
        return stack, groq, sleeper

    return make


def test_a_rate_limited_second_batch_completes_without_user_action(large) -> None:
    stack, groq, sleeper = large({1: 30})  # the budget is empty for 30 s after the rubric

    project_id = stack.analyzed_gallery(count=37)

    latest = stack.projects.repository.latest_interpretation(project_id)
    assert latest.status == "completed"
    assert [batch.status for batch in latest.batches] == ["completed", "completed"]
    assert sleeper.slept == [30.0]
    assert groq.calls == ["brief_rubric", "batch_review", "batch_review", "batch_review"]


def test_rate_limit_waits_do_not_count_against_the_request_budget(large) -> None:
    stack, _, sleeper = large({1: 30, 2: 20}, max_calls=3)  # 1 rubric + 2 batches = exactly 3

    project_id = stack.analyzed_gallery(count=37)

    latest = stack.projects.repository.latest_interpretation(project_id)
    assert latest.status == "completed"
    assert latest.calls_made == 3
    assert sleeper.slept == [30.0, 20.0]


def test_a_wait_beyond_the_budget_still_ends_partial_with_groqs_message(large) -> None:
    stack, _, sleeper = large({1: 90}, budget=60)

    project_id = stack.analyzed_gallery(count=37)

    latest = stack.projects.repository.latest_interpretation(project_id)
    assert latest.status == "partial"
    assert {batch.error_code for batch in latest.batches} == {"rate_limited"}
    assert all("tokens per minute" in batch.error_message for batch in latest.batches)
    assert sleeper.slept == []


def test_the_wait_is_visible_while_it_happens_and_cleared_after(large) -> None:
    stack, _, sleeper = large({1: 30})
    seen = {}

    class Runner:
        interpreter = stack.interpreter

        @staticmethod
        def is_active(project_id: str) -> bool:
            return True

    def probe():
        project_id = seen["project"]
        view = AnalysisService(stack.projects.repository, Runner()).interpretation(project_id)
        return view.status, view.rate_limit_wait_seconds, view.review_batches_total

    original = stack.projects.create_project

    def remember():
        project = original()
        seen["project"] = project.id
        return project

    stack.projects.create_project = remember
    sleeper.probe = probe

    project_id = stack.analyzed_gallery(count=37)

    assert sleeper.during == [("running", 30, 2)]
    assert stack.interpreter.rate_limit_wait(project_id) is None


def test_the_api_reports_the_rate_limit_wait(large, project_service) -> None:
    stack, _, sleeper = large({1: 42})
    responses = []

    class Runner:
        interpreter = stack.interpreter

        @staticmethod
        def is_active(project_id: str) -> bool:
            return True

    app = create_app()
    app.dependency_overrides[project_dependency] = lambda: stack.projects
    app.dependency_overrides[analysis_dependency] = lambda: AnalysisService(
        stack.projects.repository, Runner()
    )
    client = TestClient(app)
    project = stack.projects.create_project()
    stack.projects.create_project = lambda: project
    sleeper.probe = lambda: responses.append(
        client.get(f"/projects/{project.id}/interpretation").json()
    )

    stack.analyzed_gallery(count=37)

    assert len(responses) == 1
    assert responses[0]["status"] == "running"
    assert responses[0]["rateLimitWaitSeconds"] == 42


def test_galleries_that_fit_one_request_also_wait_instead_of_failing(large) -> None:
    stack, groq, sleeper = large({0: 15})

    project_id = stack.analyzed_gallery(count=20)

    latest = stack.projects.repository.latest_interpretation(project_id)
    assert latest.status == "completed"
    assert latest.batches == ()
    assert sleeper.slept == [15.0]
    assert groq.calls == ["brief_interpretation", "brief_interpretation"]
