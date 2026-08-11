from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.storage_policy import (
    CleanupPlan,
    CleanupTarget,
    StoragePolicy,
    execute_cleanup,
    plan_cleanup,
)


NOW = datetime(2026, 7, 27, tzinfo=timezone.utc)


def _create_lab_run(
    storage_root: Path,
    run_id: str,
    status: str,
    *,
    age_days: int,
) -> Path:
    run = storage_root / "lab_runs" / run_id
    run.mkdir(parents=True)
    timestamp = (NOW - timedelta(days=age_days)).isoformat()
    (run / "run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "status": status,
                "created_by": "USER_A",
                "started_at": timestamp,
                "finished_at": timestamp if status not in {"running", "queued"} else None,
            }
        ),
        encoding="utf-8",
    )
    (run / "result.bin").write_bytes(b"x" * 32)
    return run


def _policy() -> StoragePolicy:
    return StoragePolicy(
        lab_run_retention_days=14,
        lab_run_keep_per_user=0,
        lab_run_max_total_bytes=1024,
        sorted_result_retention_days=30,
        validation_retention_days=30,
    )


def test_cleanup_never_selects_running_or_queued_runs(tmp_path: Path) -> None:
    finished = _create_lab_run(tmp_path, "LAB_DONE", "success", age_days=30)
    running = _create_lab_run(tmp_path, "LAB_ACTIVE", "running", age_days=30)
    queued = _create_lab_run(tmp_path, "LAB_QUEUED", "queued", age_days=30)

    plan = plan_cleanup(tmp_path, _policy(), NOW)
    candidates = {target.path for target in plan.delete_candidates}

    assert finished.resolve() in candidates
    assert running.resolve() not in candidates
    assert queued.resolve() not in candidates
    assert running.resolve() in plan.protected_paths
    assert queued.resolve() in plan.protected_paths


def test_dry_run_does_not_delete(tmp_path: Path) -> None:
    old = _create_lab_run(tmp_path, "LAB_OLD", "failed", age_days=30)
    plan = plan_cleanup(tmp_path, _policy(), NOW)

    result = execute_cleanup(plan, dry_run=True)

    assert old.exists()
    assert result.bytes_planned > 0
    assert result.bytes_deleted == 0
    assert result.targets_deleted == 0


def test_execute_cleanup_deletes_only_planned_children(tmp_path: Path) -> None:
    old = _create_lab_run(tmp_path, "LAB_OLD", "cancelled", age_days=30)
    plan = plan_cleanup(tmp_path, _policy(), NOW)

    result = execute_cleanup(plan, dry_run=False)

    assert not old.exists()
    assert result.targets_deleted == 1
    assert result.failures == ()


def test_cleanup_rejects_target_outside_storage_root(tmp_path: Path) -> None:
    storage = tmp_path / "storage"
    storage.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    plan = CleanupPlan(
        plan_id="unsafe",
        root=storage.resolve(),
        created_at=NOW,
        delete_candidates=(CleanupTarget(outside.resolve(), 0, "unsafe"),),
        protected_paths=(),
    )

    with pytest.raises(ValueError, match="outside storage root"):
        execute_cleanup(plan, dry_run=False)

    assert outside.exists()


def test_task_directories_are_never_selected(tmp_path: Path) -> None:
    task = tmp_path / "tasks" / "TASK_A"
    task.mkdir(parents=True)
    (task / "source.csv").write_bytes(b"data")

    plan = plan_cleanup(tmp_path, _policy(), NOW)

    assert not plan.delete_candidates
    assert task.exists()


def test_sorted_result_archive_uses_configured_storage_root(storage_root: Path) -> None:
    from app.api import lab

    archive_root = lab._sorted_results_dir()

    assert archive_root == storage_root / "sorted_results"
    assert archive_root.is_dir()
