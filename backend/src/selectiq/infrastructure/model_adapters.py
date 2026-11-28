import hashlib
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np
from PIL import Image, ImageOps


class VisualEncoder(Protocol):
    model_name: str
    checkpoint: str
    fingerprint: str
    dimension: int | None

    def encode_images(self, image_paths: Sequence[Path]) -> np.ndarray: ...

    def encode_text(self, text: str) -> np.ndarray: ...


class ModelLoadError(RuntimeError):
    pass


_SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+|\n+")


def split_for_context(text: str, count_tokens: Callable[[str], int], limit: int) -> list[str]:
    """Split text into pieces that each fit a text encoder's token window.

    CLIP's text tower has a fixed 77-token context (75 plus start and end markers) and
    silently drops anything longer. Pieces break at sentence ends where possible, then at
    word boundaries, so every word of the brief is encoded.
    """
    text = text.strip()
    if count_tokens(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in (part.strip() for part in _SENTENCE_BREAK.split(text)):
        if not sentence:
            continue
        for unit in _fit_words(sentence, count_tokens, limit):
            candidate = f"{current} {unit}".strip()
            if current and count_tokens(candidate) > limit:
                pieces.append(current)
                current = unit
            else:
                current = candidate
    if current:
        pieces.append(current)
    return pieces


def _fit_words(sentence: str, count_tokens: Callable[[str], int], limit: int) -> list[str]:
    if count_tokens(sentence) <= limit:
        return [sentence]
    parts: list[str] = []
    current = ""
    for word in sentence.split():
        candidate = f"{current} {word}".strip()
        if current and count_tokens(candidate) > limit:
            parts.append(current)
            current = word
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


class DeterministicVisualEncoder:
    """Fast test adapter that preserves the production image/text contract."""

    def __init__(self, dimension: int = 8, fail_names: set[str] | None = None):
        self.model_name = "deterministic-test"
        self.checkpoint = "v1"
        self.fingerprint = "deterministic-test-v1"
        self.dimension = dimension
        self.fail_names = fail_names or set()
        self.image_calls = 0
        self.text_calls = 0

    def _vector(self, value: bytes) -> np.ndarray:
        digest = hashlib.sha256(value).digest()
        raw = np.frombuffer(digest, dtype=np.uint8)[: self.dimension].astype(np.float32) + 1.0
        return raw / np.linalg.norm(raw)

    def encode_images(self, image_paths: Sequence[Path]) -> np.ndarray:
        self.image_calls += 1
        vectors = []
        for path in image_paths:
            if path.name in self.fail_names:
                raise RuntimeError(f"Injected inference failure for {path.name}")
            vectors.append(self._vector(path.read_bytes()))
        return np.stack(vectors) if vectors else np.empty((0, self.dimension), dtype=np.float32)

    def encode_text(self, text: str) -> np.ndarray:
        self.text_calls += 1
        return self._vector(text.encode("utf-8"))


class OpenClipVisualEncoder:
    def __init__(
        self,
        model_name: str,
        checkpoint: str,
        device: str = "auto",
        feature_version: str = "1",
    ) -> None:
        self.model_name = model_name
        self.checkpoint = checkpoint
        self.requested_device = device
        self.fingerprint = hashlib.sha256(
            f"openclip:{model_name}:{checkpoint}:rgb-exif-v1:{feature_version}".encode()
        ).hexdigest()[:24]
        self.dimension: int | None = None
        self.device = "cpu"
        self._model = None
        self._preprocess = None
        self._tokenizer = None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            import open_clip
            import torch

            if self.requested_device == "auto":
                self.device = "mps" if torch.backends.mps.is_available() else "cpu"
            else:
                self.device = self.requested_device
            model, _, preprocess = open_clip.create_model_and_transforms(
                self.model_name, pretrained=self.checkpoint, device=self.device
            )
        except Exception as error:
            raise ModelLoadError(f"Could not load {self.model_name}: {error}") from error
        model.eval()
        self._model = model
        self._preprocess = preprocess
        self._tokenizer = open_clip.get_tokenizer(self.model_name)

    def encode_images(self, image_paths: Sequence[Path]) -> np.ndarray:
        self._load()
        import torch

        tensors = []
        for path in image_paths:
            with Image.open(path) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                tensors.append(self._preprocess(image))
        if not tensors:
            return np.empty((0, self.dimension or 0), dtype=np.float32)
        batch = torch.stack(tensors).to(self.device)
        with torch.inference_mode():
            encoded = self._model.encode_image(batch, normalize=True)
        result = encoded.detach().float().cpu().numpy()
        self.dimension = int(result.shape[1])
        return result

    def encode_text(self, text: str) -> np.ndarray:
        if not text.strip():
            raise ValueError("Prompt must not be blank.")
        self._load()
        import torch

        context = int(getattr(self._tokenizer, "context_length", 77) or 77)
        pieces = split_for_context(text, self._count_tokens, context - 2)
        tokens = self._tokenizer(pieces).to(self.device)
        with torch.inference_mode():
            encoded = self._model.encode_text(tokens, normalize=True)
        # A long brief is the normalized mean of its pieces; a short one is unchanged.
        combined = encoded.mean(dim=0)
        result = (combined / combined.norm()).detach().float().cpu().numpy()
        self.dimension = int(result.size)
        return result

    def _count_tokens(self, text: str) -> int:
        encode = getattr(self._tokenizer, "encode", None)
        if callable(encode):
            return len(encode(text))
        return len(text.split()) * 2  # conservative fallback for tokenizers without encode()
