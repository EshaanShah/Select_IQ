#!/usr/bin/env python3
"""B-01 diagnostic: batched gallery review on synthetic galleries of several sizes.

For each size it builds a synthetic gallery (1600x1200 JPEGs, roughly one in ten a burst
near-duplicate), runs the real import, embedding, rubric/batch planning, contact-sheet
rendering, guided scoring, and exactly-K proposal code, and reports the contact sheets and
Groq requests the gallery needs.

By default Groq is MOCKED: the numbers show contract correctness and local processing cost,
not provider latency or answer quality. Optional flags:

  --real-clip   use OpenCLIP ViT-B-32 (weights must already be cached, or will download)
  --real-groq   call Groq for real (needs GROQ_API_KEY; synthetic images, so this validates
                the request/response protocol and rate limits, not curation quality)

Usage:
  PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py
  PYTHONPATH=backend/src backend/.venv/bin/python scripts/benchmark_batched_review.py \\
      --sizes 30 37 100 300 --real-clip
"""

import argparse
import json
import resource
import sys
import tempfile
import time
import tracemalloc
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw
from selectiq.application.preference_service import PreferenceService
from selectiq.application.project_service import PhotoUpload, ProjectService
from selectiq.application.proposal_signals import ProjectSignalProvider
from selectiq.application.recommendation_service import RecommendationService
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.image_store import LocalImageStore
from selectiq.infrastructure.model_adapters import (
    DeterministicVisualEncoder,
    OpenClipVisualEncoder,
)
from selectiq.infrastructure.project_repository import (
    Base,
    SqlProjectRepository,
    SqlProposalRepository,
    create_session_factory,
)
from selectiq.infrastructure.reasoners import (
    GroqBriefReasoner,
    ReasonerRequest,
    ReasonerResponse,
)
from selectiq.infrastructure.settings import MAX_SUPPORTED_GALLERY_SIZE, Settings
from selectiq.intelligence.brief_interpreter import BriefInterpreter
from selectiq.intelligence.feature_extractor import FeatureExtractor
from selectiq.intelligence.preference_model import PairwisePreferenceModel
from sqlalchemy import create_engine

BRIEF = "Peak action and candid celebration; skip empty frames."


class MockGroq:
    """Valid structured answers for every request mode, boosting each batch's first photo."""

    provider = "mock"
    model_name = "mock-groq"

    def interpret(self, request: ReasonerRequest) -> ReasonerResponse:
        rubric = {
            "summary": "Favor decisive action and celebration.",
            "positive_descriptors": ["an athlete in peak action", "people celebrating"],
            "negative_descriptors": ["an empty field"],
        }
        note = [{"label": request.photos[0][0], "effect": "boost", "reason": "Peak moment."}]
        body = {"rubric": rubric, "review": {"photo_notes": note}, "full": {**rubric, "photo_notes": note}}
        return ReasonerResponse(json.dumps(body[request.mode]))


class CountingReasoner:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.provider = inner.provider
        self.model_name = inner.model_name
        self.requests = 0
        self.sheets = 0
        self.sheet_bytes = 0
        self.max_sheets_per_request = 0
        self.max_photos_per_request = 0
        self.rate_limit_waits: list[float] = []
        self.max_input_tokens = 0

    def interpret(self, request: ReasonerRequest) -> ReasonerResponse:
        notify = request.on_rate_limit_wait

        def waited(seconds: float) -> None:
            self.rate_limit_waits.append(seconds)
            if notify is not None:
                notify(seconds)

        request = replace(request, on_rate_limit_wait=waited)
        self.requests += 1
        self.sheets += len(request.contact_sheets)
        self.sheet_bytes += sum(len(sheet) for sheet in request.contact_sheets)
        self.max_sheets_per_request = max(self.max_sheets_per_request, len(request.contact_sheets))
        self.max_photos_per_request = max(self.max_photos_per_request, len(request.photos))
        response = self.inner.interpret(request)
        self.max_input_tokens = max(self.max_input_tokens, response.input_tokens or 0)
        return response


@dataclass
class Result:
    size: int
    target: int
    groups: int
    batches: int
    requests: int
    sheets: int
    max_sheets: int
    max_photos: int
    sheet_mb: float
    status: str
    rate_limit_waits: int
    max_input_tokens: int
    rate_limit_wait_seconds: float
    embed_seconds: float
    review_seconds: float
    total_seconds: float
    processed: int
    exactly_k: bool
    peak_python_mb: float
    detail: str | None


def synthetic_jpeg(index: int) -> bytes:
    """Distinct scenes; every tenth photo is a near-duplicate burst frame of the previous one."""
    base = index - 1 if index % 10 == 9 else index
    image = Image.new("RGB", (1600, 1200), ((base * 37) % 255, (base * 91) % 255, (base * 53) % 255))
    draw = ImageDraw.Draw(image)
    for shape in range(6):
        x = (base * 131 + shape * 211) % 1400
        y = (base * 71 + shape * 173) % 1000
        draw.ellipse((x, y, x + 200, y + 200), fill=((base + shape) * 29 % 255, 200, 90))
    if base != index:  # burst frame: same scene, slightly shifted
        image = image.transform(image.size, Image.Transform.AFFINE, (1, 0, 4, 0, 1, 3))
    output = BytesIO()
    image.save(output, format="JPEG", quality=88)
    return output.getvalue()


def run(
    size: int, encoder, reasoner_factory, workdir: Path, retry_wait: float = 0,
    photos_per_request: int | None = None,
) -> Result:
    root = workdir / f"gallery-{size}"
    database_url = f"sqlite:///{root / 'bench.sqlite3'}"
    root.mkdir(parents=True)
    Base.metadata.create_all(create_engine(database_url))
    repository = SqlProjectRepository(create_session_factory(database_url))
    store = LocalImageStore(root, 25 * 1024 * 1024, 60_000_000)
    projects = ProjectService(repository, store, max_gallery_size=MAX_SUPPORTED_GALLERY_SIZE)
    cache = NumpyEmbeddingCache(root / "cache")
    extractor = FeatureExtractor(repository, cache, encoder)
    reasoner = CountingReasoner(reasoner_factory())
    settings = Settings(_env_file=None)
    interpreter = BriefInterpreter(
        repository, cache, encoder, reasoner, settings.reasoner_max_requests_per_project,
        photos_per_request=photos_per_request or settings.reasoner_photos_per_request,
    )
    target = min(20, size - 1)

    project = projects.create_project()
    uploads = [PhotoUpload(f"frame-{i:04d}.jpg", BytesIO(synthetic_jpeg(i))) for i in range(size)]
    projects.import_photos(project.id, uploads)
    projects.set_prompt_and_target(project.id, BRIEF, target)

    tracemalloc.start()
    started = time.perf_counter()
    extractor.analyze(repository.list_photos(project.id))
    extractor.score_prompt(project.id, BRIEF)
    embedded = time.perf_counter()
    interpretation = interpreter.run(project.id)
    if interpretation.status == "partial" and retry_wait:
        # What the photographer's "Retry failed batches" button does, after the rate window.
        print(f"{size} photos: partial ({interpretation.error_message}); retrying failed batches "
              f"in {retry_wait:.0f}s")
        time.sleep(retry_wait)
        interpretation = interpreter.run(project.id)
    reviewed = time.perf_counter()
    provider = ProjectSignalProvider(
        repository, extractor, interpreter,
        PreferenceService(repository, cache, PairwisePreferenceModel(seed=0)),
        genuine_encoder=False, genuine_reasoner=False,
    )
    proposal = RecommendationService(
        repository, SqlProposalRepository(repository.session_factory), provider, store
    ).generate(project.id)
    finished = time.perf_counter()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    plan = interpreter.plan(interpreter.analyzed_photos(project.id))
    chosen = [item.photo_id for item in proposal.items]
    return Result(
        size=size,
        target=target,
        groups=len(plan.groups),
        batches=len(interpretation.batches),
        requests=reasoner.requests,
        sheets=reasoner.sheets,
        max_sheets=reasoner.max_sheets_per_request,
        max_photos=reasoner.max_photos_per_request,
        sheet_mb=reasoner.sheet_bytes / 1e6,
        status=interpretation.status
        + (f" ({interpretation.error_code})" if interpretation.error_code else ""),
        rate_limit_waits=len(reasoner.rate_limit_waits),
        max_input_tokens=reasoner.max_input_tokens,
        rate_limit_wait_seconds=sum(reasoner.rate_limit_waits),
        embed_seconds=embedded - started,
        review_seconds=reviewed - embedded,
        total_seconds=finished - started,
        processed=len(repository.guided_scores(interpretation.id)),
        exactly_k=len(chosen) == len(set(chosen)) == target,
        peak_python_mb=peak / 1e6,
        detail=interpretation.error_message,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--sizes", type=int, nargs="+", default=[30, 37, 100, 300])
    parser.add_argument("--real-clip", action="store_true")
    parser.add_argument("--real-groq", action="store_true")
    parser.add_argument(
        "--photos-per-request", type=int, default=None,
        help="most photos per Groq request (default: SELECTIQ_REASONER_PHOTOS_PER_REQUEST)",
    )
    parser.add_argument(
        "--retry-wait", type=float, default=0,
        help="seconds to wait before retrying failed batches once (useful with --real-groq)",
    )
    args = parser.parse_args()
    if any(size > MAX_SUPPORTED_GALLERY_SIZE for size in args.sizes):
        sys.exit(f"Sizes above {MAX_SUPPORTED_GALLERY_SIZE} are outside the supported ceiling.")

    encoder = (
        OpenClipVisualEncoder("ViT-B-32", "laion2b_s34b_b79k")
        if args.real_clip
        else DeterministicVisualEncoder()
    )
    if args.real_groq:
        settings = Settings()
        if not settings.groq_api_key:
            sys.exit("--real-groq needs GROQ_API_KEY.")
        factory = lambda: GroqBriefReasoner(
            settings.groq_api_key,
            settings.groq_model,
            settings.reasoner_timeout_seconds,
            rate_limit_max_wait_seconds=settings.reasoner_rate_limit_max_wait_seconds,
        )
    else:
        factory = MockGroq

    print(
        f"Encoder: {encoder.model_name} | Groq: {'REAL ' + Settings().groq_model if args.real_groq else 'mocked'}"
    )
    rows = []
    with tempfile.TemporaryDirectory(prefix="selectiq-b01-") as workdir:
        for size in args.sizes:
            rows.append(
                run(size, encoder, factory, Path(workdir), args.retry_wait, args.photos_per_request)
            )

    print(
        "\n| Photos | K | Similarity groups | Review batches | Groq requests | Contact sheets "
        "| Max sheets/request | Max photos/request | Sheet payload (MB) | Status "
        "| Rate-limit waits (count / s) | Max input tokens/request | Embed + relevance (s) | Rubric + review (s) | Total incl. proposal (s) "
        "| Photos scored | Exactly K distinct | Peak Python heap (MB) |"
    )
    print("|" + "---|" * 18)
    for r in rows:
        print(
            f"| {r.size} | {r.target} | {r.groups} | {r.batches} | {r.requests} | {r.sheets} "
            f"| {r.max_sheets} | {r.max_photos} | {r.sheet_mb:.1f} | {r.status} "
            f"| {r.rate_limit_waits} / {r.rate_limit_wait_seconds:.0f} | {r.max_input_tokens or '-'} "
            f"| {r.embed_seconds:.2f} | {r.review_seconds:.2f} | {r.total_seconds:.2f} "
            f"| {r.processed}/{r.size} | {'yes' if r.exactly_k else 'NO'} | {r.peak_python_mb:.0f} |"
        )
    for r in rows:
        if r.detail:
            print(f"\n{r.size} photos: {r.detail}")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mb = rss / 1e6 if sys.platform == "darwin" else rss / 1e3
    print(f"\nProcess peak RSS across all sizes: {rss_mb:.0f} MB")


if __name__ == "__main__":
    main()
