from __future__ import annotations

import json
import sqlite3
import subprocess
import sys

from app.utils.safe_subprocess import run_checked
from pathlib import Path

import pytest

from app.services import sqlite_maintenance
from app.services.sqlite_maintenance import backup_sqlite, checkpoint_sqlite
from app.utils.digests import sha256_file
from app.services.algorithm_scheduler import (
    active_algorithm_count,
    release_algorithm_slot,
    try_acquire_algorithm_slot,
)
from scripts.storage_inventory import build_storage_inventory


def test_inventory_hashes_files_without_modifying_them(tmp_path: Path) -> None:
    source = tmp_path / "lab_runs" / "LAB_A" / "result.csv"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"a,b\n1,2\n")
    before = source.stat().st_mtime_ns

    inventory = build_storage_inventory(tmp_path)

    assert inventory.total_bytes == source.stat().st_size
    assert len(inventory.files) == 1
    assert inventory.files[0].relative_path == "lab_runs/LAB_A/result.csv"
    assert inventory.files[0].category == "lab_run"
    assert inventory.files[0].sha256 == sha256_file(source)
    assert source.stat().st_mtime_ns == before


def test_sqlite_backup_contains_committed_wal_rows(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    connection = sqlite3.connect(source)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE samples (value INTEGER NOT NULL)")
    connection.executemany("INSERT INTO samples(value) VALUES (?)", [(1,), (2,), (3,)])
    connection.commit()

    destination = tmp_path / "backup.db"
    result = backup_sqlite(f"sqlite:///{source}", destination)

    with sqlite3.connect(destination) as backup:
        count = backup.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    connection.close()

    assert result.integrity_check == "ok"
    assert result.destination == destination.resolve()
    assert count == 3


def test_sqlite_backup_refuses_to_overwrite(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE samples (value INTEGER NOT NULL)")
    destination = tmp_path / "backup.db"
    destination.write_bytes(b"keep-me")

    with pytest.raises(FileExistsError):
        backup_sqlite(f"sqlite:///{source}", destination)

    assert destination.read_bytes() == b"keep-me"


def test_backup_cli_runs_from_project_root(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE samples (value INTEGER NOT NULL)")
        connection.execute("INSERT INTO samples(value) VALUES (7)")
    destination = tmp_path / "backup.db"
    project_root = Path(__file__).resolve().parents[2]

    completed = run_checked(
        [
            sys.executable,
            str(project_root / "backend" / "scripts" / "backup_sqlite.py"),
            "--source-url",
            f"sqlite:///{source}",
            "--destination",
            str(destination),
        ],
        cwd=project_root,
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(completed.stdout)["integrity_check"] == "ok"
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT value FROM samples").fetchone()[0] == 7


def test_truncate_checkpoint_reduces_wal_after_writes(tmp_path: Path) -> None:
    database = tmp_path / "app.db"
    writer = sqlite3.connect(database)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE samples (payload BLOB NOT NULL)")
    writer.executemany(
        "INSERT INTO samples(payload) VALUES (?)",
        [(b"x" * 4096,) for _ in range(256)],
    )
    writer.commit()
    wal = Path(f"{database}-wal")
    before = wal.stat().st_size

    result = checkpoint_sqlite(database, mode="TRUNCATE")
    after = wal.stat().st_size
    writer.close()

    assert result.busy == 0
    assert result.bytes_before == before
    assert result.bytes_after == after
    assert after < before


def test_truncate_checkpoint_is_refused_while_algorithm_is_active(
    monkeypatch, tmp_path: Path
) -> None:
    database = tmp_path / "app.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE samples (value INTEGER)")
    monkeypatch.setattr(sqlite_maintenance, "active_algorithm_count", lambda: 1)

    with pytest.raises(RuntimeError, match="active algorithm"):
        checkpoint_sqlite(database, mode="TRUNCATE")


def test_algorithm_scheduler_reports_acquired_slots() -> None:
    before = active_algorithm_count()
    assert try_acquire_algorithm_slot()
    try:
        assert active_algorithm_count() == before + 1
    finally:
        release_algorithm_slot()
    assert active_algorithm_count() == before
