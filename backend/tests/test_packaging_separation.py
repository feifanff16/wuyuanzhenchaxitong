from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.stage_algorithm_pack import stage_algorithm_pack


def _write_manifest(plugin: Path, *, assets: list | None = None) -> None:
    plugin.mkdir(parents=True)
    (plugin / "main.py").write_text("def run(config): return {}\n", encoding="utf-8")
    (plugin / "manifest.json").write_text(
        json.dumps(
            {
                "algorithm_id": "demo_v1",
                "algorithm_name": "Demo",
                "algorithm_type": "recognition",
                "version": "1.0.0",
                "entry": "main.py",
                "enabled": True,
                "runtime_assets": assets or [],
            }
        ),
        encoding="utf-8",
    )


def test_stage_algorithm_pack_copies_enabled_runtime_files(tmp_path: Path) -> None:
    algorithms = tmp_path / "algorithms"
    plugin = algorithms / "demo"
    _write_manifest(plugin, assets=["model.pth"])
    (plugin / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (plugin / "train.py").write_text("raise RuntimeError('training')\n", encoding="utf-8")
    (plugin / "model.pth").write_bytes(b"weights")
    (algorithms / "algorithm_registry.json").write_text("{}", encoding="utf-8")
    output = tmp_path / "release" / "algorithm-pack"

    result = stage_algorithm_pack(algorithms, output)

    assert result.algorithms == ("demo_v1",)
    assert (output / "algorithms" / "demo" / "main.py").is_file()
    assert (output / "algorithms" / "demo" / "helper.py").is_file()
    assert (output / "algorithms" / "demo" / "model.pth").read_bytes() == b"weights"
    assert not (output / "algorithms" / "demo" / "train.py").exists()
    assert (output / "manifest.json").is_file()


def test_stage_algorithm_pack_fails_for_missing_declared_asset(tmp_path: Path) -> None:
    algorithms = tmp_path / "algorithms"
    _write_manifest(algorithms / "demo", assets=["missing.pth"])
    (algorithms / "algorithm_registry.json").write_text("{}", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="missing.pth"):
        stage_algorithm_pack(algorithms, tmp_path / "output")


def test_stage_algorithm_pack_rejects_forbidden_dataset_asset(tmp_path: Path) -> None:
    algorithms = tmp_path / "algorithms"
    plugin = algorithms / "demo"
    _write_manifest(plugin, assets=["dataset/sample.csv"])
    (plugin / "dataset").mkdir()
    (plugin / "dataset" / "sample.csv").write_bytes(b"data")
    (algorithms / "algorithm_registry.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="forbidden runtime asset"):
        stage_algorithm_pack(algorithms, tmp_path / "output")


def test_pyinstaller_spec_excludes_runtime_data_and_algorithm_assets() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    spec = (backend_root / "pdw_recon.spec").read_text(encoding="utf-8")

    assert '("static", "static")' in spec
    assert '"../algorithms"' not in spec
    assert '"../dataset"' not in spec
    assert '"../storage"' not in spec
