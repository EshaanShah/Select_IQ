"""B-15 (#44): the event load test, run in-process against the real app.

scripts/showcase_load_test.py drives N simulated phones through the whole cull (import,
brief, analysis, AI interpretation, proposal) at the same time. Here it runs against the
app with the fake encoder and reasoner, which checks the driver itself and that concurrent
visitors finish without interfering. Pointed at the deployed URL, the same script is the
event-day load test.
"""

import importlib.util
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from selectiq.api import dependencies
from selectiq.api.main import create_app

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "showcase_load_test.py"


def load_script():
    spec = importlib.util.spec_from_file_location("showcase_load_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def clear_dependency_caches() -> None:
    if dependencies.get_analysis_runner.cache_info().currsize:
        dependencies.get_analysis_runner().shutdown()
    for name in dir(dependencies):
        cached = getattr(dependencies, name)
        if callable(getattr(cached, "cache_clear", None)):
            cached.cache_clear()


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'load.sqlite3'}"
    for key, value in {
        "SELECTIQ_DATA_ROOT": str(tmp_path / "var"),
        "SELECTIQ_DATABASE_URL": database_url,
        "SELECTIQ_MODEL_ADAPTER": "fake",
        "SELECTIQ_REASONER": "fake",
        "SELECTIQ_BRIEF_SCREENING": "false",
        "SELECTIQ_VISITOR_PROJECTS_PER_HOUR": "3",
        "SELECTIQ_VISITOR_AI_REQUESTS_PER_HOUR": "10",
    }.items():
        monkeypatch.setenv(key, value)
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(backend_root / "alembic.ini")
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    clear_dependency_caches()
    yield create_app()
    clear_dependency_caches()


def test_five_phones_finish_a_twenty_photo_cull_at_the_same_time(app) -> None:
    script = load_script()

    results = script.run_load_test(
        lambda: TestClient(app), visitors=5, photos=20, target=6, timeout=60, poll_interval=0.05
    )

    assert len(results) == 5
    assert all(result.ok for result in results), [result.error for result in results]
    assert len({result.project_id for result in results}) == 5
    for result in results:
        assert result.selected == 6
        assert result.interpretation == "completed"
        assert set(result.steps) == {"import", "brief", "analysis", "interpretation", "proposal"}
        assert result.total_seconds >= max(result.steps.values())


def test_a_failed_step_is_reported_instead_of_raising(app) -> None:
    script = load_script()

    result = script.run_load_test(
        lambda: TestClient(app), visitors=1, photos=20, target=50, timeout=60, poll_interval=0.05
    )[0]

    assert not result.ok
    assert result.failed_step == "brief"
    assert "422" in result.error


def test_the_summary_reports_successes_and_slowest_steps(app) -> None:
    script = load_script()
    results = script.run_load_test(
        lambda: TestClient(app), visitors=2, photos=12, target=4, timeout=60, poll_interval=0.05
    )

    summary = script.summarize(results)

    assert "2 of 2 visitors completed" in summary
    assert "interpretation" in summary
