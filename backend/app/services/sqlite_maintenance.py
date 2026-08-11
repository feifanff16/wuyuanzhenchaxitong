"""Safe SQLite backup and maintenance primitives."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url

from app.services.algorithm_scheduler import active_algorithm_count


@dataclass(frozen=True)
class BackupResult:
    source: Path
    destination: Path
    bytes_written: int
    integrity_check: str


@dataclass(frozen=True)
class CheckpointResult:
    database: Path
    mode: str
    busy: int
    log_frames: int
    checkpointed_frames: int
    bytes_before: int
    bytes_after: int


def _sqlite_path(source_url: str) -> Path:
    url = make_url(source_url)
    if not url.drivername.startswith("sqlite"):
        raise ValueError("only SQLite database URLs are supported")
    if not url.database or url.database == ":memory:":
        raise ValueError("a file-backed SQLite database is required")
    return Path(url.database).expanduser().resolve()


def backup_sqlite(
    source_url: str,
    destination: Path,
    *,
    overwrite: bool = False,
) -> BackupResult:
    """Create a transactionally consistent SQLite backup, including WAL rows."""

    source = _sqlite_path(source_url)
    target = Path(destination).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if target.exists() and not overwrite:
        raise FileExistsError(target)
    if source == target:
        raise ValueError("backup destination must differ from source")

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    try:
        with sqlite3.connect(str(source)) as source_connection:
            with sqlite3.connect(str(target)) as target_connection:
                source_connection.backup(target_connection)
                integrity = str(
                    target_connection.execute("PRAGMA integrity_check").fetchone()[0]
                )
        if integrity.lower() != "ok":
            raise RuntimeError(f"SQLite backup integrity check failed: {integrity}")
    except Exception:
        if target.exists():
            target.unlink()
        raise

    return BackupResult(
        source=source,
        destination=target,
        bytes_written=target.stat().st_size,
        integrity_check=integrity,
    )


def checkpoint_sqlite(database: Path, *, mode: str = "PASSIVE") -> CheckpointResult:
    """Run a controlled WAL checkpoint on a file-backed SQLite database."""
    checkpoint_mode = mode.upper()
    if checkpoint_mode not in {"PASSIVE", "TRUNCATE"}:
        raise ValueError("checkpoint mode must be PASSIVE or TRUNCATE")
    path = Path(database).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if checkpoint_mode == "TRUNCATE" and active_algorithm_count() > 0:
        raise RuntimeError("cannot truncate SQLite WAL while an active algorithm is running")

    wal_path = Path(f"{path}-wal")
    bytes_before = wal_path.stat().st_size if wal_path.exists() else 0
    with sqlite3.connect(str(path), timeout=5.0) as connection:
        row = connection.execute(f"PRAGMA wal_checkpoint({checkpoint_mode})").fetchone()
    busy, log_frames, checkpointed_frames = (int(value) for value in row)
    bytes_after = wal_path.stat().st_size if wal_path.exists() else 0
    return CheckpointResult(
        database=path,
        mode=checkpoint_mode,
        busy=busy,
        log_frames=log_frames,
        checkpointed_frames=checkpointed_frames,
        bytes_before=bytes_before,
        bytes_after=bytes_after,
    )


def checkpoint_application_database(*, mode: str = "PASSIVE") -> CheckpointResult:
    from app.core.config import settings

    return checkpoint_sqlite(_sqlite_path(settings.DATABASE_URL), mode=mode)


def backup_then_checkpoint(
    source_url: str,
    destination: Path,
    *,
    mode: str = "TRUNCATE",
    overwrite: bool = False,
) -> tuple[BackupResult, CheckpointResult]:
    backup = backup_sqlite(source_url, destination, overwrite=overwrite)
    checkpoint = checkpoint_sqlite(_sqlite_path(source_url), mode=mode)
    return backup, checkpoint
