import hashlib
import shutil
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from selectiq.domain.errors import ImportValidationError


@dataclass(frozen=True, slots=True)
class StagedImage:
    temporary_path: Path
    original_filename: str
    safe_filename: str
    content_hash: str
    width: int
    height: int
    byte_size: int


class ImageStore(Protocol):
    def stage_upload(
        self, project_id: str, original_filename: str, source: BinaryIO
    ) -> StagedImage: ...

    def finalize(self, project_id: str, photo_id: str, staged: StagedImage) -> Path: ...

    def discard(self, path: Path) -> None: ...

    def create_thumbnail(self, project_id: str, photo_id: str, source: Path) -> Path: ...

    def create_display(self, project_id: str, photo_id: str, source: Path) -> Path: ...

    def write_export(self, project_id: str, filename: str, content: str) -> Path: ...

    def delete_project(self, project_id: str) -> None: ...


class LocalImageStore:
    chunk_size = 1024 * 1024
    thumbnail_size = 512
    # B-25: screen-sized copy for comparisons; sharp on phones and laptops, ~10x fewer bytes.
    display_size = 1600
    # Pillow reports camera JPEGs with an MPF multi-picture container as MPO.
    # The primary frame is still JPEG-encoded and is safe for the existing image pipeline.
    jpeg_formats = frozenset({"JPEG", "MPO"})

    def __init__(self, data_root: Path, max_file_size_bytes: int, max_decoded_pixels: int):
        self.data_root = data_root
        self.max_file_size_bytes = max_file_size_bytes
        self.max_decoded_pixels = max_decoded_pixels

    def stage_upload(
        self, project_id: str, original_filename: str, source: BinaryIO
    ) -> StagedImage:
        suffix = Path(original_filename).suffix.lower()
        if suffix not in {".jpg", ".jpeg"}:
            raise ImportValidationError(
                "unsupported_file_type", "Only .jpg and .jpeg photographs are supported."
            )

        safe_filename = self._safe_filename(original_filename)
        incoming = self.data_root / "projects" / project_id / ".incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        temporary_path = incoming / f"{uuid4()}.part"
        digest = hashlib.sha256()
        byte_size = 0

        try:
            source.seek(0)
            with temporary_path.open("wb") as destination:
                while chunk := source.read(self.chunk_size):
                    byte_size += len(chunk)
                    if byte_size > self.max_file_size_bytes:
                        raise ImportValidationError(
                            "file_too_large",
                            f"The photograph exceeds the {self.max_file_size_bytes // (1024 * 1024)} MB limit.",
                        )
                    digest.update(chunk)
                    destination.write(chunk)

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(temporary_path) as image:
                        if image.format not in self.jpeg_formats:
                            raise ImportValidationError(
                                "invalid_jpeg", "The file is not encoded as a JPEG photograph."
                            )
                        width, height = image.size
                        if width * height > self.max_decoded_pixels:
                            megapixels = self.max_decoded_pixels / 1_000_000
                            raise ImportValidationError(
                                "pixel_limit_exceeded",
                                f"The photograph exceeds the {megapixels:g} megapixel limit.",
                            )
                        image.verify()
            except ImportValidationError:
                raise
            except (Image.DecompressionBombError, Image.DecompressionBombWarning):
                megapixels = self.max_decoded_pixels / 1_000_000
                raise ImportValidationError(
                    "pixel_limit_exceeded",
                    f"The photograph exceeds the {megapixels:g} megapixel limit.",
                ) from None
            except (OSError, UnidentifiedImageError):
                raise ImportValidationError(
                    "invalid_jpeg", "The JPEG could not be decoded and may be corrupt."
                ) from None

            return StagedImage(
                temporary_path=temporary_path,
                original_filename=original_filename,
                safe_filename=safe_filename,
                content_hash=digest.hexdigest(),
                width=width,
                height=height,
                byte_size=byte_size,
            )
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

    def finalize(self, project_id: str, photo_id: str, staged: StagedImage) -> Path:
        photo_directory = self.data_root / "projects" / project_id / "sources" / photo_id
        photo_directory.mkdir(parents=True, exist_ok=False)
        final_path = photo_directory / staged.safe_filename
        try:
            staged.temporary_path.replace(final_path)
        except Exception:
            shutil.rmtree(photo_directory, ignore_errors=True)
            staged.temporary_path.unlink(missing_ok=True)
            raise
        return final_path

    def discard(self, path: Path) -> None:
        if path.exists():
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
                parent = path.parent
                if parent.name != ".incoming":
                    parent.rmdir()

    def create_thumbnail(self, project_id: str, photo_id: str, source: Path) -> Path:
        return self._rendition(project_id, photo_id, source, "thumbnails", self.thumbnail_size, 85)

    def create_display(self, project_id: str, photo_id: str, source: Path) -> Path:
        return self._rendition(project_id, photo_id, source, "display", self.display_size, 82)

    def _rendition(
        self, project_id: str, photo_id: str, source: Path, folder: str, size: int, quality: int
    ) -> Path:
        """An upright, downscaled JPEG copy, made once and reused; never enlarged."""
        target = self.data_root / "projects" / project_id / folder / f"{photo_id}.jpg"
        if target.exists():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(f".{uuid4()}.part")
        try:
            with Image.open(source) as image:
                image.draft("RGB", (size, size))  # decode a large JPEG at reduced scale: faster
                preview = ImageOps.exif_transpose(image).convert("RGB")
                preview.thumbnail((size, size))
                preview.save(partial, format="JPEG", quality=quality)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        return target

    def write_export(self, project_id: str, filename: str, content: str) -> Path:
        directory = self.data_root / "exports" / project_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / Path(filename).name
        partial = path.with_suffix(f".{uuid4()}.part")
        try:
            partial.write_text(content, encoding="utf-8", newline="")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
        return path

    def delete_project(self, project_id: str) -> None:
        """Remove a project's working copies, thumbnails, and exports. Originals are never here."""
        name = Path(project_id).name
        if not name or name != project_id:
            raise ValueError("Invalid project identifier.")
        for directory in (self.data_root / "projects" / name, self.data_root / "exports" / name):
            shutil.rmtree(directory, ignore_errors=True)

    @staticmethod
    def _safe_filename(filename: str) -> str:
        normalized = filename.replace("\\", "/")
        safe = Path(normalized).name.replace("\x00", "_")
        return safe or "upload.jpg"

