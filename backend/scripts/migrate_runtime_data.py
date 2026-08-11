"""Copy and hash-verify runtime data without deleting its source."""

from __future__ import annotations

import argparse
import json
import os
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from _safe_cli import bounded_cli_args, flag, option, required_option
from app.utils.digests import sha256_file


@dataclass(frozen=True)
class MigrationFile:
    relative_path: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class MigrationResult:
    source: Path
    destination: Path
    files_planned: int
    files_copied: int
    bytes_planned: int
    bytes_copied: int
    hash_mismatches: tuple[str, ...]
    dry_run: bool


def _sha256(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    return sha256_file(path, chunk_size)


def _assert_separate_trees(source: Path, destination: Path) -> None:
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("source and destination must be separate directory trees")


def copy_runtime_tree(
    source: Path,
    destination: Path,
    manifest_path: Path,
    *,
    dry_run: bool = False,
    overwrite: bool = False,
) -> MigrationResult:
    source_root = Path(source).expanduser().resolve()
    target_root = Path(destination).expanduser().resolve()
    manifest = Path(manifest_path).expanduser().resolve()
    if not source_root.is_dir():
        raise NotADirectoryError(source_root)
    _assert_separate_trees(source_root, target_root)

    planned: list[MigrationFile] = []
    source_paths: list[tuple[Path, Path]] = []
    for source_path in sorted(item for item in source_root.rglob("*") if item.is_file()):
        relative = source_path.relative_to(source_root)
        stat = source_path.stat()
        planned.append(
            MigrationFile(
                relative_path=relative.as_posix(),
                bytes=stat.st_size,
                sha256=_sha256(source_path),
            )
        )
        source_paths.append((source_path, target_root / relative))

    if dry_run:
        return MigrationResult(
            source=source_root,
            destination=target_root,
            files_planned=len(planned),
            files_copied=0,
            bytes_planned=sum(item.bytes for item in planned),
            bytes_copied=0,
            hash_mismatches=(),
            dry_run=True,
        )

    copied = 0
    bytes_copied = 0
    mismatches: list[str] = []
    for entry, (source_path, target_path) in zip(planned, source_paths, strict=True):
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if target_path.exists() and not overwrite:
            if target_path.stat().st_size == entry.bytes and _sha256(target_path) == entry.sha256:
                continue
            mismatches.append(entry.relative_path)
            continue
        temporary = target_path.with_name(f".{target_path.name}.copying-{os.getpid()}")
        try:
            shutil.copy2(source_path, temporary)
            if temporary.stat().st_size != entry.bytes or _sha256(temporary) != entry.sha256:
                mismatches.append(entry.relative_path)
                continue
            temporary.replace(target_path)
            copied += 1
            bytes_copied += entry.bytes
        finally:
            if temporary.exists():
                temporary.unlink()

    payload = {
        "source": str(source_root),
        "destination": str(target_root),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files_planned": len(planned),
        "files_copied": copied,
        "bytes_planned": sum(item.bytes for item in planned),
        "bytes_copied": bytes_copied,
        "hash_mismatches": mismatches,
        "files": [asdict(item) for item in planned],
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return MigrationResult(
        source=source_root,
        destination=target_root,
        files_planned=len(planned),
        files_copied=copied,
        bytes_planned=payload["bytes_planned"],
        bytes_copied=bytes_copied,
        hash_mismatches=tuple(mismatches),
        dry_run=False,
    )


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.source = required_option(cli_args, "--source", Path)
    args.target = required_option(cli_args, "--target", Path)
    args.manifest = required_option(cli_args, "--manifest", Path)
    args.dry_run = flag(cli_args, "--dry-run")
    args.overwrite = flag(cli_args, "--overwrite")
    result = copy_runtime_tree(
        args.source,
        args.target,
        args.manifest,
        dry_run=args.dry_run,
        overwrite=args.overwrite,
    )
    payload = asdict(result)
    payload["source"] = str(result.source)
    payload["destination"] = str(result.destination)
    print(json.dumps(payload, ensure_ascii=False))
    return 2 if result.hash_mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
