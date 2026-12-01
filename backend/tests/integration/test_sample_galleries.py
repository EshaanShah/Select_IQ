import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from selectiq.api.limits import VisitorLimits
from selectiq.api.main import create_app
from selectiq.api.routes import projects, recommendations, sample_galleries
from selectiq.application.project_service import ProjectService
from selectiq.infrastructure.settings import Settings

BRIEF = "Keep the decisive action and candid reactions."
SAMPLES = [("lethal-shooter", 40, 8), ("kams-game", 40, 8), ("uva", 200, 30)]


@pytest.fixture
def setup(tmp_path, monkeypatch, project_service: ProjectService, jpeg_bytes: bytes, stack):
    root = tmp_path / "catalog"
    root.mkdir()
    entries = []
    for sample_id, count, target in SAMPLES:
        directory = root / sample_id
        directory.mkdir()
        for index in range(count):
            (directory / f"{index:03}.jpg").write_bytes(jpeg_bytes)
        entries.append({
            "id": sample_id, "folder": sample_id, "name": sample_id.title(),
            "photoCount": count, "brief": BRIEF, "target": target,
        })
    (root / "manifest.json").write_text(json.dumps(entries))
    project_service.max_gallery_size = 200
    app = create_app()
    app.dependency_overrides[projects.project_service] = lambda: project_service
    app.dependency_overrides[recommendations.recommendation_service] = lambda: stack.recommendations()
    monkeypatch.setattr(sample_galleries, "get_settings", lambda: Settings(sample_gallery_root=root))
    return app, root, project_service


def hashes(path: Path) -> dict[str, str]:
    return {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in path.glob("*.jpg")}


@pytest.mark.parametrize(("sample_id", "count", "target"), SAMPLES)
def test_sample_import_copies_files_and_keeps_sources(setup, sample_id, count, target):
    app, root, service = setup
    client = TestClient(app)
    before = hashes(root / sample_id)
    catalog = client.get("/sample-galleries").json()
    assert [sample["photoCount"] for sample in catalog] == [40, 40, 200]
    assert all(set(sample) == {"id", "name", "photoCount", "brief", "target"} for sample in catalog)

    response = client.post(f"/sample-galleries/{sample_id}/projects")
    assert response.status_code == 201, response.text
    project = response.json()
    project_id = project["projectId"]
    assert project["acceptedCount"] == len(project["photos"]) == count
    assert project["target"] == target
    assert project["prompt"] == BRIEF
    assert project["analysisStatus"] == "idle"
    assert client.get(f"/projects/{project_id}/status").json() == project
    working = service.get_project(project_id).photos
    assert {photo.original_filename: photo.content_hash for photo in working} == before
    assert all(not photo.working_path.is_relative_to(root) for photo in working)
    assert client.delete(f"/projects/{project_id}").status_code == 204
    assert all(not photo.working_path.exists() for photo in working)
    assert hashes(root / sample_id) == before


def test_sample_projects_are_private_to_each_browser(setup):
    app, _, _ = setup
    alice = TestClient(app)
    bob = TestClient(app)
    alice_sample = alice.post("/sample-galleries/kams-game/projects").json()
    bob_sample = bob.post("/sample-galleries/kams-game/projects").json()
    alice_id, bob_id = alice_sample["projectId"], bob_sample["projectId"]
    assert alice_id != bob_id
    assert [row["projectId"] for row in alice.get("/projects").json()] == [alice_id]
    assert [row["projectId"] for row in bob.get("/projects").json()] == [bob_id]
    photo_id = alice_sample["photos"][0]["photoId"]
    for route in (
        "status", f"photos/{photo_id}/content", f"photos/{photo_id}/thumbnail",
        "recommendations/export",
    ):
        assert bob.get(f"/projects/{alice_id}/{route}").status_code == 404
    assert bob.delete(f"/projects/{alice_id}").status_code == 404


def test_corrupt_jpeg_rolls_back_existing_import_batches(setup):
    app, root, service = setup
    (root / "kams-game" / "039.jpg").write_bytes(b"invalid jpeg")
    client = TestClient(app)
    response = client.post("/sample-galleries/kams-game/projects")
    assert response.status_code == 503
    assert str(root) not in response.text
    assert client.get("/projects").json() == []
    assert not list((service.image_store.data_root / "projects").iterdir())


def test_interrupted_sample_can_be_retried_without_leaving_a_partial_project(setup, monkeypatch):
    app, _, service = setup
    client = TestClient(app)
    normal_import = service.import_photos
    batches = 0

    def interrupt_second_batch(project_id, uploads):
        nonlocal batches
        batches += 1
        if batches == 2:
            raise OSError("Sample disk temporarily unavailable.")
        return normal_import(project_id, uploads)

    monkeypatch.setattr(service, "import_photos", interrupt_second_batch)
    assert client.post("/sample-galleries/kams-game/projects").status_code == 503
    assert client.get("/projects").json() == []
    assert not list((service.image_store.data_root / "projects").iterdir())
    retried = client.post("/sample-galleries/kams-game/projects")
    assert retried.status_code == 201, retried.text
    assert retried.json()["acceptedCount"] == 40


def test_unavailable_samples_are_not_offered(setup, monkeypatch):
    app, root, service = setup
    service.max_gallery_size = 40
    (root / "kams-game" / "039.jpg").unlink()
    entries = json.loads((root / "manifest.json").read_text())
    entries.append({**entries[0], "id": "outside", "folder": ".."})
    entries.append({"id": "malformed"})
    (root / "manifest.json").write_text(json.dumps(entries))
    client = TestClient(app)
    assert [sample["id"] for sample in client.get("/sample-galleries").json()] == ["lethal-shooter"]
    for sample_id in ("uva", "kams-game", "outside", "unknown"):
        assert client.post(f"/sample-galleries/{sample_id}/projects").status_code == 404
    (root / "manifest.json").write_text("{invalid")
    assert client.get("/sample-galleries").json() == []
    monkeypatch.setattr(
        sample_galleries, "get_settings", lambda: Settings(sample_gallery_root=None)
    )
    assert client.get("/sample-galleries").json() == []


def test_sample_import_uses_the_existing_public_project_limit(setup, monkeypatch):
    app, _, _ = setup
    limits = VisitorLimits(projects_per_hour=1, ai_requests_per_hour=1)
    monkeypatch.setattr(projects, "get_visitor_limits", lambda: limits)
    client = TestClient(app)
    assert client.post("/sample-galleries/kams-game/projects").status_code == 201
    assert client.post("/projects").status_code == 429
    assert client.post("/sample-galleries/kams-game/projects").status_code == 429
