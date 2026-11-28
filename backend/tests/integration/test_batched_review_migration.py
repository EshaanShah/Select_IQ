"""B-01: migration 0009 keeps old interpretations countable and allows partial reviews."""

import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError


def alembic_config(database_url: str) -> Config:
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(backend_root / "alembic.ini")
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


INSERT = text(
    "INSERT INTO brief_interpretations (id, project_id, prompt_hash, status, provider, "
    "model_name, provider_called, sequence) VALUES (:id, :project, 'h', :status, 'groq', "
    "'m', :called, :sequence)"
)


def test_batched_review_migration_backfills_calls_and_downgrades(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite:///{tmp_path / 'b01-migration.sqlite3'}"
    monkeypatch.setenv("SELECTIQ_DATABASE_URL", database_url)
    config = alembic_config(database_url)
    command.upgrade(config, "0008_satisfaction_feedback")
    engine = create_engine(database_url)
    project = uuid.uuid4().hex
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects (id) VALUES (:id)"), {"id": project})
        for sequence, called in ((1, True), (2, False)):
            connection.execute(
                INSERT,
                {"id": uuid.uuid4().hex, "project": project, "status": "failed",
                 "called": called, "sequence": sequence},
            )

    command.upgrade(config, "0009_batched_review")

    with engine.begin() as connection:
        calls = connection.execute(
            text("SELECT SUM(provider_calls) FROM brief_interpretations")
        ).scalar()
        assert calls == 1
        connection.execute(
            INSERT,
            {"id": uuid.uuid4().hex, "project": project, "status": "partial", "called": True,
             "sequence": 3},
        )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            INSERT,
            {"id": uuid.uuid4().hex, "project": project, "status": "running", "called": True,
             "sequence": 4},
        )

    command.downgrade(config, "0008_satisfaction_feedback")
    with engine.begin() as connection:
        statuses = connection.execute(text("SELECT status FROM brief_interpretations")).scalars()
        assert sorted(statuses) == ["failed", "failed"]
    engine.dispose()
