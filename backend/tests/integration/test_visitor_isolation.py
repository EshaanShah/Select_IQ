"""B-13 (#42): each browser sees and changes only its own culls on a shared, public server.

These tests run the real dependency wiring (fake encoder and reasoner) over a temporary
database migrated with Alembic, and use two TestClients as two visitors' browsers.
"""

import hashlib
import sqlite3
import time
from io import BytesIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from conftest import DEMO_BRIEF, distinct_jpegs
from fastapi.testclient import TestClient

from selectiq.api import dependencies
from selectiq.api.main import create_app
from selectiq.application.project_service import PhotoUpload

COOKIE = "selectiq_visitor"


def clear_dependency_caches() -> None:
    if dependencies.get_analysis_runner.cache_info().currsize:
        dependencies.get_analysis_runner().shutdown()
    for name in dir(dependencies):
        cached = getattr(dependencies, name)
        if callable(getattr(cached, "cache_clear", None)):
            cached.cache_clear()


@pytest.fixture
def live(tmp_path: Path, monkeypatch):
    database = tmp_path / "isolation.sqlite3"
    database_url = f"sqlite:///{database}"
    for key, value in {
        "SELECTIQ_DATA_ROOT": str(tmp_path / "var"),
        "SELECTIQ_DATABASE_URL": database_url,
        "SELECTIQ_MODEL_ADAPTER": "fake",
        "SELECTIQ_REASONER": "fake",
        "SELECTIQ_BRIEF_SCREENING": "false",
        "SELECTIQ_VISITOR_COOKIE_SECURE": "false",
    }.items():
        monkeypatch.setenv(key, value)
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(backend_root / "alembic.ini")
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    clear_dependency_caches()
    app = create_app()
    yield app, database
    clear_dependency_caches()


def browser(app) -> TestClient:
    return TestClient(app)


def upload(client: TestClient, project_id: str, count: int = 10):
    return client.post(
        f"/projects/{project_id}/photos",
        files=[
            ("files", (f"frame-{index:02d}.jpg", BytesIO(data), "image/jpeg"))
            for index, data in enumerate(distinct_jpegs(count))
        ],
    )


def finished_cull(client: TestClient) -> tuple[str, list[str]]:
    """A project carried through analysis, one comparison, a proposal, and feedback."""
    project_id = client.post("/projects").json()["projectId"]
    photo_ids = [photo["photoId"] for photo in upload(client, project_id).json()["accepted"]]
    assert client.post(f"/projects/{project_id}/brief", json={"prompt": DEMO_BRIEF, "target": 3}).status_code == 200
    assert client.post(f"/projects/{project_id}/analyze").status_code in (200, 202)
    deadline = time.monotonic() + 30
    while client.get(f"/projects/{project_id}/status").json()["analysisStatus"] != "completed":
        assert time.monotonic() < deadline, "analysis did not finish"
        time.sleep(0.05)
    # Feature analysis can finish while the background brief interpretation is still running.
    while client.get(f"/projects/{project_id}/interpretation").json()["status"] != "completed":
        assert time.monotonic() < deadline, "interpretation did not finish"
        time.sleep(0.05)
    proposal = client.post(f"/projects/{project_id}/recommendations", json={})
    assert proposal.status_code == 201, proposal.text
    return project_id, photo_ids


# --- the browser identity --------------------------------------------------------------


def test_a_new_browser_receives_a_private_visitor_cookie(live) -> None:
    app, _ = live
    client = browser(app)

    response = client.get("/projects")

    header = response.headers["set-cookie"]
    assert header.startswith(f"{COOKIE}=")
    assert "HttpOnly" in header
    assert "SameSite=lax" in header or "samesite=lax" in header.lower()
    assert "Path=/" in header
    assert "Secure" not in header
    token = client.cookies[COOKIE]
    assert len(token) >= 32


def test_a_returning_browser_keeps_its_cookie(live) -> None:
    app, _ = live
    client = browser(app)
    client.get("/projects")
    token = client.cookies[COOKIE]

    again = client.get("/projects")

    assert "set-cookie" not in again.headers
    assert client.cookies[COOKIE] == token


def test_a_malformed_cookie_is_replaced_with_a_fresh_identity(live) -> None:
    app, _ = live
    client = browser(app)
    client.cookies.set(COOKIE, "not a token; injected")

    response = client.get("/projects")

    assert response.status_code == 200
    replacement = response.cookies[COOKIE]
    assert len(replacement) == 43
    assert replacement != "not a token; injected"


def test_the_cookie_is_secure_when_the_deployment_uses_https(live, monkeypatch) -> None:
    monkeypatch.setenv("SELECTIQ_VISITOR_COOKIE_SECURE", "true")
    clear_dependency_caches()
    client = browser(create_app())

    header = client.get("/projects").headers["set-cookie"]

    assert "Secure" in header


def test_the_owner_is_stored_as_a_hash_not_the_cookie_itself(live) -> None:
    app, database = live
    client = browser(app)
    project_id = client.post("/projects").json()["projectId"]
    token = client.cookies[COOKIE]

    with sqlite3.connect(database) as connection:
        stored = connection.execute("SELECT owner_hash FROM projects").fetchall()

    assert stored == [(hashlib.sha256(token.encode()).hexdigest(),)]
    assert token not in str(stored)
    assert project_id


# --- isolation ---------------------------------------------------------------------------


def test_recent_culls_list_only_this_browsers_projects(live) -> None:
    app, _ = live
    alice, bob = browser(app), browser(app)
    alices = {alice.post("/projects").json()["projectId"] for _ in range(2)}
    bobs = {bob.post("/projects").json()["projectId"]}

    assert {item["projectId"] for item in alice.get("/projects").json()} == alices
    assert {item["projectId"] for item in bob.get("/projects").json()} == bobs
    assert browser(app).get("/projects").json() == []


def test_the_same_browser_restores_its_history_after_a_reload(live) -> None:
    app, _ = live
    first_tab = browser(app)
    project_id = first_tab.post("/projects").json()["projectId"]

    reloaded = browser(app)
    reloaded.cookies.set(COOKIE, first_tab.cookies[COOKIE])

    assert [item["projectId"] for item in reloaded.get("/projects").json()] == [project_id]
    assert reloaded.get(f"/projects/{project_id}/status").status_code == 200


def project_routes(app) -> set[tuple[str, str]]:
    """Every operation the API publishes under a project, read from its OpenAPI schema."""
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if "{project_id}" in path
        for method in operations
    }


def attempts(project_id: str, photo_id: str) -> dict[tuple[str, str], dict]:
    """One valid request per project-scoped route; a new route must be added here."""
    image = [("files", ("intruder.jpg", BytesIO(distinct_jpegs(1)[0]), "image/jpeg"))]
    return {
        ("GET", "/projects/{project_id}/status"): {},
        ("POST", "/projects/{project_id}/photos"): {"files": image},
        ("GET", "/projects/{project_id}/photos/{photo_id}/content"): {},
        ("GET", "/projects/{project_id}/photos/{photo_id}/thumbnail"): {},
        ("GET", "/projects/{project_id}/photos/{photo_id}/display"): {},
        ("POST", "/projects/{project_id}/brief"): {"json": {"prompt": "Only the sunsets.", "target": 2}},
        ("POST", "/projects/{project_id}/analyze"): {},
        ("GET", "/projects/{project_id}/interpretation"): {},
        ("POST", "/projects/{project_id}/interpretation"): {},
        ("GET", "/projects/{project_id}/comparisons/next"): {},
        ("POST", "/projects/{project_id}/comparisons"): {
            "json": {"photoAId": photo_id, "photoBId": photo_id, "winnerId": photo_id}
        },
        ("GET", "/projects/{project_id}/preferences"): {},
        ("POST", "/projects/{project_id}/recommendations"): {"json": {}},
        ("GET", "/projects/{project_id}/recommendations"): {},
        ("DELETE", "/projects/{project_id}/recommendations/selection/{photo_id}"): {},
        ("POST", "/projects/{project_id}/recommendations/selection/{photo_id}/restore"): {},
        ("GET", "/projects/{project_id}/recommendations/export"): {},
        ("POST", "/projects/{project_id}/feedback"): {"json": {"rating": 1}},
        ("DELETE", "/projects/{project_id}"): {},
    }


def test_every_project_route_is_covered_by_the_isolation_matrix(live) -> None:
    app, _ = live

    assert project_routes(app) == set(attempts("p", "x"))


def test_another_browser_cannot_read_or_change_a_project_through_any_route(live) -> None:
    app, _ = live
    alice, bob = browser(app), browser(app)
    project_id, photo_ids = finished_cull(alice)
    before = alice.get(f"/projects/{project_id}/status").json()
    proposal_before = alice.get(f"/projects/{project_id}/recommendations").json()

    leaks = {}
    for (method, path), kwargs in attempts(project_id, photo_ids[0]).items():
        url = path.format(project_id=project_id, photo_id=photo_ids[0])
        response = bob.request(method, url, **kwargs)
        exposed = DEMO_BRIEF in response.text or "frame-" in response.text
        if response.status_code != 404 or exposed:
            leaks[f"{method} {path}"] = (response.status_code, "exposes data" if exposed else "")

    assert leaks == {}
    after = alice.get(f"/projects/{project_id}/status").json()
    assert after == before
    assert alice.get(f"/projects/{project_id}/recommendations").json() == proposal_before
    assert [item["projectId"] for item in alice.get("/projects").json()] == [project_id]
    assert alice.get(f"/projects/{project_id}/photos/{photo_ids[0]}/thumbnail").status_code == 200


def test_another_browsers_project_looks_exactly_like_a_missing_one(live) -> None:
    app, _ = live
    alice, bob = browser(app), browser(app)
    project_id = alice.post("/projects").json()["projectId"]
    missing = "00000000-0000-0000-0000-000000000000"

    hidden = bob.get(f"/projects/{project_id}/status")
    absent = bob.get(f"/projects/{missing}/status")

    assert hidden.status_code == absent.status_code == 404
    assert hidden.json()["detail"] == absent.json()["detail"].replace(missing, project_id)


def test_projects_created_outside_the_api_stay_reachable_but_unlisted(live) -> None:
    """Scripts, fixtures, and pre-isolation projects have no owner (documented policy)."""
    app, _ = live
    service = dependencies.get_project_service()
    project = service.create_project()
    service.import_photos(project.id, [PhotoUpload("a.jpg", BytesIO(distinct_jpegs(1)[0]))])
    client = browser(app)

    assert client.get("/projects").json() == []
    assert client.get(f"/projects/{project.id}/status").status_code == 200


def test_background_analysis_still_runs_for_the_owner(live) -> None:
    app, _ = live
    alice = browser(app)

    project_id, _ = finished_cull(alice)

    assert alice.get(f"/projects/{project_id}/recommendations").status_code == 200


# --- cross-origin browsers ----------------------------------------------------------------


def test_the_configured_frontend_origin_may_send_the_cookie(live) -> None:
    app, _ = live
    client = browser(app)

    response = client.get("/projects", headers={"Origin": "http://localhost:5173"})

    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["access-control-allow-credentials"] == "true"


def test_an_unknown_origin_is_not_granted_credentials(live) -> None:
    app, _ = live
    client = browser(app)

    response = client.get("/projects", headers={"Origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers
