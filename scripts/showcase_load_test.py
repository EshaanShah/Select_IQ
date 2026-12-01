#!/usr/bin/env python3
"""B-15 (#44): event-day load test. Several phones run a whole cull at the same time.

Each simulated visitor is its own browser (its own visitor cookie). It creates a cull,
imports the photos, saves a brief, runs analysis, waits for the AI interpretation, and
generates the proposal. The script reports per-step times and any failure.

Run it against the deployed public HTTPS URL to rehearse the showcase (real OpenCLIP and Groq):

  backend/.venv/bin/python scripts/showcase_load_test.py --base-url https://<public-host> \\
      --visitors 5 --photos 20

By default the photos are synthetic 1600x1200 JPEGs. --photos-dir uses real JPEGs instead
(for example a sample gallery); they are only uploaded to the server you name. Each run
creates culls that belong to the script's visitors; clear them afterwards with
scripts/clear_visitor_projects.py.
"""

import argparse
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

BRIEF = "Peak action and candid celebration; skip empty frames and near-duplicates."
FINISHED_INTERPRETATION = {"completed", "partial", "failed"}


@dataclass
class VisitorResult:
    visitor: int
    project_id: str | None = None
    steps: dict[str, float] = field(default_factory=dict)
    total_seconds: float = 0.0
    interpretation: str | None = None
    selected: int | None = None
    max_provider_wait_seconds: int = 0
    failed_step: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.failed_step is None


class StepFailed(Exception):
    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step


def synthetic_photos(count: int, seed: int = 0) -> list[tuple[str, bytes]]:
    photos = []
    for index in range(count):
        tone = (seed * 53 + index * 29) % 200
        image = Image.new("RGB", (1600, 1200), (40 + tone // 2, 90, 160 - tone // 3))
        draw = ImageDraw.Draw(image)
        offset = (index * 97) % 900
        draw.ellipse((200 + offset, 300, 600 + offset, 700), fill=(230, 200 - tone // 2, 60))
        draw.rectangle((0, 900, 1600, 1200), fill=(60, 120 + tone // 4, 70))
        output = BytesIO()
        image.save(output, format="JPEG", quality=85)
        photos.append((f"visitor{seed}-frame-{index:02d}.jpg", output.getvalue()))
    return photos


def photos_from(directory: Path, count: int) -> list[tuple[str, bytes]]:
    files = sorted(p for p in directory.iterdir() if p.suffix.lower() in {".jpg", ".jpeg"})[:count]
    if len(files) < count:
        raise SystemExit(f"{directory} has only {len(files)} JPEGs; {count} requested.")
    return [(path.name, path.read_bytes()) for path in files]


def _check(response: httpx.Response, step: str, expected: tuple[int, ...]) -> dict:
    if response.status_code not in expected:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text[:200]
        raise StepFailed(step, f"HTTP {response.status_code}: {detail}")
    return response.json() if response.content else {}


def _wait(step: str, deadline: float, poll_interval: float, done: Callable[[], bool]) -> None:
    while not done():
        if time.monotonic() > deadline:
            raise StepFailed(step, "timed out")
        time.sleep(poll_interval)


def run_visitor(
    client: httpx.Client,
    visitor: int,
    photos: list[tuple[str, bytes]],
    target: int,
    timeout: float,
    poll_interval: float,
    upload_batch: int = 8,
    sample_id: str | None = None,
) -> VisitorResult:
    result = VisitorResult(visitor)
    started = time.monotonic()
    deadline = started + timeout
    step = "create"
    try:
        step_started = time.monotonic()
        if sample_id:
            step = "sample import"
            # Establish the visitor cookie before starting the timed server-side import.
            _check(client.get("/sample-galleries"), "catalog", (200,))
            step_started = time.monotonic()
            sample = _check(client.post(f"/sample-galleries/{sample_id}/projects"), step, (201,))
            project_id, target = sample["projectId"], sample["target"]
            result.steps[step] = time.monotonic() - step_started
        else:
            project_id = _check(client.post("/projects"), step, (201,))["projectId"]
        result.project_id = project_id

        if not sample_id:
            step = "import"  # in batches, as the phone app does through the tunnel
            for start in range(0, len(photos), upload_batch):
                files = [
                    ("files", (name, data, "image/jpeg"))
                    for name, data in photos[start : start + upload_batch]
                ]
                _check(client.post(f"/projects/{project_id}/photos", files=files), step, (200,))
            result.steps[step] = time.monotonic() - step_started

            step, step_started = "brief", time.monotonic()
            brief = {"prompt": BRIEF, "target": target}
            _check(client.post(f"/projects/{project_id}/brief", json=brief), step, (200,))
            result.steps[step] = time.monotonic() - step_started

        step, step_started = "analysis", time.monotonic()
        _check(client.post(f"/projects/{project_id}/analyze"), step, (200, 202))

        def analysed() -> bool:
            state = _check(client.get(f"/projects/{project_id}/status"), step, (200,))["analysisStatus"]
            if state == "failed":
                raise StepFailed(step, "analysis failed")
            return state in {"completed", "partial_failure"}

        _wait(step, deadline, poll_interval, analysed)
        result.steps[step] = time.monotonic() - step_started

        step, step_started = "interpretation", time.monotonic()

        def interpreted() -> bool:
            body = _check(client.get(f"/projects/{project_id}/interpretation"), step, (200,))
            result.interpretation = body["status"]
            result.max_provider_wait_seconds = max(
                result.max_provider_wait_seconds, body.get("rateLimitWaitSeconds") or 0
            )
            return body["status"] in FINISHED_INTERPRETATION

        _wait(step, deadline, poll_interval, interpreted)
        result.steps[step] = time.monotonic() - step_started

        step, step_started = "proposal", time.monotonic()
        proposal = _check(client.post(f"/projects/{project_id}/recommendations", json={}), step, (201,))
        result.selected = proposal["selectedCount"]
        result.steps[step] = time.monotonic() - step_started
        if sample_id:
            step, step_started = "export", time.monotonic()
            response = client.get(f"/projects/{project_id}/recommendations/export")
            if response.status_code != 200 or "text/csv" not in response.headers.get(
                "content-type", ""
            ):
                raise StepFailed(step, f"CSV export failed (HTTP {response.status_code}).")
            result.steps[step] = time.monotonic() - step_started
            if result.interpretation != "completed" or result.selected != target:
                raise StepFailed("result", "Expected completed interpretation and the saved target.")
    except StepFailed as failure:
        result.failed_step, result.error = failure.step, str(failure)
    except httpx.HTTPError as failure:
        result.failed_step, result.error = step, f"{type(failure).__name__}: {failure}"
    result.total_seconds = time.monotonic() - started
    return result


def run_load_test(
    make_client: Callable[[], httpx.Client],
    visitors: int,
    photos: int,
    target: int,
    timeout: float = 600,
    poll_interval: float = 2.0,
    photos_dir: Path | None = None,
    sample_ids: list[str] | None = None,
) -> list[VisitorResult]:
    """Run every visitor in its own thread and browser at once; results in visitor order."""
    if sample_ids is not None:
        visitors = len(sample_ids)
    results: list[VisitorResult | None] = [None] * visitors
    galleries = [
        [] if sample_ids else (
            photos_from(photos_dir, photos) if photos_dir else synthetic_photos(photos, seed=index)
        )
        for index in range(visitors)
    ]
    barrier = threading.Barrier(visitors)

    def visit(index: int) -> None:
        with make_client() as client:
            barrier.wait()  # everyone starts together, like a crowd scanning the QR code
            results[index] = run_visitor(
                client, index + 1, galleries[index], target, timeout, poll_interval,
                sample_id=sample_ids[index] if sample_ids else None,
            )

    threads = [threading.Thread(target=visit, args=(index,)) for index in range(visitors)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return [result for result in results if result is not None]


def summarize(results: list[VisitorResult]) -> str:
    completed = sum(result.ok for result in results)
    lines = [f"{completed} of {len(results)} visitors completed the cull."]
    for result in results:
        steps = ", ".join(f"{name} {seconds:.1f}s" for name, seconds in result.steps.items())
        outcome = (
            f"selected {result.selected}, interpretation {result.interpretation}"
            if result.ok
            else f"FAILED at {result.failed_step}: {result.error}"
        )
        lines.append(f"  visitor {result.visitor}: {result.total_seconds:.1f}s total ({steps}); {outcome}")
        if result.max_provider_wait_seconds:
            lines.append(f"    longest reported provider wait: {result.max_provider_wait_seconds}s")
    step_names = {name for result in results for name in result.steps}
    for name in sorted(step_names):
        slowest = max(result.steps.get(name, 0.0) for result in results)
        lines.append(f"  slowest {name}: {slowest:.1f}s")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True, help="the deployed app, e.g. https://selectiq.example")
    parser.add_argument("--visitors", type=int, default=5)
    parser.add_argument("--photos", type=int, default=20)
    parser.add_argument("--target", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=600, help="seconds allowed per visitor")
    parser.add_argument("--photos-dir", type=Path, help="real JPEGs to upload instead of synthetic ones")
    parser.add_argument(
        "--samples", nargs="+", metavar="ID",
        help="use one configured sample per visitor instead of uploading photos",
    )
    parser.add_argument(
        "--allow-http",
        action="store_true",
        help="test a server started with SELECTIQ_VISITOR_COOKIE_SECURE=false over plain http",
    )
    args = parser.parse_args()
    if args.base_url.startswith("http://") and not args.allow_http:
        # The showcase cookie is Secure: it is only sent back over HTTPS, so over plain http
        # every request would look like a new visitor and see "Project ... was not found".
        parser.error(
            "use the HTTPS tunnel URL. To test the laptop directly, start the server with "
            "SELECTIQ_VISITOR_COOKIE_SECURE=false and pass --allow-http."
        )

    wall_started = time.time()  # wall clock: the step timers pause if the computer sleeps
    results = run_load_test(
        lambda: httpx.Client(base_url=args.base_url, timeout=120, follow_redirects=True),
        visitors=args.visitors,
        photos=args.photos,
        target=args.target,
        timeout=args.timeout,
        photos_dir=args.photos_dir,
        sample_ids=args.samples,
    )
    print(summarize(results))
    print(f"Wall-clock time for the whole run: {time.time() - wall_started:.1f}s")
    expected_visitors = len(args.samples) if args.samples else args.visitors
    return 0 if len(results) == expected_visitors and all(result.ok for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
