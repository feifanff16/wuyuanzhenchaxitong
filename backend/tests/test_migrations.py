from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401 - register all tables
from app.models.base import Base
from app.utils.safe_subprocess import run_checked


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _run_alembic(database_path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    database_url = f"sqlite:///{database_path.as_posix()}"
    return run_checked(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
        cwd=BACKEND_ROOT,
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_empty_database_upgrades_to_head_with_analysis_state(tmp_path: Path):
    database_path = tmp_path / "empty.db"

    result = _run_alembic(database_path, "upgrade", "head")

    assert result.returncode == 0, result.stderr
    inspector = inspect(create_engine(f"sqlite:///{database_path.as_posix()}"))
    assert "task_info" in inspector.get_table_names()
    assert "analysis_state" in {
        column["name"] for column in inspector.get_columns("task_info")
    }


def test_current_schema_can_be_stamped_then_upgraded_without_duplicate_column(tmp_path: Path):
    database_path = tmp_path / "current.db"
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(bind=engine)
    engine.dispose()

    stamp = _run_alembic(database_path, "stamp", "base")
    upgrade = _run_alembic(database_path, "upgrade", "head")

    assert stamp.returncode == 0, stamp.stderr
    assert upgrade.returncode == 0, upgrade.stderr
    inspector = inspect(create_engine(f"sqlite:///{database_path.as_posix()}"))
    columns = [column["name"] for column in inspector.get_columns("task_info")]
    assert columns.count("analysis_state") == 1


def test_legacy_task_table_receives_analysis_state_column(tmp_path: Path):
    database_path = tmp_path / "legacy.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE task_info ("
            "task_id VARCHAR(64) PRIMARY KEY, "
            "task_name VARCHAR(256) NOT NULL, "
            "description TEXT"
            ")"
        )

    result = _run_alembic(database_path, "upgrade", "head")

    assert result.returncode == 0, result.stderr
    inspector = inspect(create_engine(f"sqlite:///{database_path.as_posix()}"))
    assert "analysis_state" in {
        column["name"] for column in inspector.get_columns("task_info")
    }


def test_legacy_recognition_table_receives_radar_mapping_columns(tmp_path: Path):
    database_path = tmp_path / "legacy-recognition.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE task_info ("
            "task_id VARCHAR(64) PRIMARY KEY, "
            "task_name VARCHAR(256) NOT NULL"
            ")"
        )
        connection.execute(
            "CREATE TABLE recognition_result ("
            "result_id VARCHAR(64) PRIMARY KEY, "
            "task_id VARCHAR(64) NOT NULL, "
            "run_id VARCHAR(64) NOT NULL, "
            "radar_type VARCHAR(128)"
            ")"
        )

    result = _run_alembic(database_path, "upgrade", "head")

    assert result.returncode == 0, result.stderr
    inspector = inspect(create_engine(f"sqlite:///{database_path.as_posix()}"))
    columns = {column["name"] for column in inspector.get_columns("recognition_result")}
    assert {
        "predicted_radar_id",
        "canonical_name",
        "display_name",
        "platform_type",
        "is_unknown",
        "raw_class_index",
        "raw_algorithm_label",
        "radar_library_version",
        "mapping_status",
        "algorithm_id",
    }.issubset(columns)
