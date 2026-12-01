"""B-15 (#44): a public demo behind one HTTPS link that visitors open from a QR code.

- The API serves the built frontend itself. Page and API then share one origin, so the
  tunnel needs a single hostname and the visitor cookie is first-party on phones.
- Per-visitor limits keep one visitor from using up the shared Groq quota.
- An operator cleanup deletes every visitor's culls after the event.

The tests run the real dependency wiring (fake encoder and reasoner) over a temporary
database migrated with Alembic.
"""

import time
from io import BytesIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from conftest import DEMO_BRIEF, distinct_jpegs
from fastapi.testclient import TestClient
from pydantic import ValidationError

from selectiq.api import dependencies
from selectiq.api.main import create_app
from selectiq.infrastructure.settings import Settings

INDEX = "<!doctype html><title>SelectIQ</title><div id=root></div>"


def clear_dependency_caches() -> None:
    if dependencies.get_analysis_runner.cache_info().currsize:
        dependencies.get_analysis_runner().shutdown()
    for name in dir(dependencies):
        cached = getattr(dependencies, name)
        if callable(getattr(cached, "cache_clear", None)):
            cached.cache_clear()


@pytest.fixture
def frontend_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX)
    (dist / "assets" / "index-abc123.js").write_text("console.log('selectiq');")
    (dist / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (tmp_path / "secret.txt").write_text("outside the build")
    return dist


@pytest.fixture
def live(tmp_path: Path, monkeypatch):
    """Start the app with extra SELECTIQ_* settings; returns (app, data_root)."""
    database_url = f"sqlite:///{tmp_path / 'public.sqlite3'}"
    base = {
        "SELECTIQ_DATA_ROOT": str(tmp_path / "var"),
        "SELECTIQ_DATABASE_URL": database_url,
        "SELECTIQ_MODEL_ADAPTER": "fake",
        "SELECTIQ_REASONER": "fake",
        "SELECTIQ_BRIEF_SCREENING": "false",
        "SELECTIQ_MIN_GALLERY_SIZE": "2",
    }
    for key, value in base.items():
        monkeypatch.setenv(key, value)
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(backend_root / "alembic.ini")
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    def start(**settings: str):
        for key, value in {**base, **settings}.items():
            monkeypatch.setenv(key, value)
        clear_dependency_caches()
        return create_app(), tmp_path / "var"

    yield start
    clear_dependency_caches()


def upload(client: TestClient, project_id: str, count: int = 3):
    return client.post(
        f"/projects/{project_id}/photos",
        files=[
            ("files", (f"frame-{index:02d}.jpg", BytesIO(data), "image/jpeg"))
            for index, data in enumerate(distinct_jpegs(count))
        ],
    )


def analyzed_cull(client: TestClient) -> str:
    project_id = client.post("/projects").json()["projectId"]
    assert upload(client, project_id).status_code == 200
    assert client.post(f"/projects/{project_id}/brief", json={"prompt": DEMO_BRIEF, "target": 2}).status_code == 200
    assert client.post(f"/projects/{project_id}/analyze").status_code in (200, 202)
    deadline = time.monotonic() + 30
    while client.get(f"/projects/{project_id}/status").json()["analysisStatus"] != "completed":
        assert time.monotonic() < deadline, "analysis did not finish"
        time.sleep(0.05)
    return project_id


# --- one origin: the API serves the built frontend ------------------------------------------


def test_the_built_frontend_is_served_at_the_root(live, frontend_dist) -> None:
    app, _ = live(SELECTIQ_FRONTEND_DIST=str(frontend_dist))
    client = TestClient(app)

    page = client.get("/")
    script = client.get("/assets/index-abc123.js")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.text == INDEX
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert client.get("/favicon.svg").status_code == 200


@pytest.mark.parametrize("path", ["/direction", "/analysis", "/compare", "/review", "/export", "/review/"])
def test_reloading_a_page_of_the_app_returns_the_app(live, frontend_dist, path) -> None:
    app, _ = live(SELECTIQ_FRONTEND_DIST=str(frontend_dist))

    response = TestClient(app).get(path)

    assert response.status_code == 200
    assert response.text == INDEX


def test_the_api_keeps_answering_with_json_next_to_the_frontend(live, frontend_dist) -> None:
    app, _ = live(SELECTIQ_FRONTEND_DIST=str(frontend_dist))
    client = TestClient(app)

    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/projects").json() == []
    missing = client.get("/projects/00000000-0000-4000-8000-000000000000/status")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/json"


@pytest.mark.parametrize(
    "path", ["/assets/missing.js", "/projects/abc/unknown-route", "/api/anything", "/favicon.ico"]
)
def test_unknown_files_and_api_paths_are_not_answered_with_the_page(live, frontend_dist, path) -> None:
    app, _ = live(SELECTIQ_FRONTEND_DIST=str(frontend_dist))

    response = TestClient(app).get(path)

    assert response.status_code == 404
    assert INDEX not in response.text


@pytest.mark.parametrize("path", ["/../secret.txt", "/assets/../../secret.txt", "/%2e%2e/secret.txt"])
def test_files_outside_the_build_are_never_served(live, frontend_dist, path) -> None:
    app, _ = live(SELECTIQ_FRONTEND_DIST=str(frontend_dist))

    response = TestClient(app).get(path)

    assert "outside the build" not in response.text


def test_without_a_build_the_api_serves_no_pages(live) -> None:
    app, _ = live()

    assert TestClient(app).get("/").status_code == 404


def test_a_build_directory_without_an_index_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()

    with pytest.raises(ValidationError, match="index.html"):
        Settings(_env_file=None, frontend_dist=tmp_path / "empty")


# --- per-visitor limits on the shared Groq quota --------------------------------------------


def test_limits_are_off_unless_configured(monkeypatch) -> None:
    for key in ("SELECTIQ_VISITOR_PROJECTS_PER_HOUR", "SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR"):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)

    assert settings.visitor_projects_per_hour == 0
    assert settings.visitor_ai_requests_per_hour == 0


def test_a_visitor_cannot_start_more_culls_per_hour_than_allowed(live) -> None:
    app, _ = live(SELECTIQ_VISITOR_PROJECTS_PER_HOUR="2")
    visitor, other = TestClient(app), TestClient(app)

    assert [visitor.post("/projects").status_code for _ in range(2)] == [201, 201]
    refused = visitor.post("/projects")

    assert refused.status_code == 429
    assert 0 < int(refused.headers["retry-after"]) <= 3600
    assert "new culls" in refused.json()["detail"]
    assert other.post("/projects").status_code == 201  # each visitor has their own allowance


def test_the_allowance_returns_after_the_hour(live) -> None:
    app, _ = live(SELECTIQ_VISITOR_PROJECTS_PER_HOUR="1")
    clock = [1000.0]
    dependencies.get_visitor_limits().clock = lambda: clock[0]
    visitor = TestClient(app)

    assert visitor.post("/projects").status_code == 201
    clock[0] += 3599
    assert visitor.post("/projects").status_code == 429
    clock[0] += 2
    assert visitor.post("/projects").status_code == 201


def test_ai_requests_are_limited_per_visitor(live) -> None:
    """Saving a brief (screening), analysis, and retrying the interpretation may call Groq."""
    app, _ = live(SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR="3")
    visitor, other = TestClient(app), TestClient(app)
    project_id = analyzed_cull(visitor)  # brief + analyze = 2

    retry = visitor.post(f"/projects/{project_id}/interpretation")
    assert retry.status_code != 429
    refused = visitor.post(f"/projects/{project_id}/brief", json={"prompt": DEMO_BRIEF, "target": 2})

    assert refused.status_code == 429
    assert "AI requests" in refused.json()["detail"]
    assert int(refused.headers["retry-after"]) > 0
    other_project = other.post("/projects").json()["projectId"]
    assert other.post(f"/projects/{other_project}/brief", json={"prompt": DEMO_BRIEF, "target": 2}).status_code != 429


def test_reading_a_cull_is_never_limited(live) -> None:
    app, _ = live(SELECTIQ_VISITOR_PROJECTS_PER_HOUR="1", SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR="2")
    visitor = TestClient(app)
    project_id = analyzed_cull(visitor)

    for _ in range(20):
        assert visitor.get(f"/projects/{project_id}/status").status_code == 200
        assert visitor.get(f"/projects/{project_id}/interpretation").status_code == 200
    assert visitor.get("/projects").status_code == 200


def test_the_frontend_can_read_the_retry_after_header(live) -> None:
    app, _ = live(SELECTIQ_CORS_ORIGINS="http://localhost:5173")

    preflight = TestClient(app).get("/projects", headers={"Origin": "http://localhost:5173"})

    exposed = preflight.headers["access-control-expose-headers"].lower()
    assert "retry-after" in exposed


# --- after the event: delete every visitor's culls ------------------------------------------


def test_the_cleanup_deletes_every_visitor_cull_and_keeps_operator_galleries(live) -> None:
    app, data_root = live()
    first, second = TestClient(app), TestClient(app)
    visitor_projects = [analyzed_cull(first), analyzed_cull(second)]
    service = dependencies.get_project_service()
    operator_project = service.create_project().id  # created outside a request, unowned

    deleted = service.delete_visitor_projects()

    assert sorted(deleted) == sorted(visitor_projects)
    for project_id in visitor_projects:
        assert service.repository.get(project_id) is None
        assert not (data_root / "projects" / project_id).exists()
    assert service.repository.get(operator_project) is not None
    assert first.get("/projects").json() == []
    assert service.delete_visitor_projects() == []


def test_a_visitor_cannot_run_the_cleanup(live) -> None:
    from selectiq.domain.access import acting_as

    live()
    service = dependencies.get_project_service()

    with acting_as("a" * 64), pytest.raises(PermissionError):
        service.delete_visitor_projects()
