import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, TypeAdapter
from pydantic import ValidationError as SchemaError

from selectiq.application.project_service import validate_brief
from selectiq.domain.errors import ValidationError

logger = logging.getLogger(__name__)
JPEG_SUFFIXES = {".jpg", ".jpeg"}


class SampleEntry(BaseModel):
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    folder: Path
    photoCount: Annotated[int, Field(strict=True, ge=2)]
    brief: str
    target: Annotated[int, Field(strict=True, ge=1)]


@dataclass(frozen=True, slots=True)
class SampleGallery:
    entry: SampleEntry
    files: tuple[Path, ...]


def load_samples(root: Path | None, minimum: int, maximum: int) -> list[SampleGallery]:
    if root is None:
        return []
    try:
        root = root.resolve()
        rows = TypeAdapter(list[object]).validate_json((root / "manifest.json").read_bytes())
    except (OSError, RuntimeError, SchemaError):
        logger.warning("Sample gallery manifest could not be loaded.", exc_info=True)
        return []

    samples: list[SampleGallery] = []
    seen: set[str] = set()
    for row in rows:
        try:
            entry = SampleEntry.model_validate(row)
            if entry.id in seen:
                raise ValueError("Duplicate sample ID.")
            seen.add(entry.id)
            validate_brief(entry.brief)
            folder = (root / entry.folder).resolve()
            if entry.folder.is_absolute() or folder == root or not folder.is_relative_to(root):
                raise ValueError("Gallery folder must be inside the catalog root.")
            if not minimum <= entry.photoCount <= maximum or entry.target >= entry.photoCount:
                raise ValueError("Photo count or requested target is outside the allowed range.")
            files = tuple(
                path
                for path in sorted(folder.iterdir())
                if not path.name.startswith(".")
                and path.suffix.lower() in JPEG_SUFFIXES
                and not path.is_symlink()
                and path.is_file()
            )
            if len(files) != entry.photoCount:
                raise ValueError("Gallery does not have its configured JPEG count.")
        except (OSError, RuntimeError, SchemaError, ValidationError, ValueError) as error:
            logger.warning("Skipping an invalid sample gallery: %s", error)
            continue
        samples.append(SampleGallery(entry, files))
    return sorted(samples, key=lambda gallery: gallery.entry.photoCount)
