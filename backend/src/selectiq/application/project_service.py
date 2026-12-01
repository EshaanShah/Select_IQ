import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import BinaryIO
from uuid import uuid4

from selectiq.domain.access import current_owner
from selectiq.domain.errors import (
    ImportValidationError,
    PhotoNotFoundError,
    ProjectNotFoundError,
    ValidationError,
)
from selectiq.domain.models import ImportFailure, Photograph, Project
from selectiq.infrastructure.brief_screener import BriefScreener, ScreeningVerdict
from selectiq.infrastructure.image_store import ImageStore
from selectiq.infrastructure.project_repository import ProjectRepository
from selectiq.infrastructure.reasoners import ReasonerError

logger = logging.getLogger(__name__)

MIN_BRIEF_LENGTH = 3
# About 60-70 CLIP tokens of ordinary English, so a brief is encoded in one sharp piece.
# Rare briefs past the 77-token window (heavy punctuation or emoji) are still encoded in
# pieces rather than silently truncated; see split_for_context.
MAX_BRIEF_LENGTH = 300
# A gallery smaller than this leaves too little to cull or compare.
MIN_GALLERY_SIZE = 10
MAX_SCREENINGS_PER_PROJECT = 20


def validate_brief(prompt: str) -> None:
    """Reject briefs that carry no usable direction, without guessing at any language."""
    text = prompt.strip()
    if not text:
        raise ValidationError("The prompt cannot be blank.")
    if len(text) < MIN_BRIEF_LENGTH:
        raise ValidationError(
            f"The brief is too short. Use at least {MIN_BRIEF_LENGTH} characters."
        )
    if len(text) > MAX_BRIEF_LENGTH:
        raise ValidationError(
            f"The brief is too long ({len(text)} characters). Keep it to "
            f"{MAX_BRIEF_LENGTH} characters so the image model reads all of it."
        )
    if not any(character.isalpha() for character in text):
        raise ValidationError("The brief must contain words, not only numbers or punctuation.")
    if len({character.casefold() for character in text if not character.isspace()}) == 1:
        raise ValidationError(
            "The brief repeats a single character. Describe the subjects, mood, or moments "
            "you want."
        )


@dataclass(frozen=True, slots=True)
class ProjectSummary:
    project_id: str
    created_at: datetime | None
    prompt: str | None
    target: int | None
    photo_count: int


@dataclass(frozen=True, slots=True)
class PhotoUpload:
    filename: str
    stream: BinaryIO


@dataclass(frozen=True, slots=True)
class RejectedPhoto:
    filename: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ImportResult:
    accepted: list[Photograph]
    rejected: list[RejectedPhoto]
    accepted_count: int


class ProjectService:
    def __init__(
        self,
        repository: ProjectRepository,
        image_store: ImageStore,
        max_gallery_size: int = 30,
        min_gallery_size: int = MIN_GALLERY_SIZE,
        screener: BriefScreener | None = None,
    ) -> None:
        self.repository = repository
        self.image_store = image_store
        self.max_gallery_size = max_gallery_size
        self.min_gallery_size = min_gallery_size
        self.screener = screener
        self._screenings: dict[str, ScreeningVerdict] = {}
        self._screening_counts: dict[str, int] = {}
        self._screening_lock = Lock()

    def create_project(self) -> Project:
        project = Project(id=str(uuid4()))
        self.repository.save(project)
        return project

    def get_project(self, project_id: str) -> Project:
        return self._require_project(project_id)

    def list_projects(self) -> list[ProjectSummary]:
        return [ProjectSummary(*row) for row in self.repository.list_projects()]

    def delete_project(self, project_id: str) -> None:
        """Permanently remove a project's records, stored photographs, and exports."""
        self._require_project(project_id)
        self.repository.delete_project(project_id)
        self.image_store.delete_project(project_id)
        with self._screening_lock:
            self._screening_counts.pop(project_id, None)

    def delete_visitor_projects(self) -> list[str]:
        """B-15: after a public event, delete every visitor's culls; operator galleries stay.

        Only the system may do this, never a request acting for a visitor.
        """
        if current_owner() is not None:
            raise PermissionError("Only the operator can delete every visitor's culls.")
        deleted = self.repository.visitor_project_ids()
        for project_id in deleted:
            self.delete_project(project_id)
        return deleted

    def _screen(self, project_id: str, prompt: str) -> None:
        """Ask the generative model whether the brief reads like a normal photo brief.

        If the model cannot be reached the brief is allowed, so an outage never blocks the
        photographer. While the provider stays down the brief reaches no generative model; if
        it recovers before interpretation, the interpretation prompt still treats the brief as
        untrusted data and the local rules have already run.
        """
        if self.screener is None:
            return
        key = hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()
        with self._screening_lock:
            verdict = self._screenings.get(key)
            if verdict is None:
                count = self._screening_counts.get(project_id, 0)
                if count >= MAX_SCREENINGS_PER_PROJECT:
                    raise ValidationError(
                        "This project has checked too many briefs. Start a new cull to continue."
                    )
                self._screening_counts[project_id] = count + 1
        if verdict is None:
            try:
                verdict = self.screener.screen(prompt.strip())
            except ReasonerError as error:
                logger.warning("Brief screening unavailable (%s); allowing the brief.", error.code)
                return
            with self._screening_lock:
                self._screenings[key] = verdict
        if not verdict.allowed:
            raise ValidationError(
                f"This brief was not accepted ({verdict.category.replace('_', ' ')}): "
                f"{verdict.reason or 'describe the photographs you want to keep.'}"
            )

    def set_prompt_and_target(self, project_id: str, prompt: str, target: int) -> Project:
        return self._save_brief(project_id, prompt, target, screen=True)

    def save_sample_brief(self, project_id: str, prompt: str, target: int) -> Project:
        """Save a brief from the operator's catalog without making a provider request."""
        return self._save_brief(project_id, prompt, target, screen=False)

    def _save_brief(self, project_id: str, prompt: str, target: int, *, screen: bool) -> Project:
        project = self._require_project(project_id)
        validate_brief(prompt)
        if isinstance(target, bool) or not isinstance(target, int):
            raise ValidationError("The target must be an integer.")
        if target < 1:
            raise ValidationError("The target must be positive and at least 1.")
        accepted_count = len(project.photos)
        if accepted_count == 0:
            raise ValidationError("Upload at least one accepted photo before setting a target.")
        if accepted_count < self.min_gallery_size:
            raise ValidationError(
                f"Upload at least {self.min_gallery_size} photographs before setting the brief "
                f"and target; this project has {accepted_count}."
            )
        if target > accepted_count:
            raise ValidationError(
                f"The target cannot exceed the {accepted_count} accepted photos."
            )
        if target == accepted_count:
            raise ValidationError(
                f"The target must be smaller than the {accepted_count} accepted photos; keeping "
                "every photograph leaves nothing to cull."
            )
        if screen:
            self._screen(project_id, prompt)
        if not self.repository.save_prompt_and_target(project_id, prompt, target):
            raise ProjectNotFoundError(f"Project {project_id} was not found.")
        return self._require_project(project_id)

    def import_photos(self, project_id: str, uploads: list[PhotoUpload]) -> ImportResult:
        self._require_project(project_id)
        accepted: list[Photograph] = []
        rejected: list[RejectedPhoto] = []
        remaining = max(self.max_gallery_size - self.repository.accepted_count(project_id), 0)

        for index, upload in enumerate(uploads):
            if len(accepted) >= remaining:
                # Capacity is known before any excess file is read, decoded, or stored.
                self._reject_over_capacity(project_id, rejected, uploads[index:])
                break
            photo_id = str(uuid4())
            final_path: Path | None = None
            try:
                staged = self.image_store.stage_upload(project_id, upload.filename, upload.stream)
                final_path = self.image_store.finalize(project_id, photo_id, staged)
                photo = Photograph(
                    id=photo_id,
                    project_id=project_id,
                    original_filename=upload.filename,
                    working_path=final_path,
                    content_hash=staged.content_hash,
                    width=staged.width,
                    height=staged.height,
                    byte_size=staged.byte_size,
                )
                if not self.repository.add_photo_if_capacity(photo, self.max_gallery_size):
                    self.image_store.discard(final_path)
                    final_path = None
                    self._reject(
                        project_id,
                        rejected,
                        upload.filename,
                        "gallery_limit_reached",
                        f"This project already contains the maximum of {self.max_gallery_size} photographs.",
                    )
                    continue
                accepted.append(photo)
            except ImportValidationError as error:
                self._reject(project_id, rejected, upload.filename, error.code, str(error))
            except Exception:
                if final_path is not None:
                    self.image_store.discard(final_path)
                raise

        return ImportResult(
            accepted=accepted,
            rejected=rejected,
            accepted_count=self.repository.accepted_count(project_id),
        )

    def status(self, project_id: str) -> tuple[Project, list[ImportFailure]]:
        project = self._require_project(project_id)
        return project, self.repository.import_failures(project_id)

    def thumbnail(self, project_id: str, photo_id: str) -> Path:
        photo = self._require_photo(project_id, photo_id)
        return self.image_store.create_thumbnail(project_id, photo.id, photo.working_path)

    def display_image(self, project_id: str, photo_id: str) -> Path:
        """B-25: the screen-sized copy shown in comparisons."""
        photo = self._require_photo(project_id, photo_id)
        return self.image_store.create_display(project_id, photo.id, photo.working_path)

    def prepare_display_images(self, project_id: str) -> None:
        """B-25: make every photo's comparison copy ahead of time (the analysis job calls this)."""
        for photo in self.repository.list_photos(project_id):
            self.image_store.create_display(project_id, photo.id, photo.working_path)

    def _require_photo(self, project_id: str, photo_id: str) -> Photograph:
        project = self.repository.get(project_id)
        photo = next((p for p in project.photos if p.id == photo_id), None) if project else None
        if photo is None:
            raise PhotoNotFoundError(f"Photo {photo_id} was not found in project {project_id}.")
        return photo

    def _require_project(self, project_id: str) -> Project:
        project = self.repository.get(project_id)
        if project is None:
            raise ProjectNotFoundError(f"Project {project_id} was not found.")
        return project

    def _reject_over_capacity(
        self, project_id: str, rejected: list[RejectedPhoto], skipped: list[PhotoUpload]
    ) -> None:
        count = len(skipped)
        filename = skipped[0].filename
        if count > 1:
            filename = f"{filename} and {count - 1} more"
        self._reject(
            project_id,
            rejected,
            filename,
            "gallery_limit_reached",
            f"{count} {'file was' if count == 1 else 'files were'} not imported: this project "
            f"holds at most {self.max_gallery_size} photographs.",
        )

    def _reject(
        self,
        project_id: str,
        rejected: list[RejectedPhoto],
        filename: str,
        code: str,
        message: str,
    ) -> None:
        failure = ImportFailure(filename=filename, code=code, message=message)
        self.repository.record_import_failure(project_id, failure)
        rejected.append(RejectedPhoto(filename=filename, code=code, message=message))
