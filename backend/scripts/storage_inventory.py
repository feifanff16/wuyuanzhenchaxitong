"""Build a read-only, hash-verified inventory of a directory tree."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from _safe_cli import bounded_cli_args, flag, option, required_option
from app.utils.digests import sha256_file as digest_sha256_file


@dataclass(frozen=True)
class InventoryFile:
    relative_path: str
    bytes: int
    sha256: str
    category: str
    modified_at: str


@dataclass(frozen=True)
class StorageInventory:
    root: str
    generated_at: str
    total_bytes: int
    files: tuple[InventoryFile, ...]


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    return digest_sha256_file(path, chunk_size)


def classify_path(relative_path: Path) -> str:
    parts = {part.lower() for part in relative_path.parts}
    suffix = relative_path.suffix.lower()
    name = relative_path.name.lower()
    if name.endswith((".db", ".sqlite3", ".db-wal", ".db-shm")):
        return "database"
    if "lab_runs" in parts:
        return "lab_run"
    if "tasks" in parts:
        return "task"
    if "sorted_results" in parts:
        return "sorted_result"
    if "validation_outputs" in parts or "validation" in parts:
        return "validation"
    if suffix in {".pth", ".pt", ".npz", ".mat", ".onnx"}:
        return "model_asset"
    if parts.intersection({"build", "dist", "dist3", "dist4", "release"}):
        return "build"
    if parts.intersection({".venv", "venv", "node_modules"}):
        return "dependency"
    return "source"


def build_storage_inventory(root: Path) -> StorageInventory:
    resolved_root = Path(root).expanduser().resolve()
    if not resolved_root.is_dir():
        raise NotADirectoryError(resolved_root)

    entries: list[InventoryFile] = []
    for path in sorted(item for item in resolved_root.rglob("*") if item.is_file()):
        relative = path.relative_to(resolved_root)
        stat = path.stat()
        entries.append(
            InventoryFile(
                relative_path=relative.as_posix(),
                bytes=stat.st_size,
                sha256=sha256_file(path),
                category=classify_path(relative),
                modified_at=datetime.fromtimestamp(
                    stat.st_mtime, tz=timezone.utc
                ).isoformat(),
            )
        )
    return StorageInventory(
        root=str(resolved_root),
        generated_at=datetime.now(timezone.utc).isoformat(),
        total_bytes=sum(entry.bytes for entry in entries),
        files=tuple(entries),
    )


def write_inventory(inventory: StorageInventory, output: Path) -> None:
    target = Path(output).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(asdict(inventory), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.root = required_option(cli_args, "--root", Path)
    args.output = required_option(cli_args, "--output", Path)
    inventory = build_storage_inventory(args.root)
    write_inventory(inventory, args.output)
    print(
        json.dumps(
            {
                "root": inventory.root,
                "files": len(inventory.files),
                "total_bytes": inventory.total_bytes,
                "output": str(args.output.resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
