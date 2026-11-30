"""B-12 (#41): wait out Groq's per-minute rate limit instead of failing the request.

Each three-sheet request uses about 4.5k of the free tier's 7k input tokens per minute, so
back-to-back batch requests are answered with HTTP 429 and a retry-after. Analysis calls now
wait as long as Groq asks, within a per-call budget, and report each wait so the UI can say so.
"""

from dataclasses import replace

import httpx
import pytest

from selectiq.api.dependencies import build_reasoner
from selectiq.infrastructure.reasoners import (
    GroqBriefReasoner,
    ReasonerError,
    ReasonerRequest,
    rate_limit_delay,
)
from selectiq.infrastructure.settings import Settings

REQUEST = ReasonerRequest(
    brief="Peak action.",
    target=2,
    photos=(("P01", 0.2), ("P02", 0.1)),
    contact_sheets=(b"\xff\xd8sheet",),
)


def completion() -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})


def limited(headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        429,
        headers=headers or {},
        json={"error": {"message": "Rate limit reached for tokens per minute (TPM)."}},
    )


class Clock:
    def __init__(self) -> None:
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


def groq(responses, clock: Clock, budget: float = 120) -> tuple[GroqBriefReasoner, list]:
    queue = iter(responses)
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return next(queue)

    reasoner = GroqBriefReasoner(
        "test-key", "qwen/qwen3.8-27b", 5, transport=httpx.MockTransport(handler),
        sleep=clock.sleep, rate_limit_max_wait_seconds=budget,
    )
    return reasoner, calls


def test_waits_as_long_as_groq_asks_beyond_the_old_ten_second_cap() -> None:
    clock = Clock()
    reasoner, calls = groq([limited({"retry-after": "34"}), completion()], clock)

    assert reasoner.interpret(REQUEST).content == "{}"
    assert clock.slept == [34.0]
    assert len(calls) == 2


def test_rate_limit_waits_do_not_use_up_the_transient_retries() -> None:
    clock = Clock()
    responses = [limited({"retry-after": "20"})] * 4 + [completion()]
    reasoner, calls = groq(responses, clock)  # max_retries stays at its default of 2

    assert reasoner.interpret(REQUEST).content == "{}"
    assert clock.slept == [20.0, 20.0, 20.0, 20.0]
    assert len(calls) == 5


def test_each_wait_is_reported_to_the_request() -> None:
    clock, reported = Clock(), []
    reasoner, _ = groq([limited({"retry-after": "12"}), limited({"retry-after": "8.5"}), completion()], clock)

    reasoner.interpret(replace(REQUEST, on_rate_limit_wait=reported.append))

    assert reported == [12.0, 8.5]


def test_a_wait_beyond_the_budget_fails_at_once_with_groqs_message() -> None:
    clock = Clock()
    reasoner, calls = groq([limited({"retry-after": "50"})] * 3 + [completion()], clock, budget=120)

    with pytest.raises(ReasonerError) as error:
        reasoner.interpret(REQUEST)

    assert error.value.code == "rate_limited"
    assert clock.slept == [50.0, 50.0]  # a third 50 s wait would exceed 120 s
    assert "tokens per minute" in str(error.value)
    assert "waited 100 s" in str(error.value)
    assert len(calls) == 3


def test_the_token_reset_header_is_used_when_retry_after_is_missing() -> None:
    clock = Clock()
    reasoner, _ = groq([limited({"x-ratelimit-reset-tokens": "1m2.5s"}), completion()], clock)

    reasoner.interpret(REQUEST)

    assert clock.slept == [62.5]


def test_without_any_hint_the_wait_backs_off_within_the_budget() -> None:
    clock = Clock()
    reasoner, _ = groq([limited()] * 3 + [completion()], clock)

    reasoner.interpret(REQUEST)

    assert clock.slept == [5.0, 10.0, 20.0]


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"retry-after": "7"}, 7.0),
        ({"retry-after": "0.4"}, 0.4),
        ({"x-ratelimit-reset-tokens": "7.66s"}, 7.66),
        ({"x-ratelimit-reset-tokens": "2m"}, 120.0),
        ({"x-ratelimit-reset-tokens": "450ms"}, 0.45),
        ({"retry-after": "soon"}, None),
        ({}, None),
    ],
)
def test_groq_rate_limit_hints_are_parsed(headers, expected) -> None:
    assert rate_limit_delay(httpx.Headers(headers)) == expected


def test_the_brief_screener_path_keeps_its_short_retries() -> None:
    """Screening answers a live HTTP request, so it must not wait out a long rate limit."""
    clock = Clock()
    reasoner, calls = groq([limited({"retry-after": "40"})] * 3, clock)

    with pytest.raises(ReasonerError) as error:
        reasoner.complete("system", "brief", "screen", {"type": "object"})

    assert error.value.code == "rate_limited"
    assert clock.slept == [10.0, 10.0]
    assert len(calls) == 3


def test_the_wait_budget_is_configurable(monkeypatch) -> None:
    monkeypatch.delenv("SELECTIQ_REASONER_RATE_LIMIT_MAX_WAIT_SECONDS", raising=False)
    assert Settings(_env_file=None).reasoner_rate_limit_max_wait_seconds == 120

    monkeypatch.setenv("SELECTIQ_REASONER_RATE_LIMIT_MAX_WAIT_SECONDS", "45")
    settings = Settings(_env_file=None, groq_api_key="k", reasoner="groq")

    assert settings.reasoner_rate_limit_max_wait_seconds == 45
    assert build_reasoner(settings).rate_limit_max_wait_seconds == 45


def test_repeated_zero_second_hints_still_end_within_the_budget() -> None:
    clock = Clock()
    reasoner, calls = groq([limited({"retry-after": "0"})] * 50, clock, budget=5)

    with pytest.raises(ReasonerError) as error:
        reasoner.interpret(REQUEST)

    assert error.value.code == "rate_limited"
    assert clock.slept == [1.0] * 5
    assert len(calls) == 6
