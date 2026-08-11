"""Stage enabled algorithm runtime code and declared assets into a verified pack."""

from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from _safe_cli import bounded_cli_args, flag, option, required_option
from app.utils.digests import SHA256, sha256_file


FORBIDDEN_PARTS = {
    "dataset",
    "storage",
    "sorted_results",
    "build",
    "dist",
    "dist3",
    "dist4",
    ".venv",
    "venv",
    "node_modules",
    "train_data",
    "__pycache__",
}
TRAINING_FILES = {"train.py", "test.py", "training.py"}


@dataclass(frozen=True)
class PackResult:
    output: Path
    algorithms: tuple[str, ...]
    files: int
    bytes: int
    sha256: str


def _sha256(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    return sha256_file(path, chunk_size)


def _asset_spec(raw: object) -> tuple[str, bool]:
    if isinstance(raw, str):
        return raw, False
    if isinstance(raw, dict) and isinstance(raw.get("path"), str):
        return raw["path"], bool(raw.get("runtime_required"))
    raise ValueError(f"invalid runtime asset declaration: {raw!r}")


def _validated_asset(plugin: Path, raw: object) -> Path:
    relative_text, runtime_required = _asset_spec(raw)
    relative = Path(relative_text)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"runtime asset escapes plugin directory: {relative_text}")
    forbidden = {part.lower() for part in relative.parts}.intersection(FORBIDDEN_PARTS)
    if forbidden and not (runtime_required and forbidden == {"train_data"}):
        raise ValueError(f"forbidden runtime asset: {relative_text}")
    source = (plugin / relative).resolve()
    if plugin.resolve() not in source.parents and source != plugin.resolve():
        raise ValueError(f"runtime asset escapes plugin directory: {relative_text}")
    if not source.exists():
        raise FileNotFoundError(source)
    return source


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _copy_asset(source: Path, plugin: Path, target_plugin: Path) -> None:
    if source.is_file():
        _copy_file(source, target_plugin / source.relative_to(plugin))
        return
    for item in sorted(path for path in source.rglob("*") if path.is_file()):
        _copy_file(item, target_plugin / item.relative_to(plugin))


def stage_algorithm_pack(algorithms_root: Path, output: Path) -> PackResult:
    source_root = Path(algorithms_root).expanduser().resolve()
    target_root = Path(output).expanduser().resolve()
    registry = source_root / "algorithm_registry.json"
    if not registry.is_file():
        raise FileNotFoundError(registry)
    if target_root.exists():
        raise FileExistsError(target_root)

    manifests: list[tuple[Path, dict]] = []
    for manifest_path in sorted(source_root.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("enabled") is False:
            continue
        entry = manifest_path.parent / str(manifest.get("entry") or "main.py")
        if not entry.is_file():
            raise FileNotFoundError(entry)
        for raw_asset in manifest.get("runtime_assets", []):
            _validated_asset(manifest_path.parent, raw_asset)
        manifests.append((manifest_path, manifest))

    target_algorithms = target_root / "algorithms"
    try:
        _copy_file(registry, target_algorithms / registry.name)
        shared = source_root / "shared"
        if shared.is_dir():
            for source in sorted(path for path in shared.rglob("*.py") if path.is_file()):
                _copy_file(source, target_algorithms / source.relative_to(source_root))

        algorithm_ids: list[str] = []
        for manifest_path, manifest in manifests:
            plugin = manifest_path.parent
            target_plugin = target_algorithms / plugin.name
            _copy_file(manifest_path, target_plugin / "manifest.json")
            for source in sorted(path for path in plugin.rglob("*.py") if path.is_file()):
                if source.name.lower() in TRAINING_FILES or "__pycache__" in source.parts:
                    continue
                _copy_file(source, target_plugin / source.relative_to(plugin))
            for raw_asset in manifest.get("runtime_assets", []):
                _copy_asset(_validated_asset(plugin, raw_asset), plugin, target_plugin)
            algorithm_ids.append(str(manifest["algorithm_id"]))

        file_entries = []
        total_bytes = 0
        pack_digest = SHA256()
        for path in sorted(item for item in target_algorithms.rglob("*") if item.is_file()):
            relative = path.relative_to(target_root).as_posix()
            size = path.stat().st_size
            digest = _sha256(path)
            file_entries.append({"path": relative, "bytes": size, "sha256": digest})
            total_bytes += size
            pack_digest.update(relative.encode("utf-8"))
            pack_digest.update(bytes.fromhex(digest))
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "algorithms": sorted(algorithm_ids),
            "files": file_entries,
            "total_bytes": total_bytes,
            "pack_sha256": pack_digest.hexdigest(),
        }
        (target_root / "manifest.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        if target_root.exists():
            shutil.rmtree(target_root)
        raise

    return PackResult(
        output=target_root,
        algorithms=tuple(sorted(algorithm_ids)),
        files=len(file_entries),
        bytes=total_bytes,
        sha256=pack_digest.hexdigest(),
    )


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.algorithms_root = option(cli_args, "--algorithms-root", Path("algorithms"), Path)
    args.output = required_option(cli_args, "--output", Path)
    result = stage_algorithm_pack(args.algorithms_root, args.output)
    payload = {
        "output": str(result.output),
        "algorithms": result.algorithms,
        "files": result.files,
        "bytes": result.bytes,
        "sha256": result.sha256,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
