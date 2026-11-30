"""B-13 (#42): migration 0010 adds a project owner without claiming existing projects."""

import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def alembic_config(database_url: str) -> Config:
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(backend_root / "alembic.ini")
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_existing_projects_stay_unowned_and_the_owner_column_is_indexed(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite:///{tmp_path / 'isolation-migration.sqlite3'}"
    monkeypatch.setenv("SELECTIQ_DATABASE_URL", database_url)
    config = alembic_config(database_url)
    command.upgrade(config, "0009_batched_review")
    engine = create_engine(database_url)
    legacy = uuid.uuid4().hex
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects (id) VALUES (:id)"), {"id": legacy})

    command.upgrade(config, "0010_visitor_isolation")

    with engine.begin() as connection:
        owners = connection.execute(text("SELECT owner_hash FROM projects")).scalars().all()
    assert owners == [None]
    indexes = {index["name"]: index["column_names"] for index in inspect(engine).get_indexes("projects")}
    assert indexes.get("ix_projects_owner_hash") == ["owner_hash"]

    command.downgrade(config, "0009_batched_review")
    columns = {column["name"] for column in inspect(engine).get_columns("projects")}
    assert "owner_hash" not in columns
    with engine.begin() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM projects")).scalar() == 1
    engine.dispose()
