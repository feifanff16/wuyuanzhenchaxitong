"""存储路径管理工具。"""

import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO

from app.core.config import settings


def _validate_path_id(id_value: str, label: str = "ID") -> None:
    """Raise ValueError if id_value contains path traversal characters."""
    if not isinstance(id_value, str) or not id_value or id_value != id_value.strip():
        raise ValueError(f"{label} 不能为空或包含首尾空白")
    if id_value in {".", ".."}:
        raise ValueError(f"{label} 不能为 {id_value!r}")

    posix_path = PurePosixPath(id_value)
    windows_path = PureWindowsPath(id_value)
    if (
        "/" in id_value
        or "\\" in id_value
        or "~" in id_value
        or posix_path.is_absolute()
        or windows_path.is_absolute()
        or bool(windows_path.drive)
        or posix_path.name != id_value
        or windows_path.name != id_value
    ):
        raise ValueError(f"{label} 包含非法路径语法")


def _resolve_storage_path(*parts: str) -> Path:
    """Resolve a storage path and guarantee containment below STORAGE_ROOT."""
    resolved_root = Path(settings.STORAGE_ROOT).resolve()
    target = resolved_root.joinpath(*parts).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("存储路径越界") from exc
    return target


def get_task_dir(task_id: str) -> str:
    _validate_path_id(task_id, label="task_id")
    return str(_resolve_storage_path("tasks", task_id))


def ensure_task_dirs(task_id: str) -> dict[str, str]:
    base = get_task_dir(task_id)
    dirs = {
        "raw": os.path.join(base, "raw"),
        "standard": os.path.join(base, "standard"),
        "preprocess": os.path.join(base, "preprocess"),
        "sorting": os.path.join(base, "algorithm_output", "sorting"),
        "recognition": os.path.join(base, "algorithm_output", "recognition"),
        "figures": os.path.join(base, "figures"),
        "reports": os.path.join(base, "reports"),
        "logs": os.path.join(base, "logs"),
    }
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    return dirs


def ensure_algorithm_run_dir(
    task_id: str,
    stage: str,
    algorithm_id: str,
    run_id: str,
) -> str:
    """Create and return one algorithm run's final output directory."""
    _validate_path_id(task_id, label="task_id")
    _validate_path_id(stage, label="stage")
    _validate_path_id(algorithm_id, label="algorithm_id")
    _validate_path_id(run_id, label="run_id")
    run_dir = _resolve_storage_path(
        "tasks",
        task_id,
        "algorithm_output",
        stage,
        algorithm_id,
        run_id,
    )
    run_dir.mkdir(parents=True, exist_ok=True)
    return str(run_dir)


def safe_upload_name(filename: str, allowed_extensions: set[str]) -> str:
    """Validate an untrusted upload name without normalizing away traversal."""
    raw = filename.strip()
    posix_name = PurePosixPath(raw)
    windows_name = PureWindowsPath(raw)
    if (
        not raw
        or posix_name.name != raw
        or windows_name.name != raw
        or posix_name.is_absolute()
        or windows_name.is_absolute()
        or bool(windows_name.drive)
    ):
        raise ValueError("文件名包含非法路径")

    extension = Path(raw).suffix.lower()
    if extension not in {item.lower() for item in allowed_extensions}:
        raise ValueError("文件类型不受支持")
    return raw


def safe_child_path(root: Path, name: str) -> Path:
    """Resolve a child path and guarantee that it remains below root."""
    resolved_root = root.resolve()
    target = (resolved_root / name).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("目标路径越界") from exc
    return target


def copy_upload_limited(
    source: BinaryIO,
    target: Path,
    max_bytes: int,
) -> int:
    """Copy an upload atomically while enforcing a byte limit."""
    if max_bytes < 0:
        raise ValueError("文件大小限制无效")

    total = 0
    temp = target.with_suffix(target.suffix + ".part")
    try:
        with temp.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("文件过大")
                output.write(chunk)
        temp.replace(target)
        return total
    except Exception:
        temp.unlink(missing_ok=True)
        raise
