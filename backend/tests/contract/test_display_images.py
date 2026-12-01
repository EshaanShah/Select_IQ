"""B-25 (#65): comparisons show a screen-sized image, not the full original upload.

A phone original is 3-5 MB, so each comparison pair cost 6-10 MB through the public tunnel
and appeared slowly. The display rendition is at most 1600 px on its long edge: sharp on a
phone or laptop screen, a fraction of the bytes. The original stays untouched for export.
"""

import threading
from io import BytesIO

from conftest import DEMO_BRIEF
from fastapi.testclient import TestClient
from PIL import Image

from selectiq.api.main import create_app
from selectiq.api.routes.comparisons import comparison_service as comparison_service_dependency
from selectiq.api.routes.projects import project_service as project_service_dependency
from selectiq.application.comparison_service import ComparisonService
from selectiq.application.project_service import PhotoUpload, ProjectService
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.image_store import LocalImageStore
from selectiq.infrastructure.model_adapters import DeterministicVisualEncoder
from selectiq.intelligence.feature_extractor import FeatureExtractor
from selectiq.intelligence.pair_selector import DeterministicPairSelector
from selectiq.jobs.analyze_gallery import GalleryAnalysisRunner


def camera_jpeg(size: tuple[int, int], seed: int = 0, orientation: int | None = None) -> bytes:
    """A noisy, phone-sized JPEG (noise keeps it as large as a real photo)."""
    image = Image.effect_noise(size, 60 + seed).convert("RGB")
    output = BytesIO()
    exif = Image.Exif()
    if orientation is not None:
        exif[0x0112] = orientation
    image.save(output, format="JPEG", quality=92, exif=exif)
    return output.getvalue()


def client_with_large_photos(tmp_path, project_service: ProjectService) -> TestClient:
    service = ProjectService(
        project_service.repository,
        LocalImageStore(tmp_path, 25 * 1024 * 1024, 60_000_000),
        max_gallery_size=30,
        min_gallery_size=1,
    )
    app = create_app()
    comparisons = ComparisonService(
        repository=service.repository, pair_selector=DeterministicPairSelector(), comparison_budget=5
    )
    app.dependency_overrides[project_service_dependency] = lambda: service
    app.dependency_overrides[comparison_service_dependency] = lambda: comparisons
    return TestClient(app)


def upload(client: TestClient, photos: list[bytes]) -> tuple[str, list[str]]:
    project_id = client.post("/projects").json()["projectId"]
    response = client.post(
        f"/projects/{project_id}/photos",
        files=[("files", (f"IMG_{i:04d}.jpg", BytesIO(data), "image/jpeg")) for i, data in enumerate(photos)],
    )
    assert response.status_code == 200, response.text
    return project_id, [photo["photoId"] for photo in response.json()["accepted"]]


def test_a_phone_photo_is_served_at_screen_size(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    original = camera_jpeg((4032, 3024))
    project_id, (photo_id,) = upload(client, [original])

    response = client.get(f"/projects/{project_id}/photos/{photo_id}/display")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, max-age=3600"
    with Image.open(BytesIO(response.content)) as image:
        assert max(image.size) == 1600
        assert image.size == (1600, 1200)  # aspect ratio kept
    assert len(response.content) < len(original) / 3


def test_a_small_photo_is_not_enlarged(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    project_id, (photo_id,) = upload(client, [camera_jpeg((900, 600))])

    response = client.get(f"/projects/{project_id}/photos/{photo_id}/display")

    with Image.open(BytesIO(response.content)) as image:
        assert image.size == (900, 600)


def test_a_rotated_phone_photo_is_shown_upright(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    # Stored landscape with EXIF "rotate 90": a portrait photo, as iPhones save them.
    project_id, (photo_id,) = upload(client, [camera_jpeg((2000, 1500), orientation=6)])

    response = client.get(f"/projects/{project_id}/photos/{photo_id}/display")

    with Image.open(BytesIO(response.content)) as image:
        assert image.size == (1200, 1600)


def test_comparisons_use_the_display_image(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    project_id, photo_ids = upload(client, [camera_jpeg((1800, 1200), seed=i) for i in range(3)])

    pair = client.get(f"/projects/{project_id}/comparisons/next").json()

    for side in ("photoA", "photoB"):
        photo_id = pair[side]["photoId"]
        assert photo_id in photo_ids
        assert pair[side]["imageUrl"] == f"/projects/{project_id}/photos/{photo_id}/display"
        assert client.get(pair[side]["imageUrl"]).status_code == 200


def test_the_original_upload_is_unchanged(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    original = camera_jpeg((2400, 1600))
    project_id, (photo_id,) = upload(client, [original])
    client.get(f"/projects/{project_id}/photos/{photo_id}/display")

    assert client.get(f"/projects/{project_id}/photos/{photo_id}/content").content == original


def test_display_images_cannot_cross_project_boundaries(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    first_project, _ = upload(client, [camera_jpeg((800, 600))])
    _, (other_photo,) = upload(client, [camera_jpeg((800, 600), seed=1)])

    response = client.get(f"/projects/{first_project}/photos/{other_photo}/display")

    assert response.status_code == 404


def test_display_images_are_deleted_with_the_project(tmp_path, project_service) -> None:
    client = client_with_large_photos(tmp_path, project_service)
    project_id, (photo_id,) = upload(client, [camera_jpeg((2400, 1600))])
    client.get(f"/projects/{project_id}/photos/{photo_id}/display")
    assert (tmp_path / "projects" / project_id / "display" / f"{photo_id}.jpg").is_file()

    assert client.delete(f"/projects/{project_id}").status_code == 204

    assert not (tmp_path / "projects" / project_id).exists()



# --- display copies are made in the background during analysis ----------------------------


def gallery(tmp_path, project_service) -> tuple[ProjectService, str]:
    service = ProjectService(
        project_service.repository,
        LocalImageStore(tmp_path, 25 * 1024 * 1024, 60_000_000),
        max_gallery_size=30,
        min_gallery_size=1,
    )
    project = service.create_project()
    service.import_photos(
        project.id,
        [PhotoUpload(f"IMG_{i}.jpg", BytesIO(camera_jpeg((1800, 1200), seed=i))) for i in range(3)],
    )
    service.set_prompt_and_target(project.id, DEMO_BRIEF, 2)
    return service, project.id


def analyze(tmp_path, service: ProjectService, project_id: str, prepare) -> None:
    extractor = FeatureExtractor(
        service.repository, NumpyEmbeddingCache(tmp_path / "cache"), DeterministicVisualEncoder()
    )
    runner = GalleryAnalysisRunner(service.repository, extractor, prepare_photos=prepare)
    runner.submit(project_id, DEMO_BRIEF)
    runner.shutdown()


def test_analysis_asks_for_the_display_copies_of_its_gallery(tmp_path, project_service) -> None:
    service, project_id = gallery(tmp_path, project_service)
    prepared, calls = threading.Event(), []

    def prepare(requested: str) -> None:
        calls.append(requested)
        prepared.set()

    analyze(tmp_path, service, project_id, prepare)

    assert prepared.wait(5)
    assert calls == [project_id]


def test_preparing_a_gallery_makes_every_display_copy(tmp_path, project_service) -> None:
    service, project_id = gallery(tmp_path, project_service)

    service.prepare_display_images(project_id)

    photos = service.repository.list_photos(project_id)
    assert len(photos) == 3
    for photo in photos:
        assert (tmp_path / "projects" / project_id / "display" / f"{photo.id}.jpg").is_file()


def test_a_failure_preparing_copies_never_fails_the_analysis(tmp_path, project_service) -> None:
    service, project_id = gallery(tmp_path, project_service)

    def broken(requested: str) -> None:
        raise OSError("disk full")

    analyze(tmp_path, service, project_id, broken)

    photos = service.repository.list_photos(project_id)
    assert photos and all(photo.state.value == "completed" for photo in photos)
