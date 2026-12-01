import time
from io import BytesIO
from threading import Event

from conftest import make_jpeg
from fastapi.testclient import TestClient

from selectiq.api.main import create_app
from selectiq.api.routes.projects import analysis_service as analysis_service_dependency
from selectiq.api.routes.projects import project_service as project_service_dependency
from selectiq.application.analysis_service import AnalysisService
from selectiq.application.project_service import ProjectService
from selectiq.infrastructure.embedding_cache import NumpyEmbeddingCache
from selectiq.infrastructure.model_adapters import DeterministicVisualEncoder
from selectiq.intelligence.feature_extractor import FeatureExtractor
from selectiq.jobs.analyze_gallery import GalleryAnalysisRunner


def test_analysis_endpoint_reports_completion_and_cache_reuse(
    project_service: ProjectService, jpeg_bytes: bytes, tmp_path
) -> None:
    extractor = FeatureExtractor(
        project_service.repository,
        NumpyEmbeddingCache(tmp_path / "cache"),
        DeterministicVisualEncoder(),
    )
    runner = GalleryAnalysisRunner(project_service.repository, extractor)
    service = AnalysisService(project_service.repository, runner)
    app = create_app()
    app.dependency_overrides[project_service_dependency] = lambda: project_service
    app.dependency_overrides[analysis_service_dependency] = lambda: service
    client = TestClient(app)
    project_id = client.post("/projects").json()["projectId"]
    uploaded = client.post(
        f"/projects/{project_id}/photos",
        files=[
            ("files", ("photo.jpg", BytesIO(jpeg_bytes), "image/jpeg")),
            ("files", ("other.jpg", BytesIO(make_jpeg(color="#204060")), "image/jpeg")),
        ],
    )
    photo_id = uploaded.json()["accepted"][0]["photoId"]
    brief = client.post(
        f"/projects/{project_id}/brief",
        json={"prompt": "Prioritize warm candid moments.", "target": 1},
    )
    assert brief.status_code == 200

    started = client.post(f"/projects/{project_id}/analyze")
    assert started.status_code == 202
    for _ in range(100):
        status = client.get(f"/projects/{project_id}/status").json()
        if status["analysisStatus"] == "completed":
            break
        time.sleep(0.01)
    assert status["analysisCompleted"] == 2
    assert status["analysisFailed"] == 0
    assert status["analysisModel"] == "deterministic-test"
    feature = project_service.repository.get_feature(photo_id)
    assert feature is not None and feature.prompt_hash and feature.brief_relevance is not None
    assert client.post(f"/projects/{project_id}/analyze").status_code == 200
    runner.shutdown()


def test_analysis_requires_a_known_nonempty_project(
    project_service: ProjectService, jpeg_bytes: bytes, tmp_path
) -> None:
    runner = GalleryAnalysisRunner(
        project_service.repository,
        FeatureExtractor(
            project_service.repository,
            NumpyEmbeddingCache(tmp_path / "cache"),
            DeterministicVisualEncoder(),
        ),
    )
    service = AnalysisService(project_service.repository, runner)
    app = create_app()
    app.dependency_overrides[project_service_dependency] = lambda: project_service
    app.dependency_overrides[analysis_service_dependency] = lambda: service
    client = TestClient(app)

    assert client.post("/projects/not-a-project/analyze").status_code == 404
    project_id = client.post("/projects").json()["projectId"]
    assert client.post(f"/projects/{project_id}/analyze").status_code == 409
    client.post(
        f"/projects/{project_id}/photos",
        files=[("files", ("photo.jpg", BytesIO(jpeg_bytes), "image/jpeg"))],
    )
    missing_brief = client.post(f"/projects/{project_id}/analyze")
    assert missing_brief.status_code == 409
    assert "brief" in missing_brief.json()["detail"].lower()
    runner.shutdown()


class HeldEncoder(DeterministicVisualEncoder):
    """Stops where real OpenCLIP is slow: before any image, or before the brief's text."""

    def __init__(self, hold: str) -> None:
        super().__init__()
        self.hold = hold
        self.reached = Event()
        self.release = Event()

    def _wait(self, point: str) -> None:
        if point == self.hold:
            self.reached.set()
            assert self.release.wait(timeout=10)

    def encode_images(self, image_paths):
        self._wait("images")
        return super().encode_images(image_paths)

    def encode_text(self, text):
        self._wait("text")
        return super().encode_text(text)


def analyzing_client(project_service: ProjectService, encoder: HeldEncoder, tmp_path):
    extractor = FeatureExtractor(
        project_service.repository, NumpyEmbeddingCache(tmp_path / "cache"), encoder
    )
    runner = GalleryAnalysisRunner(project_service.repository, extractor)
    service = AnalysisService(project_service.repository, runner)
    app = create_app()
    app.dependency_overrides[project_service_dependency] = lambda: project_service
    app.dependency_overrides[analysis_service_dependency] = lambda: service
    return TestClient(app), runner


def start_cull(client: TestClient) -> str:
    project_id = client.post("/projects").json()["projectId"]
    client.post(
        f"/projects/{project_id}/photos",
        files=[
            ("files", (f"{color}.jpg", BytesIO(make_jpeg(color=f"#{color}")), "image/jpeg"))
            for color in ("204060", "604020")
        ],
    )
    client.post(
        f"/projects/{project_id}/brief", json={"prompt": "Prioritize candid moments.", "target": 1}
    )
    assert client.post(f"/projects/{project_id}/analyze").status_code == 202
    return project_id


def test_status_stays_running_while_the_brief_is_still_being_encoded(
    project_service: ProjectService, tmp_path
) -> None:
    """Every photo is done but none is scored yet: "idle" here made the page stop polling."""
    encoder = HeldEncoder("text")
    client, runner = analyzing_client(project_service, encoder, tmp_path)
    project_id = start_cull(client)
    assert encoder.reached.wait(timeout=10)
    try:
        status = client.get(f"/projects/{project_id}/status").json()
        assert status["analysisCompleted"] == 2
        assert status["analysisStatus"] == "running"
    finally:
        encoder.release.set()
        runner.shutdown()
    assert client.get(f"/projects/{project_id}/status").json()["analysisStatus"] == "completed"


def test_status_reports_a_gallery_queued_behind_another_visitor(
    project_service: ProjectService, tmp_path
) -> None:
    encoder = HeldEncoder("images")
    client, runner = analyzing_client(project_service, encoder, tmp_path)
    start_cull(client)
    assert encoder.reached.wait(timeout=10)
    try:
        waiting = start_cull(client)
        status = client.get(f"/projects/{waiting}/status").json()
        assert status["analysisStatus"] == "queued"
    finally:
        encoder.release.set()
        runner.shutdown()
    assert client.get(f"/projects/{waiting}/status").json()["analysisStatus"] == "completed"
