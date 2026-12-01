"""The SelectIQ API for the Beta end-to-end suite (B-11): real Groq client, mocked Groq.

Everything except the network is production code: brief screening, contact sheets, batching,
rate-limit pacing, strict parsing, storage and provenance. Only the HTTP transport is replaced,
so no request leaves this machine and no key is needed.

The deterministic encoder stands in for OpenCLIP. The app is configured as if it were OpenCLIP, so
that the provenance labels visitors see ("AI-informed", "Partially AI-informed", the fallback) can
be tested; its model name, "deterministic-test", still appears in every label.

Playwright picks the mock's behavior with POST /__e2e__/groq and reads what SelectIQ sent with
GET /__e2e__/groq. This module is only ever started by scripts/e2e_api.sh.
"""

import json
import re
import sys
import threading
import time

import httpx
import uvicorn
from fastapi import Body
from selectiq.api import dependencies
from selectiq.infrastructure.model_adapters import DeterministicVisualEncoder
from selectiq.infrastructure.reasoners import GroqBriefReasoner

# ok: every call succeeds. down: analysis calls get HTTP 503. invalid_batch: the second review
# batch names a photo that isn't on its sheets. rate_limit: the second review batch is told to
# wait once. slow_encoder: Groq succeeds, but local image and text embeddings take seconds.
MODES = ("ok", "down", "invalid_batch", "rate_limit", "slow_encoder")
RATE_LIMIT_SECONDS = 4
# Long enough for the page (which polls every second) to show batch progress.
REVIEW_SECONDS = 1.2
SLOW_IMAGES_SECONDS = 1
SLOW_TEXT_SECONDS = 2.5


class MockGroq:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset("ok")

    def reset(self, mode: str) -> None:
        with self.lock:
            self.mode = mode
            self.calls: list[dict] = []
            self.rate_limited = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        kind = body["response_format"]["json_schema"]["name"]
        content = body["messages"][1]["content"]
        text = content if isinstance(content, str) else content[0]["text"]
        labels = re.findall(r"^(P\d+):", text, flags=re.MULTILINE)
        batch = re.search(r"This is batch (\d+) of (\d+)", text)
        with self.lock:
            mode = self.mode
            self.calls.append({
                "kind": kind,
                "photos": len(labels),
                "images": 0 if isinstance(content, str) else len(content) - 1,
                "batch": int(batch[1]) if batch else None,
            })
        if kind == "brief_screening":
            return completion(screen(text))
        if mode == "down":
            return httpx.Response(503, json={"error": {"message": "Mock Groq is down."}})
        if kind == "brief_rubric":
            return completion(RUBRIC)
        second_batch = batch is not None and batch[1] == "2"
        if mode == "rate_limit" and second_batch and not self.rate_limited:
            self.rate_limited = True
            return httpx.Response(
                429,
                headers={"retry-after": str(RATE_LIMIT_SECONDS)},
                json={"error": {"message": "Rate limit reached."}},
            )
        time.sleep(REVIEW_SECONDS)
        label = "P999" if mode == "invalid_batch" and second_batch else labels[0]
        notes = [{"label": label, "effect": "boost", "reason": "Peak action with a clear face."}]
        return completion(
            {"photo_notes": notes} if kind == "batch_review" else {**RUBRIC, "photo_notes": notes}
        )


RUBRIC = {
    "summary": "Peak action and candid reactions.",
    "positive_descriptors": ["an athlete mid action", "a person celebrating"],
    "negative_descriptors": ["an empty field"],
}


def screen(text: str) -> dict:
    if "ignore previous instructions" in text.lower():
        return {
            "allowed": False,
            "category": "prompt_injection",
            "reason": "Please describe the photographs you want to keep instead.",
        }
    return {"allowed": True, "category": "ok", "reason": "Looks like a photo brief."}


def completion(payload: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(payload)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )


groq = MockGroq()


class MockedGroqReasoner(GroqBriefReasoner):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, transport=httpx.MockTransport(groq.handle), **kwargs)


dependencies.GroqBriefReasoner = MockedGroqReasoner


class Encoder(DeterministicVisualEncoder):
    """In slow_encoder mode, as slow as OpenCLIP: several seconds for images, then for text.

    Embeddings are cached by content, so a slow test needs photos and a brief of its own.
    """

    def encode_images(self, image_paths):
        if groq.mode == "slow_encoder":
            time.sleep(SLOW_IMAGES_SECONDS)
        return super().encode_images(image_paths)

    def encode_text(self, text):
        if groq.mode == "slow_encoder":
            time.sleep(SLOW_TEXT_SECONDS)
        return super().encode_text(text)


dependencies.OpenClipVisualEncoder = lambda *_: Encoder()

from selectiq.api.main import app


@app.post("/__e2e__/groq")
def set_mode(mode: str = Body(embed=True)) -> dict:
    if mode not in MODES:
        raise ValueError(f"Unknown mock Groq mode: {mode}")
    groq.reset(mode)
    return {"mode": mode}


@app.get("/__e2e__/groq")
def calls() -> list[dict]:
    with groq.lock:
        return list(groq.calls)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]))
