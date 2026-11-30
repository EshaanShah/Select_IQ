"""B-01: the gallery-size limit is a deliberate, documented setting, not the old sheet limit."""

import pytest
from pydantic import ValidationError

from selectiq.infrastructure.settings import MAX_SUPPORTED_GALLERY_SIZE, Settings


def test_default_stays_at_the_alpha_kiosk_size() -> None:
    assert Settings(_env_file=None).max_gallery_size == 30


def test_galleries_past_the_old_36_photo_ceiling_can_be_configured() -> None:
    assert Settings(max_gallery_size=37, _env_file=None).max_gallery_size == 37
    assert Settings(max_gallery_size=300, _env_file=None).max_gallery_size == 300
    assert MAX_SUPPORTED_GALLERY_SIZE == 300


def test_sizes_beyond_the_benchmarked_ceiling_are_rejected() -> None:
    with pytest.raises(ValidationError, match="300"):
        Settings(max_gallery_size=301, _env_file=None)
