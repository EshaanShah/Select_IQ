"""B-01: gallery-aware Groq review beyond the old 36-photo (3 sheets x 12) ceiling.

Galleries that fit one request keep the original single-call interpretation. Larger
galleries get one rubric call plus bounded review batches judged against that rubric,
merged into one gallery-wide local ranking. All Groq traffic here is mocked.
"""

import json
import random
from collections.abc import Callable, Sequence
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from selectiq.application.comparison_service import ComparisonService
from selectiq.application.preference_service import PreferenceService
from selectiq.application.project_service import PhotoUpload, ProjectService
from selectiq.application.proposal_signals import ProjectSignalProvider
from selectiq.application.recommendation_service import RecommendationService
from selectiq.domain.errors import ValidationError
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.project_repository import SqlProposalRepository
from selectiq.infrastructure.reasoners import (
    MAX_IMAGES_PER_REQUEST,
    ReasonerError,
    ReasonerRequest,
    ReasonerResponse,
)
from selectiq.intelligence.brief_interpreter import BriefInterpreter
from selectiq.intelligence.feature_extractor import FeatureExtractor
from selectiq.intelligence.pair_selector import DeterministicPairSelector
from selectiq.intelligence.preference_model import PairwisePreferenceModel

BRIEF = "Peak action and candid celebration."
DIMENSION = 512


def index_jpeg(index: int) -> bytes:
    """A solid JPEG whose colour encodes its index, robust to JPEG rounding."""
    output = BytesIO()
    Image.new("RGB", (16, 12), ((index % 32) * 8, (index // 32) * 8, 40)).save(
        output, format="JPEG", quality=95
    )
    return output.getvalue()


class IndexEncoder:
    """Every photo gets its own orthogonal axis and text is equidistant from all of them,
    so CLIP relevance and descriptor scores tie and only Groq notes can separate photos."""

    model_name = "index-test"
    checkpoint = "v1"
    fingerprint = "index-test-v1"
    dimension = DIMENSION

    def encode_images(self, image_paths: Sequence[Path]) -> np.ndarray:
        vectors = []
        for path in image_paths:
            with Image.open(path) as image:
                red, green, _ = image.convert("RGB").getpixel((8, 6))
            vector = np.zeros(DIMENSION, dtype=np.float32)
            vector[round(red / 8) + 32 * round(green / 8)] = 1.0
            vectors.append(vector)
        return np.stack(vectors)

    def encode_text(self, text: str) -> np.ndarray:
        return np.full(DIMENSION, 1 / np.sqrt(DIMENSION), dtype=np.float32)


RUBRIC = {
    "summary": "Favor decisive action and genuine celebration.",
    "positive_descriptors": ["an athlete in peak action"],
    "negative_descriptors": ["an empty field"],
}


class BatchReasoner:
    """Mocked Groq that answers rubric, review, and full requests.

    `notes` decides the notes for a review batch from its labels; `faults` maps a review
    batch index to an exception or raw text to return instead.
    """

    provider = "scripted"
    model_name = "batch-test"

    def __init__(
        self,
        notes: Callable[[ReasonerRequest], list[dict]] | None = None,
        faults: dict[int, Exception | str] | None = None,
        rubric_error: Exception | None = None,
    ) -> None:
        self.notes = notes or (lambda request: [])
        self.faults = dict(faults or {})
        self.rubric_error = rubric_error
        self.requests: list[ReasonerRequest] = []

    def interpret(self, request: ReasonerRequest) -> ReasonerResponse:
        self.requests.append(request)
        assert len(request.contact_sheets) <= MAX_IMAGES_PER_REQUEST
        if request.mode == "rubric":
            if self.rubric_error:
                raise self.rubric_error
            return ReasonerResponse(json.dumps(RUBRIC))
        if request.mode == "full":
            return ReasonerResponse(json.dumps({**RUBRIC, "photo_notes": self.notes(request)}))
        fault = self.faults.pop(request.batch_index, None)
        if isinstance(fault, Exception):
            raise fault
        if isinstance(fault, str):
            return ReasonerResponse(fault)
        return ReasonerResponse(json.dumps({"photo_notes": self.notes(request)}))

    def by_mode(self, mode: str) -> list[ReasonerRequest]:
        return [request for request in self.requests if request.mode == mode]


def boost_first(request: ReasonerRequest) -> list[dict]:
    return [{"label": request.photos[0][0], "effect": "boost", "reason": "Peak moment."}]


class Gallery:
    def __init__(self, service: ProjectService, tmp_path: Path) -> None:
        self.service = service
        self.repository = service.repository
        self.cache = NumpyEmbeddingCache(tmp_path / "cache")
        self.encoder = IndexEncoder()
        self.extractor = FeatureExtractor(self.repository, self.cache, self.encoder)

    def build(
        self,
        count: int,
        target: int = 5,
        order: Sequence[int] | None = None,
        duplicates: dict[int, int] | None = None,
    ) -> str:
        """Upload `count` photos (optionally reordered, with index -> source duplicates)."""
        duplicates = duplicates or {}
        project = self.service.create_project()
        indexes = list(order) if order is not None else list(range(count))
        uploads = [
            PhotoUpload(f"photo-{index:03d}.jpg", BytesIO(index_jpeg(duplicates.get(index, index))))
            for index in indexes
        ]
        accepted = self.service.import_photos(project.id, uploads).accepted
        assert len(accepted) == count
        self.service.set_prompt_and_target(project.id, BRIEF, target)
        self.extractor.analyze(self.repository.list_photos(project.id))
        self.extractor.score_prompt(project.id, BRIEF)
        return project.id

    def interpreter(self, reasoner, max_calls: int = 20) -> BriefInterpreter:
        return BriefInterpreter(
            self.repository, self.cache, self.encoder, reasoner, max_provider_calls=max_calls
        )

    def recommendations(self, interpreter: BriefInterpreter) -> RecommendationService:
        preferences = PreferenceService(
            self.repository, self.cache, PairwisePreferenceModel(seed=0)
        )
        provider = ProjectSignalProvider(
            self.repository, self.extractor, interpreter, preferences,
            genuine_encoder=True, genuine_reasoner=True,
        )
        return RecommendationService(
            self.repository,
            SqlProposalRepository(self.repository.session_factory),
            provider,
            self.service.image_store,
        )

    def comparisons(self) -> ComparisonService:
        return ComparisonService(self.repository, DeterministicPairSelector(), comparison_budget=5)


@pytest.fixture
def gallery(project_service: ProjectService, tmp_path) -> Gallery:
    project_service.max_gallery_size = 300
    return Gallery(project_service, tmp_path)


def names_of(repository, project_id: str, photo_ids) -> list[str]:
    names = {photo.id: photo.original_filename for photo in repository.list_photos(project_id)}
    return [names[photo_id] for photo_id in photo_ids]


def reviewed_labels(requests: list[ReasonerRequest]) -> list[str]:
    return [label for request in requests for label, _ in request.photos]


# Compatibility: galleries that fit one request keep the single combined call.


@pytest.mark.parametrize("count", [10, 30, 36])
def test_galleries_up_to_36_photos_keep_one_combined_request(gallery, count) -> None:
    project_id = gallery.build(count)
    reasoner = BatchReasoner()

    result = gallery.interpreter(reasoner).run(project_id)

    assert result.status == "completed"
    assert [request.mode for request in reasoner.requests] == ["full"]
    assert len(reasoner.requests[0].photos) == count
    assert len(reasoner.requests[0].contact_sheets) == -(-count // 12)
    assert result.provider_calls == 1
    assert len(gallery.repository.guided_scores(result.id)) == count


# Crossing the old boundary.


def test_thirty_seven_photos_no_longer_fail_with_contact_sheet_failed(gallery) -> None:
    project_id = gallery.build(37)
    reasoner = BatchReasoner(notes=boost_first)

    result = gallery.interpreter(reasoner).run(project_id)

    assert result.status == "completed", result.error_message
    assert result.error_code is None
    assert [request.mode for request in reasoner.requests] == ["rubric", "review", "review"]
    assert result.provider_calls == 3
    assert len(gallery.repository.guided_scores(result.id)) == 37
    assert len(result.photo_notes) == 2


@pytest.mark.parametrize("count", [100, 300])
def test_every_photo_is_reviewed_exactly_once_across_batches(gallery, count) -> None:
    project_id = gallery.build(count)
    reasoner = BatchReasoner()

    result = gallery.interpreter(reasoner).run(project_id)

    reviews = reasoner.by_mode("review")
    assert len(reviews) == len(result.batches) == -(-count // 36)
    batch_ids = [photo_id for batch in result.batches for photo_id in batch.photo_ids]
    assert sorted(batch_ids) == sorted(p.id for p in gallery.repository.list_photos(project_id))
    assert len(batch_ids) == len(set(batch_ids)) == count
    assert [len(request.photos) for request in reviews] == [len(b.photo_ids) for b in result.batches]
    assert all(len(request.contact_sheets) <= MAX_IMAGES_PER_REQUEST for request in reasoner.requests)
    assert all(len(request.photos) <= 36 for request in reasoner.requests)
    assert {request.batch_count for request in reviews} == {len(reviews)}
    assert len(gallery.repository.guided_scores(result.id)) == count


def test_every_batch_is_judged_against_the_same_stored_rubric(gallery) -> None:
    project_id = gallery.build(100)
    reasoner = BatchReasoner()

    result = gallery.interpreter(reasoner).run(project_id)

    rubric_request = reasoner.by_mode("rubric")[0]
    assert len(rubric_request.photos) <= 36
    assert len(rubric_request.contact_sheets) <= MAX_IMAGES_PER_REQUEST
    rubrics = {request.rubric for request in reasoner.by_mode("review")}
    assert len(rubrics) == 1
    rubric = rubrics.pop()
    assert rubric.positive_descriptors == tuple(RUBRIC["positive_descriptors"])
    assert rubric.negative_descriptors == tuple(RUBRIC["negative_descriptors"])
    assert result.positive_descriptors == rubric.positive_descriptors


def test_final_proposal_draws_from_several_batches_and_has_exactly_k(gallery) -> None:
    project_id = gallery.build(100, target=3)
    interpreter = gallery.interpreter(BatchReasoner(notes=boost_first))
    result = interpreter.run(project_id)

    proposal = gallery.recommendations(interpreter).generate(project_id)

    chosen = [item.photo_id for item in proposal.items]
    assert len(chosen) == len(set(chosen)) == 3
    boosted = {note.photo_id for note in result.photo_notes}
    assert set(chosen) == boosted
    batch_index = {pid: b.index for b in result.batches for pid in b.photo_ids}
    assert len({batch_index[photo_id] for photo_id in chosen}) == 3
    assert proposal.provenance.kind == "ai_informed"


def test_batch_boundaries_do_not_cap_how_many_winners_one_batch_supplies(gallery) -> None:
    project_id = gallery.build(80, target=6)

    def boost_only_first_batch(request: ReasonerRequest) -> list[dict]:
        if request.batch_index != 0:
            return []
        return [
            {"label": label, "effect": "boost", "reason": "Strong."}
            for label, _ in request.photos[:6]
        ]

    interpreter = gallery.interpreter(BatchReasoner(notes=boost_only_first_batch))
    result = interpreter.run(project_id)
    proposal = gallery.recommendations(interpreter).generate(project_id)

    first_batch = set(result.batches[0].photo_ids)
    assert {item.photo_id for item in proposal.items} <= first_batch
    assert len(proposal.items) == 6


def test_duplicates_are_reviewed_in_the_same_batch(gallery) -> None:
    project_id = gallery.build(80, duplicates={79: 0, 60: 3})
    result = gallery.interpreter(BatchReasoner()).run(project_id)

    by_name = {p.original_filename: p.id for p in gallery.repository.list_photos(project_id)}
    batch_of = {pid: b.index for b in result.batches for pid in b.photo_ids}
    assert batch_of[by_name["photo-000.jpg"]] == batch_of[by_name["photo-079.jpg"]]
    assert batch_of[by_name["photo-003.jpg"]] == batch_of[by_name["photo-060.jpg"]]


def test_upload_order_does_not_change_batches_or_the_proposal(gallery) -> None:
    order = list(range(90))
    random.Random(3).shuffle(order)
    # Target 3 = one boosted photo per batch. Exact score ties are broken by photo ID, which
    # is a fresh random UUID in each project, so the test compares winners, not tie order.
    first = gallery.build(90, target=3)
    second = gallery.build(90, target=3, order=order)

    def boost_by_name(request: ReasonerRequest) -> list[dict]:
        return [{"label": request.photos[-1][0], "effect": "boost", "reason": "Last."}]

    outcomes = []
    for project_id in (first, second):
        interpreter = gallery.interpreter(BatchReasoner(notes=boost_by_name))
        result = interpreter.run(project_id)
        proposal = gallery.recommendations(interpreter).generate(project_id)
        batches = [
            sorted(names_of(gallery.repository, project_id, b.photo_ids)) for b in result.batches
        ]
        winners = sorted(names_of(gallery.repository, project_id, proposal_ids(proposal)))
        outcomes.append((batches, winners))
    assert outcomes[0] == outcomes[1]


def proposal_ids(proposal) -> list[str]:
    return [item.photo_id for item in proposal.items]


def test_same_stored_evidence_and_choices_reproduce_the_proposal(gallery) -> None:
    project_id = gallery.build(80, target=5)
    interpreter = gallery.interpreter(BatchReasoner(notes=boost_first))
    interpreter.run(project_id)
    comparisons = gallery.comparisons()
    for _ in range(5):
        pair = comparisons.next_pair(project_id)
        comparisons.record_choice(project_id, pair.photo_a_id, pair.photo_b_id, pair.photo_b_id)
    service = gallery.recommendations(interpreter)

    first = service.generate(project_id)
    second = service.generate(project_id)

    assert proposal_ids(first) == proposal_ids(second)
    assert first.provenance.comparisons_used == 5


# Failure handling.


def test_one_failed_batch_is_identified_and_notes_are_withheld_gallery_wide(gallery) -> None:
    project_id = gallery.build(100, target=3)
    reasoner = BatchReasoner(
        notes=boost_first, faults={1: ReasonerError("rate_limited", "Groq is busy.")}
    )
    interpreter = gallery.interpreter(reasoner)

    result = interpreter.run(project_id)

    assert result.status == "partial"
    assert [b.status for b in result.batches] == ["completed", "failed", "completed"]
    failed = result.batches[1]
    assert failed.error_code == "rate_limited" and failed.error_message == "Groq is busy."
    scores = gallery.repository.guided_scores(result.id)
    assert len(scores) == 100
    assert all(score.note_adjustment == 0.0 for score in scores)
    assert interpreter.ranking(project_id).basis == "guided"

    proposal = gallery.recommendations(interpreter).generate(project_id)
    assert len({item.photo_id for item in proposal.items}) == 3
    assert proposal.provenance.kind == "partial_ai"
    assert proposal.provenance.guidance_status == "partial"
    assert "2 of 3" in proposal.provenance.label
    assert not proposal.provenance.is_genuine_ai


def test_retry_reruns_only_failed_batches_then_completes(gallery) -> None:
    project_id = gallery.build(100, target=3)
    reasoner = BatchReasoner(notes=boost_first, faults={2: ReasonerError("timeout", "Slow.")})
    interpreter = gallery.interpreter(reasoner)
    first = interpreter.run(project_id)
    assert first.status == "partial"
    calls_before = len(reasoner.requests)

    retried = interpreter.run(project_id)

    retry_requests = reasoner.requests[calls_before:]
    assert [(r.mode, r.batch_index) for r in retry_requests] == [("review", 2)]
    assert retried.status == "completed"
    assert retried.provider_calls == 1
    assert len(retried.photo_notes) == 3
    assert retried.positive_descriptors == first.positive_descriptors
    assert sum(s.note_adjustment > 0 for s in gallery.repository.guided_scores(retried.id)) == 3


@pytest.mark.parametrize(
    "bad",
    [
        "not json at all",
        json.dumps({"photo_notes": [{"label": "P99", "effect": "boost", "reason": "Invented."}]}),
        json.dumps(
            {
                "photo_notes": [
                    {"label": "P01", "effect": "boost", "reason": "Once."},
                    {"label": "P01", "effect": "penalize", "reason": "Twice."},
                ]
            }
        ),
        json.dumps({"photo_notes": [{"label": "P01", "effect": "promote", "reason": "?"}]}),
    ],
    ids=["malformed", "unknown-label", "duplicate-label", "bad-effect"],
)
def test_invalid_batch_output_fails_only_that_batch(gallery, bad) -> None:
    project_id = gallery.build(80)
    result = gallery.interpreter(BatchReasoner(notes=boost_first, faults={0: bad})).run(project_id)

    assert result.status == "partial"
    assert result.batches[0].status == "failed"
    assert result.batches[0].error_code in {
        "malformed_output", "unknown_photo_id", "schema_violation"
    }
    assert all(b.status == "completed" for b in result.batches[1:])
    scores = gallery.repository.guided_scores(result.id)
    assert len(scores) == 80 and len({s.photo_id for s in scores}) == 80


def test_unavailable_groq_keeps_the_visible_basic_relevance_fallback(gallery) -> None:
    project_id = gallery.build(80)
    reasoner = BatchReasoner(rubric_error=ReasonerError("missing_api_key", "No key."))
    interpreter = gallery.interpreter(reasoner)

    result = interpreter.run(project_id)

    assert result.status == "failed"
    assert result.error_code == "missing_api_key"
    assert reasoner.by_mode("review") == []
    assert gallery.repository.guided_scores(result.id) == []
    assert interpreter.ranking(project_id).basis == "brief_relevance"
    proposal = gallery.recommendations(interpreter).generate(project_id)
    assert proposal.provenance.kind == "partial_ai"
    assert "AI interpretation unavailable" in proposal.provenance.label


# Request budget.


def test_gallery_exceeding_the_request_budget_fails_before_any_call(gallery) -> None:
    project_id = gallery.build(100)  # needs 1 rubric + 3 review requests
    reasoner = BatchReasoner()

    result = gallery.interpreter(reasoner, max_calls=3).run(project_id)

    assert result.status == "failed"
    assert result.error_code == "request_limit_reached"
    assert "4 Groq requests" in result.error_message
    assert "SELECTIQ_REASONER_MAX_REQUESTS_PER_PROJECT" in result.error_message
    assert reasoner.requests == []
    assert result.provider_called is False


def test_retry_budget_counts_every_batch_request(gallery) -> None:
    project_id = gallery.build(80)  # 1 rubric + 3 reviews = 4 calls
    reasoner = BatchReasoner(faults={0: ReasonerError("timeout", "Slow.")})
    interpreter = gallery.interpreter(reasoner, max_calls=4)
    assert interpreter.run(project_id).status == "partial"
    assert gallery.repository.provider_call_count(project_id) == 4

    retried = interpreter.run(project_id)

    assert retried.status == "failed"
    assert retried.error_code == "request_limit_reached"
    assert len(reasoner.requests) == 4


# Target validation at batch scale.


def test_target_rules_hold_for_large_galleries(gallery) -> None:
    project_id = gallery.build(37, target=36)

    with pytest.raises(ValidationError, match="smaller than the 37"):
        gallery.service.set_prompt_and_target(project_id, BRIEF, 37)
    with pytest.raises(ValidationError, match="cannot exceed the 37"):
        gallery.service.set_prompt_and_target(project_id, BRIEF, 38)

    interpreter = gallery.interpreter(BatchReasoner())
    interpreter.run(project_id)
    proposal = gallery.recommendations(interpreter).generate(project_id)
    assert len({item.photo_id for item in proposal.items}) == 36


# API contract: progress, partial status, and retry are visible to the frontend.


def api_for(gallery: Gallery, reasoner) -> tuple:
    from fastapi.testclient import TestClient

    from selectiq.api.main import create_app
    from selectiq.api.routes.projects import analysis_service as analysis_dependency
    from selectiq.application.analysis_service import AnalysisService
    from selectiq.jobs.analyze_gallery import GalleryAnalysisRunner

    interpreter = gallery.interpreter(reasoner)
    runner = GalleryAnalysisRunner(gallery.repository, gallery.extractor, interpreter)
    service = AnalysisService(gallery.repository, runner)
    app = create_app()
    app.dependency_overrides[analysis_dependency] = lambda: service
    return TestClient(app), service, runner


def wait_until_settled(client, project_id: str) -> dict:
    import time

    for _ in range(500):
        body = client.get(f"/projects/{project_id}/interpretation").json()
        if body["status"] not in {"running", "not_started"}:
            return body
        time.sleep(0.01)
    raise AssertionError(f"Interpretation did not settle: {body}")


def test_api_reports_batch_progress_partial_failure_and_retry(gallery) -> None:
    project_id = gallery.build(80, target=3)
    snapshots: list = []
    holder: dict = {}

    def notes(request: ReasonerRequest) -> list[dict]:
        if request.batch_index == 1 and not snapshots:
            snapshots.append(holder["service"].interpretation(project_id))
        return boost_first(request)

    reasoner = BatchReasoner(notes=notes, faults={2: ReasonerError("timeout", "Slow.")})
    client, service, runner = api_for(gallery, reasoner)
    holder["service"] = service
    try:
        assert client.post(f"/projects/{project_id}/interpretation").status_code == 202
        partial = wait_until_settled(client, project_id)

        running = snapshots[0]
        assert running.status == "running"
        assert (running.review_batches_total, running.review_batches_completed) == (3, 1)

        assert partial["status"] == "partial"
        assert partial["rankingBasis"] == "guided"
        assert partial["reviewBatchesTotal"] == 3
        assert partial["reviewBatchesCompleted"] == 2
        assert partial["reviewBatchesFailed"] == 1
        failed = [b for b in partial["reviewBatches"] if b["status"] == "failed"]
        assert failed == [
            {
                "index": 2,
                "photoCount": failed[0]["photoCount"],
                "status": "failed",
                "errorCode": "timeout",
                "errorMessage": "Slow.",
            }
        ]
        assert partial["photoNotes"] == []  # withheld until every batch succeeds

        assert client.post(f"/projects/{project_id}/interpretation").status_code == 202
        done = wait_until_settled(client, project_id)
        assert done["status"] == "completed"
        assert done["reviewBatchesFailed"] == 0
        assert len(done["photoNotes"]) == 3
    finally:
        runner.shutdown()


def test_api_small_gallery_reports_no_review_batches(gallery) -> None:
    project_id = gallery.build(12, target=3)
    client, _, runner = api_for(gallery, BatchReasoner())
    try:
        client.post(f"/projects/{project_id}/interpretation")
        body = wait_until_settled(client, project_id)
        assert body["status"] == "completed"
        assert body["reviewBatchesTotal"] == 0 and body["reviewBatches"] == []
    finally:
        runner.shutdown()


def test_status_and_uploads_report_the_configured_gallery_limit(gallery) -> None:
    from fastapi.testclient import TestClient

    from selectiq.api.main import create_app
    from selectiq.api.routes.projects import project_service as project_dependency

    app = create_app()
    app.dependency_overrides[project_dependency] = lambda: gallery.service
    client = TestClient(app)
    project_id = client.post("/projects").json()["projectId"]
    uploaded = client.post(
        f"/projects/{project_id}/photos",
        files=[("files", (f"p{i}.jpg", BytesIO(index_jpeg(i)), "image/jpeg")) for i in range(40)],
    ).json()
    status = client.get(f"/projects/{project_id}/status").json()

    assert uploaded["acceptedCount"] == 40 and uploaded["maxGallerySize"] == 300
    assert status["maxGallerySize"] == 300 and status["remainingCapacity"] == 260
