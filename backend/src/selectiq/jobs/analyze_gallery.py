"""Single-worker, in-process gallery analysis runner."""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from selectiq.infrastructure.project_repository import ProjectRepository
from selectiq.intelligence.brief_interpreter import BriefInterpreter
from selectiq.intelligence.feature_extractor import FeatureExtractor

ACTIVE_STATES = {"queued", "running", "interpreting"}
logger = logging.getLogger(__name__)


class GalleryAnalysisRunner:
    def __init__(
        self,
        repository: ProjectRepository,
        extractor: FeatureExtractor,
        interpreter: BriefInterpreter | None = None,
        prepare_photos: Callable[[str], None] | None = None,
    ):
        self.repository = repository
        self.extractor = extractor
        self.interpreter = interpreter
        # B-25: make each gallery's screen-sized comparison copies on a separate thread while
        # the visitor waits for Groq, so neither the analysis queue nor Groq is delayed.
        self.prepare_photos = prepare_photos
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="selectiq-analysis")
        self._preparer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="selectiq-display")
        self._states: dict[str, str] = {}
        self._lock = Lock()

    def submit(self, project_id: str, prompt: str) -> str:
        with self._lock:
            current = self._states.get(project_id)
            if current in ACTIVE_STATES:
                return current
            self._states[project_id] = "queued"
            self._executor.submit(self._run, project_id, prompt)
            return "queued"

    def submit_interpretation(self, project_id: str) -> str:
        """Queue only the A-04 brief interpretation for an already analyzed gallery."""
        if self.interpreter is None:
            raise RuntimeError("No brief interpreter is configured.")
        with self._lock:
            current = self._states.get(project_id)
            if current in ACTIVE_STATES:
                return current
            self._states[project_id] = "interpreting"
            self._executor.submit(self._interpret, project_id)
            return "queued"

    def is_active(self, project_id: str) -> bool:
        with self._lock:
            return self._states.get(project_id) in ACTIVE_STATES

    def status(self, project_id: str) -> str | None:
        with self._lock:
            return self._states.get(project_id)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)
        self._preparer.shutdown(wait=True, cancel_futures=False)

    def _run(self, project_id: str, prompt: str) -> None:
        with self._lock:
            self._states[project_id] = "running"
        try:
            result = self.extractor.analyze(self.repository.list_photos(project_id))
            if result.completed and self.prepare_photos is not None:
                self._preparer.submit(self._prepare, project_id)
            if result.completed:
                try:
                    scores = self.extractor.score_prompt(project_id, prompt)
                    missing = set(result.completed) - scores.keys()
                    for photo_id in missing:
                        self.repository.mark_photo_failed(
                            photo_id,
                            "prompt_relevance_failed",
                            "The prompt could not be compared with this photograph.",
                        )
                except Exception as error:  # noqa: BLE001 - surface provider text failures
                    for photo_id in result.completed:
                        self.repository.mark_photo_failed(
                            photo_id,
                            "prompt_inference_failed",
                            str(error) or "Prompt inference failed.",
                        )
                else:
                    self._run_interpreter(project_id)
        finally:
            with self._lock:
                self._states.pop(project_id, None)

    def _prepare(self, project_id: str) -> None:
        try:
            self.prepare_photos(project_id)
        except Exception:  # comparisons fall back to making each copy on request
            logger.exception("Could not prepare display images for project %s", project_id)

    def _interpret(self, project_id: str) -> None:
        try:
            self._run_interpreter(project_id)
        finally:
            with self._lock:
                self._states.pop(project_id, None)

    def _run_interpreter(self, project_id: str) -> None:
        # Interpretation failures are persisted by the interpreter itself and never mark
        # photographs as failed: CLIP analysis already succeeded and stays usable.
        if self.interpreter is None:
            return
        with self._lock:
            self._states[project_id] = "interpreting"
        try:
            self.interpreter.run(project_id)
        except Exception:
            logger.exception("Brief interpretation crashed for project %s", project_id)

