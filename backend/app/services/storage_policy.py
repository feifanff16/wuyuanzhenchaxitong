"""Two-phase retention planning and path-safe cleanup execution."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4


ACTIVE_STATUSES = {"running", "queued"}


@dataclass(frozen=True)
class StoragePolicy:
    lab_run_retention_days: int
    lab_run_keep_per_user: int
    lab_run_max_total_bytes: int
    sorted_result_retention_days: int
    validation_retention_days: int


@dataclass(frozen=True)
class CleanupTarget:
    path: Path
    bytes: int
    reason: str


@dataclass(frozen=True)
class CleanupPlan:
    plan_id: str
    root: Path
    created_at: datetime
    delete_candidates: tuple[CleanupTarget, ...]
    protected_paths: tuple[Path, ...]


@dataclass(frozen=True)
class CleanupResult:
    plan_id: str
    dry_run: bool
    targets_planned: int
    targets_deleted: int
    bytes_planned: int
    bytes_deleted: int
    failures: tuple[str, ...]


def _tree_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _timestamp(value: object, fallback: float) -> float:
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return fallback


def _lab_runs(root: Path) -> list[dict]:
    result: list[dict] = []
    lab_root = root / "lab_runs"
    if not lab_root.is_dir():
        return result
    for run_dir in sorted(path for path in lab_root.iterdir() if path.is_dir()):
        metadata_path = run_dir / "run.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            metadata = {}
        stat = run_dir.stat()
        result.append(
            {
                "path": run_dir.resolve(),
                "status": str(metadata.get("status") or "unknown").lower(),
                "owner": str(metadata.get("created_by") or metadata.get("user_id") or "__unknown__"),
                "timestamp": _timestamp(
                    metadata.get("finished_at") or metadata.get("started_at"), stat.st_mtime
                ),
                "bytes": _tree_size(run_dir),
            }
        )
    return result


def _aged_output_targets(
    directory: Path,
    cutoff: datetime,
    reason: str,
) -> list[CleanupTarget]:
    if not directory.is_dir():
        return []
    cutoff_ts = cutoff.timestamp()
    targets: list[CleanupTarget] = []
    for path in sorted(directory.iterdir()):
        if path.stat().st_mtime < cutoff_ts:
            targets.append(CleanupTarget(path.resolve(), _tree_size(path), reason))
    return targets


def plan_cleanup(
    root: Path,
    policy: StoragePolicy,
    now: datetime | None = None,
) -> CleanupPlan:
    storage_root = Path(root).expanduser().resolve()
    if not storage_root.is_dir():
        raise NotADirectoryError(storage_root)
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)

    runs = _lab_runs(storage_root)
    protected: set[Path] = {
        item["path"] for item in runs if item["status"] in ACTIVE_STATUSES
    }
    completed = [item for item in runs if item["status"] not in ACTIVE_STATUSES]
    keep_count = max(0, policy.lab_run_keep_per_user)
    by_owner: dict[str, list[dict]] = {}
    for item in completed:
        by_owner.setdefault(item["owner"], []).append(item)
    kept_recent: set[Path] = set()
    for owner_runs in by_owner.values():
        owner_runs.sort(key=lambda item: item["timestamp"], reverse=True)
        kept_recent.update(item["path"] for item in owner_runs[:keep_count])

    cutoff_ts = (current_time - timedelta(days=max(0, policy.lab_run_retention_days))).timestamp()
    candidates: dict[Path, CleanupTarget] = {}
    for item in completed:
        if item["path"] not in kept_recent and item["timestamp"] < cutoff_ts:
            candidates[item["path"]] = CleanupTarget(
                item["path"], item["bytes"], "lab retention age exceeded"
            )

    remaining_bytes = sum(item["bytes"] for item in runs) - sum(
        target.bytes for target in candidates.values()
    )
    if remaining_bytes > max(0, policy.lab_run_max_total_bytes):
        for item in sorted(completed, key=lambda value: value["timestamp"]):
            if remaining_bytes <= policy.lab_run_max_total_bytes:
                break
            path = item["path"]
            if path in candidates or path in kept_recent:
                continue
            candidates[path] = CleanupTarget(path, item["bytes"], "lab storage quota exceeded")
            remaining_bytes -= item["bytes"]

    for target in _aged_output_targets(
        storage_root / "sorted_results",
        current_time - timedelta(days=max(0, policy.sorted_result_retention_days)),
        "sorted result retention age exceeded",
    ):
        candidates[target.path] = target
    for target in _aged_output_targets(
        storage_root / "validation_outputs",
        current_time - timedelta(days=max(0, policy.validation_retention_days)),
        "validation retention age exceeded",
    ):
        candidates[target.path] = target

    return CleanupPlan(
        plan_id=uuid4().hex,
        root=storage_root,
        created_at=current_time,
        delete_candidates=tuple(sorted(candidates.values(), key=lambda item: str(item.path))),
        protected_paths=tuple(sorted(protected)),
    )


def _validate_target(plan: CleanupPlan, target: CleanupTarget) -> Path:
    root = plan.root.resolve()
    resolved = target.path.resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError(f"cleanup target outside storage root: {resolved}")
    relative = resolved.relative_to(root)
    if relative.parts and relative.parts[0].lower() == "tasks":
        raise ValueError(f"task directories require the authorized task deletion path: {resolved}")
    if resolved in {path.resolve() for path in plan.protected_paths}:
        raise ValueError(f"cleanup target is protected: {resolved}")
    return resolved


def execute_cleanup(plan: CleanupPlan, *, dry_run: bool = True) -> CleanupResult:
    validated = [(target, _validate_target(plan, target)) for target in plan.delete_candidates]
    bytes_planned = sum(target.bytes for target, _path in validated)
    if dry_run:
        return CleanupResult(
            plan.plan_id, True, len(validated), 0, bytes_planned, 0, ()
        )

    deleted = 0
    bytes_deleted = 0
    failures: list[str] = []
    for target, path in validated:
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
            else:
                failures.append(f"missing target: {path}")
                continue
            deleted += 1
            bytes_deleted += target.bytes
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    return CleanupResult(
        plan.plan_id,
        False,
        len(validated),
        deleted,
        bytes_planned,
        bytes_deleted,
        tuple(failures),
    )


def save_cleanup_plan(plan: CleanupPlan, directory: Path) -> Path:
    target = Path(directory).resolve() / f"{plan.plan_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "plan_id": plan.plan_id,
        "root": str(plan.root),
        "created_at": plan.created_at.isoformat(),
        "delete_candidates": [
            {"path": str(item.path), "bytes": item.bytes, "reason": item.reason}
            for item in plan.delete_candidates
        ],
        "protected_paths": [str(path) for path in plan.protected_paths],
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_cleanup_plan(path: Path, expected_root: Path) -> CleanupPlan:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    root = Path(payload["root"]).resolve()
    if root != Path(expected_root).resolve():
        raise ValueError("cleanup plan storage root does not match current configuration")
    return CleanupPlan(
        plan_id=str(payload["plan_id"]),
        root=root,
        created_at=datetime.fromisoformat(payload["created_at"]),
        delete_candidates=tuple(
            CleanupTarget(Path(item["path"]), int(item["bytes"]), str(item["reason"]))
            for item in payload.get("delete_candidates", [])
        ),
        protected_paths=tuple(Path(item) for item in payload.get("protected_paths", [])),
    )
