"""Tests for the interchangeable local service adapters."""

import asyncio
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from threading import Event, Thread
from time import sleep

import pytest
from alembic.config import Config
from fastapi import BackgroundTasks
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app.core.config import Settings, get_settings
from app.core.database import create_database_engine, normalize_database_url
from app.services.file_storage import LocalFileStorage
from app.services.job_queue import LocalJobQueue
from app.services.vector_store import create_vector_store

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def test_local_job_queue_runs_registered_task() -> None:
    output: list[str] = []
    background_tasks = BackgroundTasks()
    handlers: dict[str, Callable[[str], None]] = {
        "record": output.append,
    }
    queue = LocalJobQueue(background_tasks, handlers)

    queue.enqueue("record", "completed")
    asyncio.run(background_tasks())

    assert output == ["completed"]


def test_local_job_queue_rejects_unknown_tasks() -> None:
    queue = LocalJobQueue(BackgroundTasks(), {})

    with pytest.raises(ValueError, match="Unknown local background task"):
        queue.enqueue("missing")


def test_local_file_storage_round_trips_nested_file(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "storage")

    storage.put("notes/unit-one.txt", b"study notes")

    assert storage.get("notes/unit-one.txt") == b"study notes"
    storage.delete("notes/unit-one.txt")
    assert not (tmp_path / "storage" / "notes" / "unit-one.txt").exists()


def test_local_file_storage_rejects_path_traversal(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "storage")

    with pytest.raises(ValueError, match="within the storage directory"):
        storage.get("../outside.txt")


def test_local_vector_store_persists_and_searches_vectors(tmp_path: Path) -> None:
    settings = Settings(
        backend="local",
        qdrant_local_path=str(tmp_path / "qdrant"),
    )
    vector_store = create_vector_store(settings)
    vector_store.upsert(
        "test-documents",
        [
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
            "00000000-0000-0000-0000-000000000003",
        ],
        [[1.0, 0.0], [0.9, 0.1], [0.8, 0.2]],
        [
            {"user_id": 10, "document_id": 20, "chunk_id": 1, "page": 1},
            {"user_id": 11, "document_id": 20, "chunk_id": 2, "page": 2},
            {"user_id": 10, "document_id": 21, "chunk_id": 3, "page": 3},
        ],
    )

    matches = vector_store.search("test-documents", [1.0, 0.0])
    owned = vector_store.search(
        "test-documents",
        [1.0, 0.0],
        user_id=10,
        document_ids=[20],
    )
    foreign = vector_store.search("test-documents", [1.0, 0.0], user_id=11)

    assert matches[0].id == "00000000-0000-0000-0000-000000000001"
    assert matches[0].payload == {
        "user_id": 10,
        "document_id": 20,
        "chunk_id": 1,
        "page": 1,
    }
    assert [match.payload["chunk_id"] for match in owned] == [1]
    assert [match.payload["user_id"] for match in foreign] == [11]
    vector_store.delete_document(20)
    assert [
        match.id for match in vector_store.search("test-documents", [1.0, 0.0])
    ] == ["00000000-0000-0000-0000-000000000003"]


def test_local_database_uses_sqlite_engine(tmp_path: Path) -> None:
    database = tmp_path / "db" / "study.db"
    engine = create_database_engine(
        Settings(database_url=f"sqlite:///{database.as_posix()}")
    )
    try:
        assert engine.dialect.name == "sqlite"
        assert database.parent.is_dir()
    finally:
        engine.dispose()


def test_sqlite_pragmas_and_concurrent_writers(tmp_path: Path) -> None:
    database = tmp_path / "concurrent.db"
    engine = create_database_engine(
        Settings(database_url=f"sqlite:///{database.as_posix()}")
    )
    ready = Event()
    second_started = Event()
    release_first = Event()
    errors: list[BaseException] = []
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE writes (value INTEGER)"))

        connections = [engine.connect(), engine.connect()]
        try:
            for connection in connections:
                assert (
                    connection.exec_driver_sql("PRAGMA journal_mode")
                    .scalar_one()
                    .lower()
                    == "wal"
                )
                assert (
                    connection.exec_driver_sql("PRAGMA synchronous").scalar_one() == 1
                )
                assert (
                    connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
                    == 15000
                )
        finally:
            for connection in connections:
                connection.close()

        def first_writer() -> None:
            try:
                with engine.begin() as connection:
                    connection.execute(text("INSERT INTO writes (value) VALUES (1)"))
                    ready.set()
                    assert release_first.wait(3)
            except BaseException as error:
                errors.append(error)

        def second_writer() -> None:
            try:
                assert ready.wait(3)
                second_started.set()
                with engine.begin() as connection:
                    connection.execute(text("INSERT INTO writes (value) VALUES (2)"))
            except BaseException as error:
                errors.append(error)

        first = Thread(target=first_writer)
        second = Thread(target=second_writer)
        first.start()
        second.start()
        assert second_started.wait(3)
        sleep(0.1)
        release_first.set()
        first.join(3)
        second.join(3)
        assert not first.is_alive()
        assert not second.is_alive()
        assert errors == []
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM writes")).scalar_one()
                == 2
            )
    finally:
        release_first.set()
        engine.dispose()


def test_production_rejects_sqlite_database_url() -> None:
    with pytest.raises(ValueError, match="non-SQLite DATABASE_URL"):
        create_database_engine(Settings(backend="prod"))


def test_standard_postgresql_url_selects_psycopg3_driver() -> None:
    url = normalize_database_url("postgresql://localhost/study_assistant")

    assert url.drivername == "postgresql+psycopg"


def test_alembic_migrates_sqlite_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_url = f"sqlite:///{(tmp_path / 'nested' / 'migration.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    try:
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
        command.upgrade(config, "head")
        engine = create_engine(database_url)
        try:
            assert inspect(engine).has_table("alembic_version")
            assert (tmp_path / "nested").is_dir()
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()


def test_alembic_generates_postgresql_offline_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:password@localhost/study_assistant",
    )
    get_settings.cache_clear()
    try:
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
        output = StringIO()
        config.output_buffer = output
        command.upgrade(config, "head", sql=True)

        assert "CREATE TABLE alembic_version" in output.getvalue()
    finally:
        get_settings.cache_clear()
