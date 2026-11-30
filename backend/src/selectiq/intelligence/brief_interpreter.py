"""A-04/B-01: interpret a creative brief with a generative model and turn it into guided scores.

The generative model never ranks photographs directly. It returns short visual descriptors
(the project rubric) and optional per-photo notes; descriptors are embedded with the same
CLIP text encoder used in A-03, and every photograph's guided score is an auditable sum of
those similarities plus a fixed note adjustment. Any failure is persisted as a failed
interpretation and ranking falls back to plain CLIP brief relevance.

A gallery that fits one request (36 photos: three contact sheets of twelve) is interpreted
in one combined call, exactly as in the Alpha. A larger gallery is interpreted once into a
rubric from representative photos, then reviewed in bounded, similarity-aware batches that
return only notes against that rubric (see review_batches.py and
docs/decisions/2026-11-28-b01-batched-gallery-review.md). If any batch fails, the
interpretation is "partial": the rubric still scores every photograph, but notes from all
batches are withheld so batch boundaries never decide the winners, and a retry re-runs only
the failed batches.
"""

import hashlib
import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from threading import Lock
from uuid import uuid4

import numpy as np

from selectiq.domain.enums import ProcessingState
from selectiq.domain.models import (
    BriefInterpretation,
    GuidedScore,
    Photograph,
    PhotoNote,
    ReviewBatch,
)
from selectiq.infrastructure.contact_sheet import (
    PHOTOS_PER_SHEET,
    ContactSheetError,
    build_contact_sheets,
)
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.model_adapters import VisualEncoder
from selectiq.infrastructure.project_repository import ProjectRepository
from selectiq.infrastructure.reasoners import (
    MAX_IMAGES_PER_REQUEST,
    BriefReasoner,
    ReasonerError,
    ReasonerRequest,
    ReasonerResponse,
    Rubric,
)
from selectiq.intelligence.review_batches import (
    BatchCandidate,
    ReviewPlan,
    merge_review_notes,
    plan_review_batches,
)

NOTE_WEIGHT = 0.05
MAX_POSITIVE = 6
MAX_NEGATIVE = 4
MAX_DESCRIPTOR_WORDS = 12
MAX_DESCRIPTOR_CHARS = 100
MAX_SUMMARY_CHARS = 1000
MAX_REASON_CHARS = 400
EFFECTS = {"boost": NOTE_WEIGHT, "penalize": -NOTE_WEIGHT}
# The most photos one Groq request can show: three contact sheets of twelve.
REQUEST_CAPACITY = PHOTOS_PER_SHEET * MAX_IMAGES_PER_REQUEST
GUIDANCE_STATUSES = ("completed", "partial")


class InterpretationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ParsedInterpretation:
    summary: str
    positive_descriptors: tuple[str, ...]
    negative_descriptors: tuple[str, ...]
    photo_notes: tuple[PhotoNote, ...]


@dataclass(frozen=True, slots=True)
class RankingEntry:
    photo_id: str
    rank: int
    guided_score: float | None
    brief_relevance: float | None
    explanation: str | None


@dataclass(frozen=True, slots=True)
class Ranking:
    basis: str  # "guided" or "brief_relevance"
    entries: tuple[RankingEntry, ...]


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _strip_wrappers(raw: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    return fenced.group(1) if fenced else text


def _text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InterpretationError("schema_violation", f"{field} must be a nonempty string.")
    text = " ".join(value.split())
    if len(text) > limit:
        raise InterpretationError("schema_violation", f"{field} exceeds {limit} characters.")
    return text


def _descriptors(value: object, field: str, minimum: int, maximum: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise InterpretationError("schema_violation", f"{field} must be a list.")
    seen: dict[str, str] = {}
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InterpretationError("schema_violation", f"{field} entries must be strings.")
        text = " ".join(item.split())
        if len(text.split()) > MAX_DESCRIPTOR_WORDS or len(text) > MAX_DESCRIPTOR_CHARS:
            raise InterpretationError(
                "invalid_descriptor",
                f"Descriptor is too long for the CLIP text encoder: {text[:60]!r}.",
            )
        seen.setdefault(text.casefold(), text)
    descriptors = tuple(seen.values())
    if not minimum <= len(descriptors) <= maximum:
        raise InterpretationError(
            "schema_violation", f"{field} must contain {minimum}-{maximum} descriptors."
        )
    return descriptors


def parse_interpretation(raw: str, labels: Mapping[str, str]) -> ParsedInterpretation:
    """Validate a raw model completion; `labels` maps sheet labels (P01) to photo IDs."""
    try:
        body = json.loads(_strip_wrappers(raw or ""))
    except json.JSONDecodeError as error:
        raise InterpretationError("malformed_output", "The model did not return JSON.") from error
    if not isinstance(body, dict):
        raise InterpretationError("malformed_output", "The model did not return a JSON object.")
    required = {"summary", "positive_descriptors", "negative_descriptors", "photo_notes"}
    if missing := required - body.keys():
        raise InterpretationError(
            "schema_violation", f"Missing fields: {', '.join(sorted(missing))}."
        )
    summary = _text(body["summary"], "summary", MAX_SUMMARY_CHARS)
    positive = _descriptors(body["positive_descriptors"], "positive_descriptors", 1, MAX_POSITIVE)
    negative = _descriptors(body["negative_descriptors"], "negative_descriptors", 0, MAX_NEGATIVE)
    return ParsedInterpretation(summary, positive, negative, _notes(body["photo_notes"], labels))


def parse_rubric(raw: str) -> Rubric:
    """Validate a rubric completion: the full schema without per-photo notes."""
    body = _json_object(raw)
    required = {"summary", "positive_descriptors", "negative_descriptors"}
    if missing := required - body.keys():
        raise InterpretationError(
            "schema_violation", f"Missing fields: {', '.join(sorted(missing))}."
        )
    return Rubric(
        summary=_text(body["summary"], "summary", MAX_SUMMARY_CHARS),
        positive_descriptors=_descriptors(
            body["positive_descriptors"], "positive_descriptors", 1, MAX_POSITIVE
        ),
        negative_descriptors=_descriptors(
            body["negative_descriptors"], "negative_descriptors", 0, MAX_NEGATIVE
        ),
    )


def parse_review_notes(raw: str, labels: Mapping[str, str]) -> tuple[PhotoNote, ...]:
    """Validate one review batch; labels outside the batch or repeated labels are rejected."""
    body = _json_object(raw)
    if "photo_notes" not in body:
        raise InterpretationError("schema_violation", "Missing fields: photo_notes.")
    return _notes(body["photo_notes"], labels)


def _json_object(raw: str) -> dict:
    try:
        body = json.loads(_strip_wrappers(raw or ""))
    except json.JSONDecodeError as error:
        raise InterpretationError("malformed_output", "The model did not return JSON.") from error
    if not isinstance(body, dict):
        raise InterpretationError("malformed_output", "The model did not return a JSON object.")
    return body


def _notes(notes_value: object, labels: Mapping[str, str]) -> tuple[PhotoNote, ...]:
    if not isinstance(notes_value, list):
        raise InterpretationError("schema_violation", "photo_notes must be a list.")
    notes: list[PhotoNote] = []
    for note in notes_value:
        if not isinstance(note, dict) or not {"label", "effect", "reason"} <= note.keys():
            raise InterpretationError(
                "schema_violation", "Each photo note needs a label, effect, and reason."
            )
        label = note["label"]
        if not isinstance(label, str):
            raise InterpretationError("schema_violation", "Photo note labels must be strings.")
        label = label.strip().upper()
        if label not in labels:
            raise InterpretationError(
                "unknown_photo_id", f"The model referenced a photograph that does not exist: {label}."
            )
        if note["effect"] not in EFFECTS:
            raise InterpretationError("schema_violation", "Photo note effect must be boost or penalize.")
        photo_id = labels[label]
        if any(existing.photo_id == photo_id for existing in notes):
            raise InterpretationError("schema_violation", f"{label} has more than one note.")
        notes.append(PhotoNote(photo_id, note["effect"], _text(note["reason"], "reason", MAX_REASON_CHARS)))
    return tuple(notes)


def compute_guided_scores(
    image_vectors: Mapping[str, np.ndarray],
    positive: Sequence[tuple[str, np.ndarray]],
    negative: Sequence[tuple[str, np.ndarray]],
    notes: Sequence[PhotoNote],
    brief_relevance: Mapping[str, float | None],
) -> list[GuidedScore]:
    """guided = mean(sim to positives) - mean(sim to negatives) + note adjustment."""
    notes_by_photo = {note.photo_id: note for note in notes}
    scores: list[GuidedScore] = []
    for photo_id, vector in image_vectors.items():
        positive_sims = [(text, float(vector @ v)) for text, v in positive]
        negative_sims = [(text, float(vector @ v)) for text, v in negative]
        descriptor_score = float(np.mean([s for _, s in positive_sims])) - (
            float(np.mean([s for _, s in negative_sims])) if negative_sims else 0.0
        )
        note = notes_by_photo.get(photo_id)
        adjustment = EFFECTS[note.effect] if note else 0.0
        best_text, best_sim = max(positive_sims, key=lambda item: item[1])
        parts = [f"Closest to “{best_text}” ({best_sim:.3f})"]
        if negative_sims:
            worst_text, worst_sim = max(negative_sims, key=lambda item: item[1])
            parts.append(f"avoid “{worst_text}” ({worst_sim:.3f})")
        explanation = "; ".join(parts) + "."
        if note:
            explanation += f" Model {note.effect}: {note.reason}"
        scores.append(
            GuidedScore(
                photo_id=photo_id,
                guided_score=descriptor_score + adjustment,
                descriptor_score=descriptor_score,
                note_adjustment=adjustment,
                brief_relevance=brief_relevance.get(photo_id),
                explanation=explanation,
            )
        )
    scores.sort(key=lambda score: (-score.guided_score, score.photo_id))
    return scores


class BriefInterpreter:
    def __init__(
        self,
        repository: ProjectRepository,
        cache: NumpyEmbeddingCache,
        encoder: VisualEncoder,
        reasoner: BriefReasoner,
        max_provider_calls: int = 20,
        photos_per_request: int = REQUEST_CAPACITY,
    ) -> None:
        if not 1 <= photos_per_request <= REQUEST_CAPACITY:
            raise ValueError(f"photos_per_request must be between 1 and {REQUEST_CAPACITY}.")
        self.repository = repository
        self.cache = cache
        self.encoder = encoder
        self.reasoner = reasoner
        self.max_provider_calls = max_provider_calls
        # B-12: galleries larger than this are reviewed in batches of at most this many photos.
        self.photos_per_request = photos_per_request
        self._progress: dict[str, tuple[int, int, int]] = {}
        self._progress_lock = Lock()
        # B-12: when each project's current rate-limit wait ends (time.monotonic()).
        self._rate_limit_waits: dict[str, float] = {}

    @staticmethod
    def label_photos(photos: Sequence[Photograph]) -> dict[str, Photograph]:
        ordered = sorted(photos, key=lambda photo: (photo.original_filename, photo.id))
        return {f"P{index:02d}": photo for index, photo in enumerate(ordered, start=1)}

    def analyzed_photos(self, project_id: str) -> list[Photograph]:
        return [
            photo
            for photo in self.repository.list_photos(project_id)
            if photo.state is ProcessingState.COMPLETED
            and (feature := self.repository.get_feature(photo.id)) is not None
            and feature.model_fingerprint == self.encoder.fingerprint
        ]

    def is_current(self, project_id: str) -> bool:
        project = self.repository.get(project_id)
        latest = self.repository.latest_interpretation(project_id)
        return bool(
            project
            and project.brief
            and latest
            and latest.status in GUIDANCE_STATUSES
            and latest.prompt_hash == prompt_hash(project.brief.original_text)
        )

    def run(self, project_id: str) -> BriefInterpretation:
        project = self.repository.get(project_id)
        if project is None or project.brief is None:
            raise ValueError("A saved creative brief is required for interpretation.")
        brief = project.brief.original_text
        record = {
            "id": str(uuid4()),
            "project_id": project_id,
            "prompt_hash": prompt_hash(brief),
            "provider": self.reasoner.provider,
            "model_name": self.reasoner.model_name,
        }

        def fail(code: str, message: str, called: bool, calls: int | None = None, **extra):
            interpretation = BriefInterpretation(
                **record,
                status="failed",
                provider_called=called,
                error_code=code,
                error_message=message,
                provider_calls=calls if calls is not None else int(called),
                **extra,
            )
            self.repository.save_interpretation(interpretation, [])
            return interpretation

        used = self.repository.provider_call_count(project_id)
        if used >= self.max_provider_calls:
            return fail(
                "request_limit_reached",
                f"This project already used its {self.max_provider_calls} model requests.",
                called=False,
            )
        analyzed = self.analyzed_photos(project_id)
        if not analyzed:
            return fail("no_analyzed_photos", "No analyzed photographs are available.", False)
        relevance = {
            photo.id: feature.brief_relevance
            for photo in analyzed
            if (feature := self.repository.get_feature(photo.id)) is not None
        }
        target = project.target_count or len(analyzed)
        if len(analyzed) > self.photos_per_request:
            return self._run_batched(
                project_id, brief, target, analyzed, relevance, record, used, fail
            )

        labeled = self.label_photos(analyzed)
        try:
            sheets = build_contact_sheets([(label, p.working_path) for label, p in labeled.items()])
        except (ContactSheetError, OSError) as error:
            return fail("contact_sheet_failed", str(error), called=False)

        request = ReasonerRequest(
            brief=brief,
            target=target,
            photos=tuple((label, relevance.get(photo.id)) for label, photo in labeled.items()),
            contact_sheets=tuple(sheets),
        )
        started = time.monotonic()
        try:
            response = self._interpret(project_id, request)
        except ReasonerError as error:
            return fail(error.code, str(error), called=True, duration_ms=_elapsed(started))
        except Exception as error:  # noqa: BLE001 - never let a provider bug look like success
            return fail("provider_error", str(error) or "The model call failed.", True,
                        duration_ms=_elapsed(started))
        usage = {
            "duration_ms": _elapsed(started),
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "raw_response": response.content,
        }
        try:
            parsed = parse_interpretation(
                response.content, {label: photo.id for label, photo in labeled.items()}
            )
            scores = self._score(labeled.values(), parsed, relevance)
        except InterpretationError as error:
            return fail(error.code, str(error), called=True, **usage)
        except Exception as error:  # noqa: BLE001 - descriptor encoding or cache failure
            return fail("scoring_failed", str(error) or "Guided scoring failed.", True, **usage)

        interpretation = BriefInterpretation(
            **record,
            status="completed",
            provider_called=True,
            summary=parsed.summary,
            positive_descriptors=parsed.positive_descriptors,
            negative_descriptors=parsed.negative_descriptors,
            photo_notes=parsed.photo_notes,
            provider_calls=1,
            **usage,
        )
        self.repository.save_interpretation(interpretation, scores)
        return interpretation

    def plan(self, photos: Sequence[Photograph]) -> ReviewPlan:
        """Similarity-aware review batches; deterministic for the same stored evidence."""
        candidates = []
        for photo in photos:
            feature = self.repository.get_feature(photo.id)
            vector = (
                self.cache.load(feature.embedding_path, feature.embedding_dimension)
                if feature is not None
                else None
            )
            candidates.append(
                BatchCandidate(
                    photo.id, (photo.original_filename, photo.content_hash), photo.content_hash,
                    vector,
                )
            )
        return plan_review_batches(candidates, self.photos_per_request)

    def rate_limit_wait(self, project_id: str) -> int | None:
        """Whole seconds left in the project's current wait for Groq's rate limit, if any."""
        with self._progress_lock:
            ends = self._rate_limit_waits.get(project_id)
        if ends is None:
            return None
        remaining = ends - time.monotonic()
        return math.ceil(remaining - 1e-6) if remaining > 0 else None

    def _interpret(self, project_id: str, request: ReasonerRequest) -> ReasonerResponse:
        """Call the reasoner, recording any rate-limit wait so the UI can explain the pause."""

        def waiting(seconds: float) -> None:
            with self._progress_lock:
                self._rate_limit_waits[project_id] = time.monotonic() + seconds

        try:
            return self.reasoner.interpret(replace(request, on_rate_limit_wait=waiting))
        finally:
            with self._progress_lock:
                self._rate_limit_waits.pop(project_id, None)

    def review_progress(self, project_id: str) -> tuple[int, int, int] | None:
        """(completed, failed, total) review batches while a batched review is running."""
        with self._progress_lock:
            return self._progress.get(project_id)

    def _run_batched(self, project_id, brief, target, analyzed, relevance, record, used, fail):
        photos = {photo.id: photo for photo in analyzed}
        plan = self.plan(analyzed)
        previous = self.repository.latest_interpretation(project_id)
        resuming = (
            previous is not None
            and previous.status == "partial"
            and previous.prompt_hash == record["prompt_hash"]
            and tuple(batch.photo_ids for batch in previous.batches) == plan.batches
        )
        pending = (
            [batch.index for batch in previous.batches if batch.status != "completed"]
            if resuming
            else list(range(len(plan.batches)))
        )
        needed = len(pending) + (0 if resuming else 1)
        remaining = self.max_provider_calls - used
        if needed > remaining:
            return fail(
                "request_limit_reached",
                f"Reviewing {len(analyzed)} photos needs {needed} Groq requests "
                f"({'retrying failed batches' if resuming else '1 rubric + '}"
                f"{'' if resuming else f'{len(plan.batches)} review batches'}), but only "
                f"{remaining} of this project's {self.max_provider_calls} remain. Raise "
                "SELECTIQ_REASONER_MAX_REQUESTS_PER_PROJECT or analyze fewer photos.",
                called=False,
            )

        calls = 0
        if resuming:
            rubric = Rubric(
                previous.summary or "", previous.positive_descriptors, previous.negative_descriptors
            )
            rubric_usage = {
                "raw_response": previous.raw_response,
                "duration_ms": 0,
                "input_tokens": 0,
                "output_tokens": 0,
            }
        else:
            labeled = {
                f"P{index:02d}": photos[photo_id]
                for index, photo_id in enumerate(plan.representatives(self.photos_per_request), start=1)
            }
            try:
                sheets = build_contact_sheets([(label, p.working_path) for label, p in labeled.items()])
            except (ContactSheetError, OSError) as error:
                return fail("contact_sheet_failed", str(error), called=False)
            request = ReasonerRequest(
                brief=brief,
                target=target,
                photos=tuple((label, relevance.get(p.id)) for label, p in labeled.items()),
                contact_sheets=tuple(sheets),
                mode="rubric",
                gallery_size=len(analyzed),
            )
            started = time.monotonic()
            calls = 1
            try:
                response = self._interpret(project_id, request)
                rubric = parse_rubric(response.content)
            except ReasonerError as error:
                return fail(error.code, str(error), True, duration_ms=_elapsed(started))
            except InterpretationError as error:
                return fail(error.code, str(error), True, duration_ms=_elapsed(started),
                            raw_response=response.content)
            except Exception as error:  # noqa: BLE001 - never let a provider bug look like success
                return fail("provider_error", str(error) or "The model call failed.", True,
                            duration_ms=_elapsed(started))
            rubric_usage = {
                "raw_response": response.content,
                "duration_ms": _elapsed(started),
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
            }

        batches: dict[int, ReviewBatch] = (
            {batch.index: batch for batch in previous.batches if batch.status == "completed"}
            if resuming
            else {}
        )
        total = len(plan.batches)
        self._set_progress(project_id, batches.values(), total)
        try:
            for index in pending:
                batch, called = self._review_batch(
                    project_id, brief, target, rubric, index, total, plan.batches[index], photos,
                    relevance,
                    len(analyzed),
                )
                calls += int(called)
                batches[index] = batch
                self._set_progress(project_id, batches.values(), total)
        finally:
            with self._progress_lock:
                self._progress.pop(project_id, None)

        ordered = tuple(batches[index] for index in range(total))
        failed = [batch for batch in ordered if batch.status != "completed"]
        notes = (
            ()
            if failed
            else merge_review_notes((batch.index, batch.notes) for batch in ordered)
        )
        usage = {
            "raw_response": rubric_usage["raw_response"],
            "duration_ms": (rubric_usage["duration_ms"] or 0)
            + sum(batch.duration_ms or 0 for batch in ordered if batch.index in pending),
            "input_tokens": _total(
                [rubric_usage["input_tokens"]]
                + [batch.input_tokens for batch in ordered if batch.index in pending]
            ),
            "output_tokens": _total(
                [rubric_usage["output_tokens"]]
                + [batch.output_tokens for batch in ordered if batch.index in pending]
            ),
        }
        parsed = ParsedInterpretation(
            rubric.summary, rubric.positive_descriptors, rubric.negative_descriptors, notes
        )
        try:
            scores = self._score(analyzed, parsed, relevance)
        except Exception as error:  # noqa: BLE001 - descriptor encoding or cache failure
            return fail("scoring_failed", str(error) or "Guided scoring failed.", True,
                        calls=calls, batches=ordered, **usage)
        failure = None
        if failed:
            failure = (
                f"{len(failed)} of {total} review batches failed ("
                + "; ".join(f"batch {b.index + 1}: {b.error_message}" for b in failed)
                + "). The rubric still scores every photograph; per-photo notes are withheld "
                "until every batch succeeds."
            )
        interpretation = BriefInterpretation(
            **record,
            status="partial" if failed else "completed",
            provider_called=calls > 0,
            summary=rubric.summary,
            positive_descriptors=rubric.positive_descriptors,
            negative_descriptors=rubric.negative_descriptors,
            photo_notes=notes,
            error_code="batch_review_failed" if failed else None,
            error_message=failure,
            provider_calls=calls,
            batches=ordered,
            **usage,
        )
        self.repository.save_interpretation(interpretation, scores)
        return interpretation

    def _review_batch(
        self, project_id, brief, target, rubric, index, total, photo_ids, photos, relevance,
        gallery_size,
    ) -> tuple[ReviewBatch, bool]:
        """Review one batch; the flag says whether a Groq request was actually made."""
        labeled = {f"P{position:02d}": photos[pid] for position, pid in enumerate(photo_ids, 1)}
        failed = {"index": index, "photo_ids": photo_ids, "status": "failed"}
        try:
            sheets = build_contact_sheets([(label, p.working_path) for label, p in labeled.items()])
        except (ContactSheetError, OSError) as error:
            return ReviewBatch(
                **failed, error_code="contact_sheet_failed", error_message=str(error)
            ), False
        request = ReasonerRequest(
            brief=brief,
            target=target,
            photos=tuple((label, relevance.get(p.id)) for label, p in labeled.items()),
            contact_sheets=tuple(sheets),
            mode="review",
            rubric=rubric,
            batch_index=index,
            batch_count=total,
            gallery_size=gallery_size,
        )
        started = time.monotonic()
        try:
            response: ReasonerResponse = self._interpret(project_id, request)
        except ReasonerError as error:
            return ReviewBatch(**failed, error_code=error.code, error_message=str(error),
                               duration_ms=_elapsed(started)), True
        except Exception as error:  # noqa: BLE001 - never let a provider bug look like success
            return ReviewBatch(**failed, error_code="provider_error",
                               error_message=str(error) or "The model call failed.",
                               duration_ms=_elapsed(started)), True
        usage = {
            "raw_response": response.content,
            "duration_ms": _elapsed(started),
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
        }
        try:
            notes = parse_review_notes(
                response.content, {label: photo.id for label, photo in labeled.items()}
            )
        except InterpretationError as error:
            return ReviewBatch(**failed, error_code=error.code, error_message=str(error),
                               **usage), True
        return ReviewBatch(index=index, photo_ids=photo_ids, status="completed", notes=notes,
                           **usage), True

    def _set_progress(self, project_id: str, batches, total: int) -> None:
        batches = list(batches)
        completed = sum(batch.status == "completed" for batch in batches)
        with self._progress_lock:
            self._progress[project_id] = (completed, len(batches) - completed, total)

    def ranking(self, project_id: str) -> Ranking:
        latest = self.repository.latest_interpretation(project_id)
        if latest is not None and self.is_current(project_id):
            scores = self.repository.guided_scores(latest.id)
            return Ranking(
                "guided",
                tuple(
                    RankingEntry(s.photo_id, rank, s.guided_score, s.brief_relevance, s.explanation)
                    for rank, s in enumerate(scores, start=1)
                ),
            )
        relevance = [
            (photo.id, feature.brief_relevance)
            for photo in self.analyzed_photos(project_id)
            if (feature := self.repository.get_feature(photo.id)) is not None
            and feature.brief_relevance is not None
        ]
        relevance.sort(key=lambda item: (-item[1], item[0]))
        return Ranking(
            "brief_relevance",
            tuple(
                RankingEntry(photo_id, rank, None, score, None)
                for rank, (photo_id, score) in enumerate(relevance, start=1)
            ),
        )

    def _score(
        self,
        photos,
        parsed: ParsedInterpretation,
        relevance: Mapping[str, float | None],
    ) -> list[GuidedScore]:
        image_vectors = {}
        for photo in photos:
            feature = self.repository.get_feature(photo.id)
            vector = self.cache.load(feature.embedding_path, feature.embedding_dimension)
            if vector is None:
                raise InterpretationError(
                    "scoring_failed", f"Cached embedding for {photo.original_filename} is missing."
                )
            image_vectors[photo.id] = vector
        return compute_guided_scores(
            image_vectors,
            [(text, self._text_vector(text)) for text in parsed.positive_descriptors],
            [(text, self._text_vector(text)) for text in parsed.negative_descriptors],
            parsed.photo_notes,
            relevance,
        )

    def _text_vector(self, text: str) -> np.ndarray:
        path = self.cache.prompt_path(self.encoder.fingerprint, prompt_hash(text))
        vector = self.cache.load(path, self.encoder.dimension)
        if vector is None:
            vector = self.cache.save(path, self.encoder.encode_text(text))
        return vector


def _total(values: Sequence[int | None]) -> int | None:
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
